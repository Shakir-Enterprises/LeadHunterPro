"""The campaign scheduler — one slow, honest drain loop (Phase E3/E4).

Runs as a daemon thread started by the app lifespan. Every pass:

    1. promote campaigns whose start_at has arrived (scheduled -> running)
    2. self-heal: 429 cooldowns expire, accounts that came back resume their
       campaigns (disconnect -> paused -> reconnect -> resume)
    3. reply detection (throttled to REPLY_CHECK_INTERVAL_S per account):
       read the connected inbox's recent senders (metadata only) and match
       them against sent-but-unreplied leads — a reply cancels that lead's
       pending follow-ups and moves their CRM stage to 'replied'
    4. for each RUNNING campaign, AT MOST ONE send:
         account healthy?  no  -> pause campaign (reason 'account')
         daily cap hit?    yes -> skip until tomorrow (campaign stays running)
         gap since last send elapsed?  no -> skip (random 120-360s pacing)
         recipient timezone 8-17? no -> skip (wait for business hours)
         follow-up due but the lead replied? -> skip it (ladder stops)
         render -> refresh token if expired -> send via Gmail API
         429 -> pause + auto-resume after RATE_LIMIT_COOLDOWN_S
         401/403 -> mark account revoked + pause campaign
         other error -> retry later (attempts cap in the store)
         success -> mark sent + CRM event + queue the NEXT follow-up step
                    (not_before = now + after_days; replies cancel it)

One send per campaign per pass is deliberate: pacing lives BETWEEN passes,
so the thread can never machine-gun a queue even if the delay math is wrong.

Reply detection is BEST-EFFORT: a read failure never pauses a campaign or
revokes an account (only the send path does that), and accounts connected
before Phase E4 (no gmail.readonly in their granted scopes) are skipped
honestly with a log line instead of erroring on every check.

All network I/O goes through app.email_accounts.google (monkeypatched in
tests); the clock, RNG, and reply-check interval are injectable so every
branch is testable without sleeping.
"""

from __future__ import annotations

from app.ai.coordinator import ai_slot, ai_work
import logging
import os
import random
import re
import threading
import smtplib
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.campaigns.personalize import (
    Ask,
    assemble_opening,
    default_ask,
    generate_hook,
    validate_hook,
)
from app.campaigns.compose_adapter import (compose_email, has_referral_request,
                                            split_script_signature, with_opt_out,
                                            cached_draft_valid, composition_fingerprint, draft_digest)
from app.ai.structured import JSONAsk
from app.core.config import settings
from app.campaigns.hard_bounce import (hard_bounce_target,
                                       invalid_recipient_reason,
                                       policy_block_target)
from app.campaigns.deliverability_guard import DeliverabilityGuard
from app.campaigns.pre_send_verifier import CampaignEmailVerifier
from app.campaigns.store import CampaignStore
from app.campaigns.templates import context_for, render, render_email_body
from app.email_accounts import google, smtp
from app.email_accounts.store import EmailAccountStore
from app.lead_research.models import CRM_STATUSES, LeadDossier
from app.lead_research.service import LeadResearchService, LeadResearchStore, PendingLeadsStore

logger = logging.getLogger(__name__)

PAKISTAN_TZ = timezone(timedelta(hours=5))
CHECK_INTERVAL_S = 5           # ready sends do not wait for draft generation
RATE_LIMIT_COOLDOWN_S = 3600   # a 429 backs off for an hour
MAX_ATTEMPTS = 3               # per-lead retries before 'failed'
TOKEN_EXPIRY_MARGIN_S = 60     # refresh this early, not mid-send
REPLY_CHECK_INTERVAL_S = 600   # inbox checked at most every 10 min per account
REPLY_OVERLAP_S = 600          # re-read 10 min of inbox so boundary mails aren't missed
REPLY_LOOKBACK_DAYS = 7        # first-ever check window when no last_check exists
READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


class DraftPreparationError(RuntimeError):
    """An actionable preparation reason, distinct from an unexpected exception."""

    def __init__(self, reason: str, *, blocked: bool = False) -> None:
        super().__init__(reason)
        self.blocked = blocked


def _preparation_error_text(error: Exception) -> str:
    if not isinstance(error, DraftPreparationError):
        return type(error).__name__ + ": unexpected draft preparation failure"
    reason = re.sub(r"https?://[^\s;]+", "[url redacted]", str(error))
    reason = re.sub(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", "[address redacted]", reason, flags=re.I)
    reason = re.sub(r"(?i)(token|password|authorization|api[_-]?key)(\s*[=:]\s*)([^\s,;]+)",
                    r"\1\2[redacted]", reason)
    return " ".join(reason.split())[:250]

# Safe sending parameters (Phase E5 Safety)
SEND_DELAY_MIN_S = 120         # minimum 2 min between sends
SEND_DELAY_MAX_S = 360         # maximum 6 min between sends
DEFAULT_DAILY_CAP = 25         # default daily email cap
SEND_HOUR_START = 8            # earliest send hour in recipient timezone
SEND_HOUR_END = 17             # latest send hour in recipient timezone


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _is_in_business_hours(send: dict[str, Any], now: datetime, dossier: Any = None) -> bool:
    """Use the injected dossier and real IANA timezone/DST rules."""
    del send
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    location = getattr(getattr(dossier, "company", None), "location", "") or ""
    zones = [
        (r"new york|\bny\b|philadelphia|philly|atlanta|boston|miami", "America/New_York"),
        (r"chicago|houston|san antonio|dallas", "America/Chicago"),
        (r"phoenix", "America/Phoenix"),
        (r"denver|salt lake city", "America/Denver"),
        (r"los angeles|\bla\b|san diego|san jose|seattle", "America/Los_Angeles"),
    ]
    for pattern, zone in zones:
        if re.search(pattern, location, re.I):
            try:
                hour = now.astimezone(ZoneInfo(zone)).hour
            except ZoneInfoNotFoundError:
                return False  # Install tzdata rather than invent an offset.
            return SEND_HOUR_START <= hour < SEND_HOUR_END
    return True


def parse_ts(ts: str) -> datetime | None:
    """ISO string -> aware datetime (naive treated as UTC); None if bad."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


#: Local parts that identify a delivery-status notification (DSN/bounce)
#: rather than a human sender. RFC 5321 reserves postmaster@; mail systems
#: send DSNs from mailer-daemon@ of their own domain.
_DSN_LOCALS = frozenset({"mailer-daemon", "postmaster"})


def _is_dsn_sender(addr: str) -> bool:
    """True when *addr* is a mail system, not a person."""
    local = (addr or "").split("@", 1)[0].strip().lower()
    return local in _DSN_LOCALS


def _is_opt_out_reply(subject: str, snippet: str) -> bool:
    """Use only a direct request, never an old quoted footer."""
    cleaned_subject = re.sub(r"^(?:re|fwd):\s*", "", subject.strip(), flags=re.I)
    if re.fullmatch(r"(?i)(?:unsubscribe|remove me|stop emailing me)", cleaned_subject):
        return True
    return bool(re.match(
        r"(?i)^\s*(?:unsubscribe\b|please\s+unsubscribe\b|"
        r"remove me from (?:your|this) (?:list|emails)\b|"
        r"(?:please\s+)?stop emailing me\b)", snippet or ""))


def ensure_access_token(email_store: EmailAccountStore, *, account_id: int,
                        user_id: str, creds: dict[str, Any],
                        now: datetime) -> str:
    """A valid access token, refreshing it if expired. Empty string =
    refresh failed (caller decides — the send path pauses the campaign /
    refuses a test send, reply detection simply waits)."""
    expires = parse_ts(creds.get("token_expires_at") or "")
    fresh = expires is not None and expires > now + timedelta(
        seconds=TOKEN_EXPIRY_MARGIN_S)
    if creds["access_token"] and fresh:
        return creds["access_token"]
    if not creds["refresh_token"]:
        return ""
    try:
        tokens = google.refresh_access_token(creds["refresh_token"])
    except Exception:  # noqa: BLE001 — Google's error shape varies
        logger.warning("token refresh failed for account %s",
                       creds["email"])
        return ""
    new_access = tokens.get("access_token", "")
    if not new_access:
        return ""
    expires_at = _iso(now + timedelta(seconds=int(tokens.get("expires_in", 3600))))
    email_store.update_tokens(
        account_id, user_id, access_token=new_access,
        token_expires_at=expires_at,
    )
    return new_access


class CampaignScheduler:
    """Owns the drain loop. Constructed once by the app lifespan; tests
    construct their own with injected stores."""

    def _recipient_blocked(self, email: str, user_id: str) -> bool:
        blocked = self._lead_store.deleted_emails() | self._lead_store.taken_by_others(user_id)
        return email.strip().lower() in {value.strip().lower() for value in blocked}

    def _recipient_dossier(self, email: str, user_id: str):
        if self._recipient_blocked(email, user_id):
            return None
        dossier = self._lead_store.get(email)
        if dossier is None and settings.EMAIL_EXTRA_RECIPIENTS_ENABLED:
            from app.campaigns.company_recipients import resolve_company_recipient
            dossier = resolve_company_recipient(self._lead_store, email, user_id)
        return dossier

    def __init__(
        self,
        store: CampaignStore,
        email_store: EmailAccountStore,
        lead_store: LeadResearchStore,
        *,
        clock: Callable[[], datetime] = _utcnow,
        rng: Callable[[int, int], int] = random.randint,
        reply_interval_s: float = REPLY_CHECK_INTERVAL_S,
        ai_ask: Ask | None = None,
        bounce_store: Any | None = None,
        verifier: CampaignEmailVerifier | None = None,
        deliverability_guard: DeliverabilityGuard | None = None,
        sending_pause_file: str = "",
        prepare_ahead: bool = False,
    ) -> None:
        self._store = store
        self._email_store = email_store
        self._lead_store = lead_store
        self._clock = clock
        self._rng = rng
        self._reply_interval_s = reply_interval_s
        # The AI callable for opening lines (E5). None = build the real
        # gateway lazily on first personalization; tests inject a fake.
        self._ai_ask = ai_ask
        self._compose_ask = ai_ask
        # P5-Lite bounce learning: real send/reply outcomes recorded as
        # email ground truth (None = the loop is off; sends unaffected).
        self._bounce_store = bounce_store
        self._verifier = verifier
        self._deliverability_guard = deliverability_guard
        self._sending_pause_file = sending_pause_file
        self._prepare_ahead = prepare_ahead
        self._preparation_thread = None
        # Per-account 429 cooldowns (E5): account_id -> send-again-not-before.
        # In-memory on purpose — a cooldown is transient, and a restart at
        # worst re-earns one 429 from Google.
        self._cooldowns: dict[int, datetime] = {}
        # Round-robin counter for tie-breaking equal accounts (E5).
        self._rr = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- Thread plumbing (lifespan) ------------------------------------

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        if self._verifier is not None:
            self._verifier.start()
        self._thread = threading.Thread(
            target=self._run_forever, name="campaign-scheduler", daemon=True
        )
        self._thread.start()
        if self._prepare_ahead:
            self._preparation_thread = threading.Thread(target=self._prepare_forever,
                name="campaign-draft-preparation", daemon=True)
            self._preparation_thread.start()
            logger.info("campaign draft preparation started")
        logger.info("campaign scheduler started (interval %ss)", CHECK_INTERVAL_S)

    def stop(self) -> None:
        self._stop.set()
        if self._verifier is not None:
            self._verifier.stop()

    def _run_forever(self) -> None:
        while not self._stop.wait(CHECK_INTERVAL_S):
            try:
                self.run_once()
            except Exception:  # noqa: BLE001 — one bad pass must not kill the loop
                logger.exception("campaign scheduler pass failed — retrying next pass")

    # -- One pass --------------------------------------------------------

    def run_once(self) -> dict[str, int]:
        """One full pass; returns what happened (for logs + tests)."""
        now = self._clock()
        stats = {"promoted": 0, "resumed_rate_limited": 0,
                 "resumed_account": 0, "sent": 0, "paused": 0,
                 "replied": 0, "skipped": 0, "bounced": 0}
        if not getattr(self._store, "supports_sender_provenance", False):
            stats["blocked"] = 1
            stats["sender_provenance_unsupported"] = 1
            return stats

        if self._sending_pause_file and os.path.exists(self._sending_pause_file):
            self._check_replies(now, stats)
            self._cleanup_hard_bounces()
            return stats

        for cid in self._store.promote_scheduled(_iso(now)):
            stats["promoted"] += 1
            logger.info("campaign %d reached start_at -> running", cid)
        for cid in self._store.resume_rate_limited(_iso(now)):
            stats["resumed_rate_limited"] += 1
            logger.info("campaign %d 429-cooldown over -> running", cid)

        # Accounts that are healthy again bring their paused campaigns back
        # (disconnect -> paused -> reconnect -> resume).
        healthy: set[int] = set()
        for account_id, user_id in self._store.account_paused_accounts():
            creds = self._email_store.get_credentials(account_id, user_id)
            accounts = self._email_store.list_for_user(user_id)
            status = next((a["status"] for a in accounts
                           if a["id"] == account_id), "")
            usable = creds is not None and (
                bool(creds.get("smtp_password")) if creds and creds.get("provider") == "smtp"
                else bool(creds and (creds["access_token"] or creds["refresh_token"]))
            )
            if status == "connected" and usable:
                healthy.add(account_id)
        if healthy:
            stats["resumed_account"] = self._store.resume_for_accounts(
                sorted(healthy))
            if stats["resumed_account"]:
                logger.info("%d campaign(s) resumed: account reconnected",
                            stats["resumed_account"])

        self._check_replies(now, stats)
        self._cleanup_hard_bounces()

        for c in self._store.running_campaigns():
            self._drain_one(c, now, stats)
        return stats

    def _prepare_forever(self):
        while not self._stop.is_set():
            try:
                worked = self.prepare_once()
            except Exception:
                logger.exception("campaign draft preparation pass failed")
                worked = False
            if self._stop.wait(.2 if worked else 2):
                break

    def prepare_once(self):
        """Prepare one fair user/campaign turn; never invoke SMTP/Gmail."""
        from app.auth import dependencies as auth_deps
        if getattr(auth_deps, "multi_tenant_enabled", lambda: False)() or self._stop.is_set():
            return False
        now = self._clock()
        for candidate in self._store.preparation_candidates(_iso(now)):
            c = self._store.get(candidate["campaign_id"], candidate["user_id"])
            if c is None:
                continue
            token = self._store.claim_preparation(candidate, _iso(now),
                lease_seconds=settings.AI_QUEUE_WAIT_S+600)
            if token is None:
                continue
            send = candidate
            account_id = 0
            try:
                if (self._store.is_suppressed(c["user_id"], send["email"])
                        or self._recipient_blocked(send["email"], c["user_id"])
                        or (send["step"] > 0 and self._store.is_replied(c["id"], send["email"]))
                        or (send["step"] == 0 and self._store.duplicate_owner(c["id"], c["user_id"], send["email"]))):
                    self._store.mark_skipped(send["id"], error="recipient no longer eligible")
                    self._store.finish_preparation(candidate, token, 0, now_iso=_iso(now))
                    return True
                required = self._store.initial_sender(c["id"], send["email"]) if send["step"] else None
                if send["step"] > 0 and (required is None or send["step"] > 2):
                    self._store.mark_skipped(send["id"], error="follow-up has no sent predecessor")
                    self._store.finish_preparation(candidate, token, 0, now_iso=_iso(now))
                    return True
                account_id, reason = self._pick_account(c, now,
                    required_account_id=required, for_preparation=True)
                if account_id is None:
                    assigned = self._store.campaign_accounts(c["id"]) or [c["account_id"]]
                    if required is not None and required not in assigned:
                        detail = f"original sender {required} is no longer assigned to the campaign"
                    elif reason == "deliverability":
                        detail = "sending account has an active delivery hold"
                    else:
                        detail = "no connected usable sending account"
                    raise DraftPreparationError("blocked_sender: " + detail, blocked=True)
                dossier = self._recipient_dossier(send["email"], c["user_id"])
                with ai_work(c["user_id"], lane="email", cancel=lambda: self._stop.is_set()
                        or self._store.pending_send_state(send["id"]) != "pending"):
                    message = self._prepare_message(c, send, account_id, dossier,
                        {"skipped":0}, generate=True)
                if message is None:
                    raise DraftPreparationError("draft preparation incomplete")
                subject, body, draft = message
                if not draft:
                    self._store.set_draft(c["id"], send["email"], send["step"], subject, body,
                        metadata={"prepared_plain":True})
                self._store.finish_preparation(candidate, token, account_id,
                    now_iso=_iso(self._clock()))
            except Exception as exc:
                error_text = _preparation_error_text(exc)
                self._store.finish_preparation(candidate, token, account_id or 0,
                    error=error_text,
                    retry_seconds=3600 if isinstance(exc, DraftPreparationError) and exc.blocked else None,
                    now_iso=_iso(self._clock()))
                logger.warning("campaign %d draft %d deferred (%s)",
                    c["id"], send["id"], error_text)
            return True
        return False

    # -- Reply detection (Phase E4) ---------------------------------------

    def _check_replies(self, now: datetime, stats: dict[str, int]) -> None:
        """For every account with sent-but-unreplied leads, read the recent
        inbox senders and match. Throttled per account; best-effort — a
        failure here never touches a campaign or the account's status."""
        for account_id, user_id in self._store.accounts_with_activity():
            last = parse_ts(self._store.get_reply_check(account_id))
            if last is not None and (now - last).total_seconds() < self._reply_interval_s:
                continue
            # Stamp BEFORE the network call — a failing read must not turn
            # into a Google-API hammer on the next pass.
            self._store.set_reply_check(account_id, _iso(now))

            sent = self._store.unreplied_sent(account_id)
            if not sent:
                continue
            creds = self._email_store.get_credentials(account_id, user_id)
            if creds is None:
                continue
            if creds.get("provider") == "smtp":
                # SMTP is outbound only; it has no inbox permission for
                # automatic reply/bounce detection.
                continue
            if READONLY_SCOPE not in (creds.get("scopes") or ""):
                # Connected before Phase E4: sending still works, replies
                # are simply not detected until the user reconnects.
                logger.info(
                    "reply detection skipped for %s: no gmail.readonly "
                    "(reconnect the account to enable it)", creds["email"])
                continue
            access_token = self._access_token(
                account_id=account_id, user_id=user_id, creds=creds, now=now)
            if not access_token:
                continue  # token trouble surfaces on the send path; replies wait

            if last is not None:
                after_unix = int(last.timestamp()) - REPLY_OVERLAP_S
            else:
                earliest = min(
                    (parse_ts(s["sent_at"]) for s in sent if parse_ts(s["sent_at"])),
                    default=now - timedelta(days=REPLY_LOOKBACK_DAYS))
                after_unix = int(earliest.timestamp()) - REPLY_OVERLAP_S

            try:
                senders = google.list_inbox_senders(
                    access_token, after_unix=after_unix)
            except Exception as exc:  # noqa: BLE001 — best-effort by design
                logger.warning(
                    "reply check for %s failed: %s (campaigns unaffected)",
                    creds["email"], exc)
                continue

            by_email = {s["email"].lower(): s for s in sent}
            human_replies = {
                google.parse_from(msg.get("from", "")) for msg in senders
                if not _is_dsn_sender(google.parse_from(msg.get("from", "")))
            }
            for msg in senders:
                addr = google.parse_from(msg.get("from", ""))
                target = by_email.get(addr)
                if target is None:
                    # Only a confirmed permanently invalid recipient is
                    # eligible for removal. Generic failures, throttles and
                    # quota notices leave the lead and campaigns intact.
                    if _is_dsn_sender(addr):
                        text = " ".join(
                            (msg.get("subject") or "", msg.get("snippet") or "")
                        )
                        bounced = hard_bounce_target(text, set(by_email))
                        blocked = policy_block_target(text, set(by_email))
                        if not (bounced or blocked) and msg.get("id"):
                            try:
                                full = google.get_message(access_token, msg["id"])
                                text += " " + (full.get("text") or "")
                                bounced = hard_bounce_target(text, set(by_email))
                                blocked = policy_block_target(text, set(by_email))
                            except Exception as exc:  # noqa: BLE001 — inbox reads are best-effort
                                logger.warning("DSN detail read failed: %s", exc)
                        if blocked and blocked not in human_replies:
                            target = by_email[blocked]
                            reason = "Gmail blocked message as suspicious or by policy"
                            if self._store.record_policy_rejection(
                                    target["campaign_id"], blocked,
                                    account_id=account_id, reason=reason):
                                stats["bounced"] += 1
                                if self._deliverability_guard is not None:
                                    if self._deliverability_guard.record_delivery_failure(
                                            account_id, target["send_id"],
                                            sent_at=parse_ts(target["sent_at"])):
                                        self._store.pause_for_account(
                                            account_id, reason="deliverability")
                                logger.warning(
                                    "Gmail policy rejection: account %d, campaign %d, %s",
                                    account_id, target["campaign_id"], blocked)
                        elif bounced and bounced not in human_replies and self._bounce_store is not None:
                            target = by_email[bounced]
                            self._store.record_bounce(
                                target["campaign_id"], bounced,
                                account_id=account_id,
                                reason=f"DSN from {addr}: {(msg.get('subject') or '')[:120]}",
                            )
                            if self._bounce_store.record(
                                bounced, "bounced", hard_bounce=True,
                                evidence=f"DSN from {addr}: "
                                         f"{(msg.get('subject') or '')[:120]}",
                            ):
                                stats["bounced"] += 1
                                logger.info("hard bounce confirmed: %s", bounced)
                                if self._deliverability_guard is not None:
                                    if self._deliverability_guard.record_delivery_failure(
                                            account_id, target["send_id"],
                                            sent_at=parse_ts(target["sent_at"])):
                                        self._store.pause_for_account(
                                            account_id, reason="deliverability")
                                        logger.warning(
                                            "sender account %d held after repeated hard bounces",
                                            account_id)
                    continue  # mail from someone we never emailed — not ours
                subject = (msg.get("subject") or "")[:300]
                if _is_opt_out_reply(subject, msg.get("snippet") or ""):
                    self._store.suppress_recipient(
                        target["user_id"], addr, source="reply")
                    self._store.mark_replied(
                        target["campaign_id"], addr,
                        received_at=_iso(now), subject=subject)
                    stats["replied"] += 1
                    self._crm_event(
                        addr, user_id=target["user_id"],
                        note="recipient requested no further email")
                    logger.info("opt-out recorded for %s", addr)
                    continue
                self._store.mark_replied(
                    target["campaign_id"], addr,
                    received_at=_iso(now), subject=subject)
                stats["replied"] += 1
                # P5-Lite bounce learning: a reply is the strongest real
                # deliverability proof there is — the mailbox exists AND
                # someone reads it. Recorded for the heuristic verifier.
                if self._bounce_store is not None:
                    self._bounce_store.record(
                        addr, "delivered",
                        evidence=f"reply (subject: {subject[:120]})")
                logger.info("reply detected: %s answered campaign %d",
                            addr, target["campaign_id"])
                self._crm_event(
                    addr, user_id=target["user_id"], promote_to="replied",
                    note=f"lead replied (subject: {subject[:120]})")

    def _cleanup_hard_bounces(self) -> None:
        """Retry cleanup of hard bounces and provider rejections across stores."""
        if self._bounce_store is not None:
            for email in self._bounce_store.pending_hard_bounces():
                try:
                    self._lead_store.delete(email, reason="bounced", username="auto-bounce")
                    PendingLeadsStore(db_path=self._lead_store._db_path).remove([email])
                    removed = self._store.purge_recipient(email)
                    self._bounce_store.mark_cleaned(email)
                    logger.info("hard bounce cleanup: %s, %d campaign rows removed", email, removed)
                except Exception:  # noqa: BLE001 — retry on the next pass
                    logger.exception("hard bounce cleanup failed for %s; will retry", email)
        for email in self._store.pending_delivery_exclusions():
            try:
                # A provider policy rejection is not proof that the mailbox is
                # invalid. Keep its dossier/audit, but hide it from lead views.
                self._lead_store.set_hidden(email, True)
                PendingLeadsStore(db_path=self._lead_store._db_path).remove([email])
                removed = self._store.purge_recipient(email)
                self._store.mark_delivery_exclusion_cleaned(email)
                logger.info("delivery exclusion cleanup: %s, %d campaign rows removed",
                            email, removed)
            except Exception:  # noqa: BLE001 — retry on the next pass
                logger.exception("delivery exclusion cleanup failed for %s; will retry", email)

    # -- One campaign, at most one send ------------------------------------

    def _pick_account(self, c: dict[str, Any],
                      now: datetime, *,
                      required_account_id: int | None = None,
                      for_preparation: bool = False) -> tuple[int | None, str]:
        """Choose the sending account for this pass (E5 multi-account).

        Returns (account_id, "") on success, else (None, reason):
        'account'      — every account is disconnected/unhealthy -> pause
        'rate_limited' — every healthy account is in 429 cooldown -> pause
                         (with auto-resume at the earliest expiry)
        'capped'       — healthy accounts exist but all hit the daily cap ->
                         wait for tomorrow, campaign stays running

        Among the available accounts the one with the FEWEST sends today
        wins (load spreading), ties rotating so two fresh accounts
        alternate."""
        accounts = self._store.campaign_accounts(c["id"]) or [c["account_id"]]
        if required_account_id is not None:
            accounts = [a for a in accounts if a == required_account_id]
        healthy: list[int] = []
        for a in accounts:
            creds = self._email_store.get_credentials(a, c["user_id"])
            if creds is None:
                continue
            status = next((s["status"] for s in
                           self._email_store.list_for_user(c["user_id"])
                           if s["id"] == a), "")
            usable = (bool(creds.get("smtp_password")) if creds.get("provider") == "smtp"
                      else bool(creds["access_token"] or creds["refresh_token"]))
            if status == "connected" and usable:
                healthy.append(a)
        if not healthy:
            return None, "account"

        if self._deliverability_guard is not None:
            available = [a for a in healthy
                         if not self._deliverability_guard.is_held(a)]
            if not available:
                return None, "deliverability"
            healthy = available

        if for_preparation:
            day = now.astimezone(PAKISTAN_TZ).date().isoformat()
            loads = {a:self._store.sent_today_for_account(a,day)+self._store.prepared_pending_count(a) for a in healthy}
            least = min(loads.values())
            tied = [a for a in healthy if loads[a]==least]
            self._rr += 1
            return tied[self._rr % len(tied)], ""
        today = now.astimezone(PAKISTAN_TZ).date().isoformat()
        cooling = [a for a in healthy
                   if self._cooldowns.get(a, now) > now]
        avail = [a for a in healthy if a not in cooling
                 and self._store.sent_today_for_account(a, today)
                 < int(c["daily_limit"])]
        if not avail:
            if len(cooling) == len(healthy):
                return None, "rate_limited"
            return None, "capped"

        sent_today = {a: self._store.sent_today_for_account(a, today)
                      for a in avail}
        least = min(sent_today.values())
        tied = [a for a in avail if sent_today[a] == least]
        # Rotate through the tie so equal accounts alternate sends.
        self._rr += 1
        return tied[self._rr % len(tied)], ""

    def _earliest_cooldown(self, c: dict[str, Any], now: datetime) -> str:
        accounts = self._store.campaign_accounts(c["id"]) or [c["account_id"]]
        times = [self._cooldowns[a] for a in accounts
                 if a in self._cooldowns and self._cooldowns[a] > now]
        return _iso(min(times)) if times else _iso(now + timedelta(
            seconds=RATE_LIMIT_COOLDOWN_S))

    def _drain_one(self, c: dict[str, Any], now: datetime,
                   stats: dict[str, int]) -> None:
        planned_revision = self._store.draft_revision(c["id"])
        if self._sending_pause_file and os.path.exists(self._sending_pause_file):
            return
        # Replies may have cancelled the last queued follow-up. Completion is
        # independent of today's send window, account quota or account health.
        if self._store.mark_completed_if_drained(c["id"]):
            return
        start = parse_ts(c["start_at"])
        pakistan_now = now.astimezone(PAKISTAN_TZ)
        if (start is not None
                and c.get("early_resume_date") != pakistan_now.date().isoformat()
                and pakistan_now.time() < start.astimezone(PAKISTAN_TZ).time()):
            return
        required_account = None
        if self._prepare_ahead:
            pending = self._store.next_pending(c["id"], _iso(now), verified_only=self._verifier is not None)
            if pending is None:
                return
            required_account = self._store.prepared_account(pending["id"], planned_revision)
            if required_account is None:
                stats["waiting_draft"] = stats.get("waiting_draft", 0) + 1
                return
        account_id, reason = self._pick_account(c, now, required_account_id=required_account)
        if account_id is None:
            if self._prepare_ahead and reason in {"account", "deliverability", "capped"}:
                alternate, _ = self._pick_account(c, now)
                if alternate is not None:
                    self._store.invalidate_preparation(pending["id"])
                    return
            if reason == "deliverability":
                self._store.set_status(c["id"], status="paused",
                                       paused_reason="deliverability")
                stats["paused"] += 1
                logger.warning("campaign %d paused: sender deliverability hold",
                               c["id"])
            elif reason == "account":
                # Every account gone (disconnected) -> honest pause,
                # auto-resume when any account reconnects.
                self._store.set_status(c["id"], status="paused",
                                       paused_reason="account")
                stats["paused"] += 1
                logger.warning("campaign %d paused: no healthy sending account",
                               c["id"])
            elif reason == "rate_limited":
                resume_at = self._earliest_cooldown(c, now)
                self._store.set_status(
                    c["id"], status="paused", paused_reason="rate_limited",
                    resume_at=resume_at)
                stats["paused"] += 1
                logger.warning(
                    "campaign %d: all accounts rate-limited -> paused, "
                    "auto-resume at %s", c["id"], resume_at)
            # 'capped' — nothing more today, campaign stays running.
            return

        send = self._store.next_pending(
            c["id"], _iso(now), verified_only=self._verifier is not None)
        if send is None:
            self._store.mark_completed_if_drained(c["id"])
            return

        if self._store.delivery_excluded_emails([send["email"]]):
            self._store.purge_recipient(send["email"])
            return

        if self._store.is_suppressed(c["user_id"], send["email"]):
            self._store.mark_skipped(send["id"], error="recipient opted out")
            self._store.mark_completed_if_drained(c["id"])
            stats["skipped"] += 1
            return

        if send["step"] > 0:
            if send["step"] > 2:
                self._store.mark_skipped(send["id"], error="maximum two follow-ups")
                stats["skipped"] += 1
                return
            original_account = self._store.initial_sender(c["id"], send["email"])
            if original_account is None:
                self._store.mark_skipped(send["id"], error="original email was not sent")
                stats["skipped"] += 1
                return
            account_id, reason = self._pick_account(
                c, now, required_account_id=original_account)
            if account_id is None:
                return

        if self._bounce_store is not None and self._bounce_store.lookup(send["email"]) == "bounced":
            self._store.mark_skipped(send["id"], error="bounced recipient")
            self._store.mark_completed_if_drained(c["id"])
            stats["skipped"] += 1
            return

        if send["step"] == 0 and self._store.duplicate_owner(
                c["id"], c["user_id"], send["email"]):
            self._store.mark_skipped(send["id"], error="already queued or emailed in another campaign")
            self._store.mark_completed_if_drained(c["id"])
            stats["skipped"] += 1
            return

        # The independent worker must record a safe preflight before any send.
        # Unknown DNS and suspicious syntax stay queued and never reach SMTP.
        if self._verifier is not None and self._store.email_check_status(
                send["email"], allow_domain_ready=c.get("audience_source") == "own_list") != "ready":
            return

        # Honour the campaign's gap across all its accounts, and the same
        # account's gap across campaigns. Both start when Gmail finished the
        # previous send, not when the scheduler pass began.
        last_campaign = parse_ts(self._store.last_sent_at(c["id"]))
        last_account = parse_ts(self._store.last_sent_at_for_account(account_id))
        gap_min = max(20, int(c.get("delay_min_s") or SEND_DELAY_MIN_S))
        gap_max = max(gap_min, int(c.get("delay_max_s") or SEND_DELAY_MAX_S))
        gap = self._rng(gap_min, gap_max)
        if self._prepare_ahead:
            paced = self._store.paced_until(c["id"], account_id, last_campaign, last_account, gap)
            if paced and now < paced:
                return
        elif any(last is not None and (now - last).total_seconds() < gap
                 for last in (last_campaign, last_account)):
            return

        # Recipient timezone check: only send during business hours (8-17)
        # Fall back to skip if timezone is unknown
        dossier = self._recipient_dossier(send["email"], c["user_id"])
        if not _is_in_business_hours(send, now, dossier):
            return

        # A follow-up whose lead answered in the window between queueing and
        # now: drop it (the reply path usually catches this first).
        if send["step"] > 0 and self._store.is_replied(c["id"], send["email"]):
            self._store.mark_skipped(send["id"], error="lead replied")
            stats["skipped"] += 1
            return

        message = self._prepare_message(c, send, account_id, dossier, stats,
                                        generate=not self._prepare_ahead)
        if message is None:
            return
        subject, body, draft = message

        # A stored AI draft or a manually saved template may predate the
        # composition rule. Never let either route send a referral request.
        if has_referral_request(body):
            self._store.mark_failed(send["id"], error="email asks recipient for another contact")
            self._store.mark_completed_if_drained(c["id"])
            logger.warning("campaign %d: blocked referral request to %s",
                           c["id"], send["email"])
            return

        # These are separate messages, not RFC reply threads; a leading
        # "Re:" would misrepresent them to recipients and receiving servers.
        if send["step"] > 0:
            subject = re.sub(r"(?i)^\s*re:\s*", "", subject).strip()
        body = with_opt_out(body)

        if self._store.is_suppressed(c["user_id"], send["email"]):
            self._store.mark_skipped(send["id"], error="recipient opted out")
            self._store.mark_completed_if_drained(c["id"])
            stats["skipped"] += 1
            return
        creds = self._email_store.get_credentials(account_id, c["user_id"])
        if settings.DRY_RUN:
            self._store.record_simulation(send["id"], subject=subject, body=body,
                                          simulated_at=_iso(self._clock()), account_id=account_id)
            stats["simulated"] = stats.get("simulated", 0) + 1
            return
        access_token = ""
        if creds.get("provider") != "smtp":
            access_token = self._access_token(
                account_id=account_id, user_id=c["user_id"], creds=creds,
                now=now)
            if not access_token:
                self._email_store.mark_status(account_id, c["user_id"], "revoked")
                remaining, rreason = self._pick_account(c, now)
                if remaining is None and rreason == "account":
                    self._store.set_status(c["id"], status="paused",
                                           paused_reason="account")
                    stats["paused"] += 1
                logger.warning("campaign %d: token refresh failed for account %s",
                               c["id"], creds["email"])
                return

        # A running campaign can change its sending Gmail while a draft or
        # token is prepared. Never send from an account removed by that edit.
        if account_id not in self._store.campaign_accounts(c["id"]):
            return
        current_campaign = self._store.get(c["id"], c["user_id"])
        if (not current_campaign or current_campaign["status"] != "running"
                or self._store.draft_revision(c["id"]) != planned_revision
                or self._store.pending_send_state(send["id"]) != "pending"):
            return
        # The admin may press Pause while AI prepares a draft or a token is
        # refreshed. Recheck immediately before the external send request.
        if self._sending_pause_file and os.path.exists(self._sending_pause_file):
            return
        requires_dossier = (settings.EMAIL_TEMPLATE_ONLY or c.get("ai_compose")
                            or c.get("ai_personalize") or c.get("audience_source") != "own_list")
        if (self._store.is_suppressed(c["user_id"], send["email"])
                or self._recipient_blocked(send["email"], c["user_id"])
                or (requires_dossier and self._recipient_dossier(send["email"], c["user_id"]) is None)):
            self._store.mark_skipped(send["id"], error="recipient is no longer eligible")
            self._store.mark_completed_if_drained(c["id"])
            stats["skipped"] += 1
            return
        if send["step"] > 0 and self._store.is_replied(c["id"], send["email"]):
            self._store.mark_skipped(send["id"], error="lead replied")
            self._store.mark_completed_if_drained(c["id"])
            stats["skipped"] += 1
            return
        try:
            if creds.get("provider") == "smtp":
                send_result = smtp.send_smtp(
                    host=creds["smtp_host"], port=creds["smtp_port"],
                    security=creds["smtp_security"],
                    username=creds["smtp_username"], password=creds["smtp_password"],
                    from_email=creds["email"], to=send["email"],
                    subject=subject, body=body,
                )
            else:
                send_result = google.send_gmail(
                    access_token, to=send["email"], subject=subject, body=body,
                    from_email=creds["email"],
                )
        except Exception as exc:  # noqa: BLE001 — mapped below by cause
            self._on_send_error(c, send, exc, stats, account_id=account_id,
                                now=now)
            return

        if isinstance(send_result, dict) and (send_result.get("dry_run")
                or send_result.get("id") == "dry-run"):
            self._store.record_simulation(send["id"], subject=subject, body=body,
                                          simulated_at=_iso(self._clock()), account_id=account_id)
            stats["simulated"] = stats.get("simulated", 0) + 1
            return

        # Pace from Gmail's completed send, not the start of this pass (a
        # slow network call must never eat into the requested gap).
        sent_at = self._clock()
        self._store.mark_sent(send["id"], subject=subject, sent_at=_iso(sent_at),
                              account_id=account_id, body=body,
                              sender_email=creds["email"], sender_name=creds.get("display_name", ""),
                              sender_provider=creds.get("provider", ""),
                              template_variant_id=draft.get("metadata", {}).get("template_variant_id", "") if c.get("ai_compose") or settings.EMAIL_TEMPLATE_ONLY else "",
                              lead_id=draft.get("metadata", {}).get("lead_id", send["email"]) if c.get("ai_compose") or settings.EMAIL_TEMPLATE_ONLY else send["email"])
        if self._deliverability_guard is not None:
            self._deliverability_guard.record_send_accepted(
                account_id, send["id"], now=sent_at)
        stats["sent"] += 1
        logger.info("campaign %d sent to %s (step %d, account %d)",
                    c["id"], send["email"], send["step"], account_id)
        # CRM: the first outbound email moves the lead forward to
        # 'contacted'; follow-ups only append a timeline note (a reply or a
        # manually-set later stage is never walked backwards).
        if send["step"] == 0:
            self._crm_event(
                send["email"], user_id=c["user_id"], promote_to="contacted",
                note=f"email sent via campaign '{c['name']}': {subject}")
        else:
            self._crm_event(
                send["email"], user_id=c["user_id"],
                note=f"follow-up #{send['step']} sent via campaign "
                     f"'{c['name']}': {subject}")

        # Queue the next ladder rung for this lead (not_before = now +
        # after_days) — cancelled later if they reply before it fires.
        after_days = self._store.followup_after_days(
            c["id"], send["step"] + 1)
        if send["step"] < 2 and after_days is not None and not self._store.is_replied(
                c["id"], send["email"]):
            not_before = _iso(sent_at + timedelta(days=after_days))
            self._store.queue_followup(
                c["id"], send["email"], step=send["step"] + 1,
                not_before=not_before)

        self._store.mark_completed_if_drained(c["id"])

    def _prepare_message(self, c, send, account_id, dossier, stats, *, generate=True):
        draft = {}
        revision = self._store.draft_revision(c["id"])
        def cancelled():
            current = self._store.get(c["id"], c["user_id"])
            return (self._stop.is_set() or self._store.pending_send_state(send["id"]) != "pending"
                or not current or current["status"] not in {"scheduled", "running"}
                or self._store.draft_revision(c["id"]) != revision)
        # The lead's dossier is the ONLY source of template facts.
        if dossier is None and settings.EMAIL_TEMPLATE_ONLY and c.get("audience_source") != "own_list":
            self._store.mark_failed(send["id"], error="verified lead dossier required for template composition")
            self._store.mark_completed_if_drained(c["id"])
            return
        if dossier is None and not generate:
            cached = self._store.get_draft(c["id"], send["email"], send["step"], include_metadata=True)
            if (c.get("audience_source") == "own_list" and not settings.EMAIL_TEMPLATE_ONLY
                    and not c.get("ai_compose") and not c.get("ai_personalize")
                    and cached and cached.get("metadata", {}).get("prepared_plain")):
                return cached["subject"], cached["body"], cached
            self._store.invalidate_preparation(send["id"])
            return None
        if dossier is None and c.get("audience_source") == "own_list":
            try:
                domain = send["email"].rsplit("@", 1)[-1]
                needs_research = bool(settings.EMAIL_TEMPLATE_ONLY or c.get("ai_compose") or c.get("ai_personalize"))
                researched = (
                    LeadResearchService(store=self._lead_store).agent.research(
                        send["email"], domain)
                    if needs_research
                    else LeadDossier(email=send["email"], domain=domain,
                                     recommendation="nurture")
                )
                if researched.email.strip().lower() != send["email"].lower():
                    raise ValueError("Research returned another email address")
                if researched.recommendation == "skip":
                    self._store.mark_skipped(send["id"], error="recipient research was not suitable")
                    self._store.mark_completed_if_drained(c["id"])
                    stats["skipped"] += 1
                    return
                if needs_research:
                    self._lead_store.save(researched, user_id=c["user_id"])
                dossier = researched
            except Exception as exc:  # noqa: BLE001 — never send without research
                logger.warning("recipient research failed for campaign %d, %s: %s",
                               c["id"], send["email"], exc)
                if send["attempts"] + 1 >= MAX_ATTEMPTS:
                    self._store.mark_failed(send["id"], error="recipient research failed")
                    self._store.mark_completed_if_drained(c["id"])
                else:
                    self._store.bump_attempts(send["id"])
                return
        if dossier is None:
            self._store.mark_failed(send["id"], error="lead dossier not found")
            self._store.mark_completed_if_drained(c["id"])
            return
        ctx = context_for(dossier)
        if send["step"] > 0:
            fu = self._store.followup(c["id"], send["step"])
            if fu is None:  # definition vanished — honest failure, not a guess
                self._store.mark_failed(send["id"],
                                        error=f"follow-up step {send['step']} not defined")
                self._store.mark_completed_if_drained(c["id"])
                return
            subject_tmpl, body_tmpl = fu["subject"], fu["body"]
        else:
            subject_tmpl, body_tmpl = c["subject"], c["body"]
        subject = render(subject_tmpl, ctx)
        body = render_email_body(body_tmpl, ctx)
        if c.get("ai_compose") or settings.EMAIL_TEMPLATE_ONLY:
            creds = self._email_store.get_credentials(account_id, c["user_id"])
            sender_identity = {key: creds.get(key, "") for key in ["email", "display_name"]}
            if self._compose_ask is None and not settings.EMAIL_TEMPLATE_ONLY:
                self._compose_ask = JSONAsk(lane="email")
            brief, saved_signature = split_script_signature(body_tmpl)
            if send["step"] > 0 and (not brief or has_referral_request(brief)):
                brief, _ = split_script_signature(c["body"])
            previous = self._store.get_sent_message(c["id"], c["user_id"], send["email"], send["step"] - 1) \
                if send["step"] > 0 else None
            previous_body = previous["body"] if previous else ""
            if send["step"] > 0 and not previous_body:
                reason = "blocked_context: previous sent message body is not retained"
                if self._prepare_ahead:
                    raise DraftPreparationError(reason, blocked=True)
                self._store.mark_failed(send["id"], error=reason)
                self._store.mark_completed_if_drained(c["id"])
                return
            initial_draft = self._store.get_sent_message(c["id"], c["user_id"], send["email"], 0) if send["step"] > 1 else None
            initial_body = initial_draft["body"] if initial_draft else ""
            signature = (c.get("ai_signature") or "").strip() or saved_signature
            if not signature and send["step"] > 0:
                _, signature = split_script_signature(c["body"])
            model = str(getattr(self._compose_ask, "model_override", None) or
                        getattr(self._compose_ask, "model", "") or settings.AI_MODEL_EMAIL or settings.AI_MODEL)
            fingerprint = composition_fingerprint(dossier, campaign_name=c["name"],
                angle=subject_tmpl or c["subject"], brief=brief, signature=signature,
                sender_profile=c.get("sender_profile", ""), step=send["step"],
                previous_email=previous_body, initial_email=initial_body,
                email_account=sender_identity, model=model, campaign=c)
            draft = self._store.get_draft(c["id"], send["email"], send["step"], include_metadata=True)
            if draft and not cached_draft_valid(draft, dossier, fingerprint=fingerprint,
                                                signature=signature,
                                                previous_email=previous_body,
                                                initial_email=initial_body,
                                                campaign=c, email_account=sender_identity,
                                                sender_details=brief + "\n" + c.get("sender_profile", "")):
                draft = None
            if draft is None and not generate:
                self._store.invalidate_preparation(send["id"])
                return None
            if draft is None:
                try:
                    with ai_work(c["user_id"], lane="email", cancel=cancelled):
                        # Admission precedes the composer's own response budget.
                        if settings.EMAIL_TEMPLATE_ONLY:
                            draft = compose_email(
                                self._compose_ask, dossier, campaign_name=c["name"],
                                angle=subject_tmpl or c["subject"], brief=brief,
                                signature=signature,
                                sender_profile=c.get("sender_profile", ""),
                                step=send["step"],
                                previous_email=previous_body,
                                initial_email=initial_body,
                                campaign=c,
                                email_account=sender_identity,
                            )
                        else:
                            with ai_slot(settings.AI_BASE_URL, model,
                                    lease_seconds=settings.AI_QUEUE_WAIT_S+300, cancel=cancelled):
                                draft = compose_email(
                                    self._compose_ask, dossier, campaign_name=c["name"],
                                    angle=subject_tmpl or c["subject"], brief=brief,
                                    signature=signature,
                                    sender_profile=c.get("sender_profile", ""),
                                    step=send["step"],
                                    previous_email=previous_body,
                                    initial_email=initial_body,
                                    campaign=c,
                                    email_account=sender_identity,
                                )
                    if draft.get("status") == "compose_failed" or draft.get("_compose_failed"):
                        fail_reason = draft.get("_failure_reason", "QA failed after 3 attempts")
                        if self._prepare_ahead:
                            raise DraftPreparationError("compose_failed: " + fail_reason)
                        logger.warning("campaign %d: lead %s marked compose_failed: %s",
                                       c["id"], send["email"], fail_reason)
                        self._store.mark_failed(send["id"], error=f"compose_failed: {fail_reason}")
                        self._store.mark_completed_if_drained(c["id"])
                        return
                except Exception as exc:  # noqa: BLE001 — never send a broken AI draft
                    if self._prepare_ahead:
                        raise
                    logger.warning("AI email for campaign %d, lead %s failed: %s",
                                   c["id"], send["email"], exc)
                    if send["attempts"] + 1 >= MAX_ATTEMPTS:
                        self._store.mark_failed(send["id"], error="AI draft could not be created")
                        self._store.mark_completed_if_drained(c["id"])
                    else:
                        self._store.bump_attempts(send["id"])
                    return
                self._store.set_draft(c["id"], send["email"], send["step"],
                                      draft["subject"], draft["body"], metadata=draft["metadata"])
            subject, body = draft["subject"], draft["body"]
            if draft.get("metadata", {}).get("template_variant_id"):
                try:
                    reserved = self._store.reserve_template_subject(
                        c["id"], send["email"], send["step"], draft["metadata"].get("subject_choices", []),
                        company_key=draft["metadata"].get("company_key", ""),
                        lead_id=draft["metadata"].get("lead_id", send["email"]),
                        pattern_cap=settings.EMAIL_SUBJECT_PATTERN_CAP,
                    )
                except ValueError as error:
                    self._store.mark_failed(send["id"], error=f"compose_failed: {error}")
                    self._store.mark_completed_if_drained(c["id"])
                    return
                if (reserved["subject"] != subject or
                        reserved["template_variant_id"] != draft["metadata"]["template_variant_id"]):
                    subject = reserved["subject"]
                    draft["subject"] = subject
                    draft["template_variant_id"] = reserved["template_variant_id"]
                    draft["metadata"]["template_variant_id"] = reserved["template_variant_id"]
                    draft["metadata"]["subject_pattern_id"] = reserved["subject_pattern_id"]
                    draft["metadata"]["content_digest"] = draft_digest(subject, body)
                    self._store.set_draft(c["id"], send["email"], send["step"], subject, body, metadata=draft["metadata"])
        # Legacy mode keeps its existing user-written script and AI hook.
        elif send["step"] == 0 and c.get("ai_personalize"):
            if not generate and self._store.get_hook(c["id"], send["email"]) is None:
                self._store.invalidate_preparation(send["id"])
                return None
            body = self._with_hook(c, send, dossier, body)

        return subject, body, draft

    def _with_hook(self, c: dict[str, Any], send: dict[str, Any],
                   dossier: Any, body: str) -> str:
        """Assemble the personalized opening: greeting, then the AI opening
        line, then the user's script (its own leading greeting removed so
        the email greets exactly once). The hook is cached per (campaign,
        lead); an AI failure still gets the uniform greeting + plain script
        (logged) and never blocks the campaign."""
        hook = self._store.get_hook(c["id"], send["email"])
        if hook is None:
            if self._ai_ask is None:
                self._ai_ask = default_ask()
            try:
                hook = generate_hook(self._ai_ask, dossier)
            except Exception as exc:  # noqa: BLE001 — best-effort by design
                if self._prepare_ahead:
                    raise
                logger.warning("AI opening line for %s failed: %s "
                               "(sending without one)", send["email"], exc)
                hook = ""  # uniform opening, no cached empty on a FAILURE
            else:
                self._store.set_hook(c["id"], send["email"], hook)
        from app.campaigns.compose_adapter import prepare_evidence
        checked = prepare_evidence(dossier, source_fetcher=lambda url: "")
        return assemble_opening(checked, validate_hook(hook, checked), body)

    def _crm_event(self, email: str, *, user_id: str,
                   note: str, promote_to: str | None = None) -> None:
        """Append a CRM timeline note, and move the stage FORWARD to
        ``promote_to`` only when that is genuinely a step ahead (a lead
        already at 'meeting' who replies is not demoted to 'replied')."""
        if promote_to is None:
            self._lead_store.set_crm(email, note=note, user_id=user_id,
                                     username="")
            return
        current = (self._lead_store.get_crm(email) or {}).get("crm_status", "")
        if (current in CRM_STATUSES and promote_to in CRM_STATUSES
                and CRM_STATUSES.index(current) >= CRM_STATUSES.index(promote_to)):
            self._lead_store.set_crm(email, note=note, user_id=user_id,
                                     username="")
        else:
            self._lead_store.set_crm(email, status=promote_to, note=note,
                                     user_id=user_id, username="")

    def _access_token(self, *, account_id: int, user_id: str,
                      creds: dict[str, Any], now: datetime) -> str:
        """Delegates to the shared ``ensure_access_token`` (also used by the
        campaigns test-send endpoint — one refresh path, not two)."""
        return ensure_access_token(
            self._email_store, account_id=account_id, user_id=user_id,
            creds=creds, now=now)

    def _on_send_error(self, c: dict[str, Any], send: dict[str, Any],
                       exc: Exception, stats: dict[str, int], *,
                       account_id: int, now: datetime) -> None:
        """Map a Gmail failure to the honest campaign/account action (E5:
        account-scoped — a sick account steps aside, the campaign only
        pauses when NO account is left)."""
        resp = getattr(exc, "response", None)
        code = resp.status_code if resp is not None else None
        if isinstance(exc, smtplib.SMTPRecipientsRefused) and self._bounce_store is not None:
            refusal = next((v for k, v in exc.recipients.items()
                            if k.lower() == send["email"].lower()), None)
            if refusal is not None:
                smtp_code, message = refusal
                reason = message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message)
                if int(smtp_code) >= 500 and invalid_recipient_reason(reason):
                    self._store.record_bounce(
                        c["id"], send["email"], account_id=account_id,
                        reason=f"SMTP {smtp_code}: {reason[:150]}",
                    )
                    self._bounce_store.record(
                        send["email"], "bounced", hard_bounce=True,
                        evidence=f"SMTP {smtp_code}: {reason[:150]}",
                    )
                    if self._deliverability_guard is not None:
                        if self._deliverability_guard.record_delivery_failure(
                                account_id, send["id"], sent_at=now):
                            self._store.pause_for_account(
                                account_id, reason="deliverability")
                    self._cleanup_hard_bounces()
                    return
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            self._email_store.mark_status(account_id, c["user_id"], "revoked")
            remaining, reason = self._pick_account(c, now)
            if remaining is None and reason == "account":
                self._store.set_status(c["id"], status="paused", paused_reason="account")
                stats["paused"] += 1
            logger.warning("campaign %d: SMTP login failed for account %d", c["id"], account_id)
            return
        if isinstance(exc, smtplib.SMTPResponseException) and 400 <= exc.smtp_code < 500:
            code = 429
        if code == 429:
            # Rate limited: cool THIS account down, self-healing. The
            # campaign pauses only when no other account is available.
            self._cooldowns[account_id] = now + timedelta(
                seconds=RATE_LIMIT_COOLDOWN_S)
            remaining, reason = self._pick_account(c, now)
            if remaining is None and reason == "rate_limited":
                resume_at = self._earliest_cooldown(c, now)
                self._store.set_status(
                    c["id"], status="paused", paused_reason="rate_limited",
                    resume_at=resume_at)
                stats["paused"] += 1
                logger.warning(
                    "campaign %d: all accounts rate-limited -> paused, "
                    "auto-resume at %s", c["id"], resume_at)
            else:
                logger.warning(
                    "campaign %d: account %d rate-limited -> cooling down, "
                    "other accounts continue", c["id"], account_id)
            return
        if code in (401, 403):
            # Grant revoked / permission gone: the account is unhealthy and
            # steps aside (marked revoked). The campaign pauses only when no
            # healthy account remains; it auto-resumes on reconnect.
            self._email_store.mark_status(account_id, c["user_id"], "revoked")
            remaining, reason = self._pick_account(c, now)
            if remaining is None and reason == "account":
                self._store.set_status(c["id"], status="paused",
                                       paused_reason="account")
                stats["paused"] += 1
            logger.warning("campaign %d: Gmail %s on account %d -> "
                           "account marked revoked", c["id"], code, account_id)
            return
        # Anything else: count the attempt, retry while budget remains.
        attempts = send.get("attempts", 0) + 1
        if attempts >= MAX_ATTEMPTS:
            self._store.mark_failed(send["id"], error=str(exc)[:300])
            logger.warning("campaign %d: send to %s failed for good: %s",
                           c["id"], send["email"], exc)
            self._store.mark_completed_if_drained(c["id"])
        else:
            logger.info("campaign %d: send to %s failed (%s), will retry",
                        c["id"], send["email"], exc)
            self._store.bump_attempts(send["id"])


# App-level singleton wiring (lifespan start/stop; tests never touch this).
_scheduler: CampaignScheduler | None = None


def get_scheduler() -> CampaignScheduler:
    """The process-wide scheduler, wired to the real stores."""
    global _scheduler
    if _scheduler is None:
        from app.email_accounts.store import get_email_store
        from app.campaigns.store import get_campaign_store
        from app.api.v1.leads import _store as lead_store
        # P5-Lite bounce learning (best-effort: a broken store only turns
        # the learning loop off, sends are unaffected).
        try:
            from app.email.bounce_learning import BounceStore

            bounce_store = BounceStore()
        except Exception:  # noqa: BLE001
            logger.info("bounce store unavailable — outcome learning off",
                        exc_info=True)
            bounce_store = None
        campaign_store = get_campaign_store()
        _scheduler = CampaignScheduler(
            campaign_store, get_email_store(), lead_store,
            bounce_store=bounce_store,
            prepare_ahead=settings.EMAIL_PREPARE_AHEAD_ENABLED,
            verifier=None,
            deliverability_guard=DeliverabilityGuard(os.path.join(
                os.path.dirname(campaign_store._db_path),
                "deliverability_guard.db")),
            sending_pause_file=os.path.join(
                os.path.dirname(campaign_store._db_path),
                "campaign_sending_paused.flag"),
        )
    return _scheduler
