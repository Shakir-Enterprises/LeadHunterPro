"""PostgreSQL twin of :class:`app.campaigns.store.CampaignStore`.

The SQLite store keeps its tenant scoping in the statement: every read and every
write carries a ``WHERE c.tenant_id = ?`` clause, and a deployment-wide query is
one that simply forgets it. That is a convention, and a convention is only as
good as the next person to write a query.

PostgreSQL replaces the convention with a wall. Every campaign table carries a
``tenant_id``, row level security is ``FORCE``d on all of them, and the policy
compares the row's company against ``platform.current_tenant()`` -- which the
connection's transaction set from the tenant it was opened for. A statement in
this module that forgot its company would not read another company's rows; it
would read *none*, which is the safe direction to fail in and the reason this
adapter does not repeat the tenant predicate everywhere the SQLite store does.

Two things this adapter does NOT do
-----------------------------------

**It does not fall back.** :meth:`PostgresCampaignStore._connect` refuses a
connection that is not the ``leadhunter_app`` runtime role, and
:func:`app.campaigns.store_factory.request_campaign_store` refuses a request with
no tenant rather than reaching for the shared SQLite store. Row level security
does not bind a table's owner or a superuser, so a port that quietly ran as
either would have every policy evaluate to "allow" while looking correct.

**It does not invent a tenant.** ``tenant_id=None`` raises here. ``None`` means
"no company", and for a campaign that is never a legal request -- the SQLite
store already refuses it in multi-tenant mode (``_campaign_tenant``), and the
refusal is what the routes turn into an honest 503 through
``NoTenantContext``.

Timestamps
----------

The SQLite store speaks ISO-8601 text and spells "unset" as ``''``. PostgreSQL
uses ``timestamptz`` and ``NULL``. :func:`_ts` and :func:`_at` convert at the
boundary in one direction each, so the dictionaries this adapter returns have
exactly the shape the SQLite store returns and the API layer cannot tell which
engine answered.

Cross-domain values
-------------------

``account_id`` points into ``email_accounts``, which is still a SQLite file. It
is a plain integer here, never a foreign key: the two domains migrate
independently, and a constraint between them would tie this port to that one.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from app.auth.models import _now
from app.campaigns.store import CAMPAIGN_STATUSES
from app.campaigns.tracking import is_repeat_view, is_sender_selfcheck
from app.core.store_backend import BACKEND_POSTGRES, open_connection, store_backend
from app.core.tenant_transaction import tenant_transaction

#: The campaign columns every read selects, in the order
#: :meth:`PostgresCampaignStore._campaign` unpacks them. Named once so a read and
#: the reader cannot drift apart -- the shape is what the API's response model
#: validates against.
_CAMPAIGN_COLS = (
    "id, user_id, account_id, name, subject, body, status, paused_reason, "
    "resume_at, start_at, daily_limit, delay_min_s, delay_max_s, "
    "ai_personalize, created_at, updated_at"
)


def _required_tenant(tenant_id: str | None) -> str:
    """The company this call acts for, or a refusal.

    A blank string is refused for the same reason ``tenant_transaction`` refuses
    it: it reaches the database as the same empty value ``None`` does, so a
    caller that meant to name a company and passed ``"  "`` would get an
    unrestricted-by-accident read that looks identical to a deliberate one.
    """
    if tenant_id is None:
        raise ValueError("tenant_id is required for the PostgreSQL campaign store")
    if not tenant_id.strip():
        raise ValueError("tenant_id must not be blank")
    return tenant_id


def _ts(value: Any) -> str:
    """A timestamp column as the ISO-8601 string the SQLite store would return.

    ``NULL`` becomes the empty string, which is how every unset timestamp is
    spelled in the API: ``sent_at=''`` means "not sent yet", not "sent at the
    epoch".
    """
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _at(value: Any) -> datetime | None:
    """An ISO-8601 string (or ``''``) as a timestamp for a bind parameter.

    The inverse of :func:`_ts`, and deliberately permissive: a ``datetime`` is
    passed through untouched, an empty/blank value is ``None``, and anything
    unparseable raises rather than silently becoming "now" -- a bad timestamp
    that resolved to the current moment would schedule a send that was never
    scheduled.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    return datetime.fromisoformat(text)


def _day_bounds(day: str = "") -> tuple[datetime, datetime]:
    """The UTC half-open day ``[start, end)`` a ``YYYY-MM-DD`` names."""
    if day:
        start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    else:
        start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _empty_counts() -> dict[str, Any]:
    return {
        "pending": 0, "sent": 0, "failed": 0, "skipped": 0, "replied": 0,
        "step0_sent": 0, "step0_pending": 0, "step0_failed": 0, "step0_skipped": 0,
        "step0_total": 0,
        "followup_count": 0,
        "followup_sent": 0, "followup_pending": 0, "followup_failed": 0, "followup_skipped": 0,
        "next_followup_at": "",
    }


class PostgresCampaignStore:
    """Tenant-bound campaign persistence on PostgreSQL.

    A fresh instance is built per request (or per scheduler pass); it holds no
    connection and no tenant. The tenant is threaded through every call because
    that is what ``tenant_transaction`` needs to set the context the row level
    security policies read -- binding it at construction would make the object
    unsafe to share, and the API layer builds one per request precisely because a
    shared one cannot carry a company.
    """

    def _connect(self):
        """A connection as the runtime role, or a refusal.

        The role check is not ceremony. ``FORCE ROW LEVEL SECURITY`` binds a
        table's owner, but it does not bind a superuser, and a superuser
        connection would answer every policy with "allow" while this module still
        looked correct in review.
        """
        if store_backend("campaigns") != BACKEND_POSTGRES:
            raise RuntimeError("campaigns PostgreSQL backend is not selected")
        conn = open_connection("campaigns", "")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_user")
                role = cur.fetchone()["current_user"]
            conn.rollback()
            if role != "leadhunter_app":
                raise RuntimeError(
                    "campaigns PostgreSQL store requires the leadhunter_app "
                    "runtime role; row level security does not bind a superuser "
                    "or a table owner"
                )
            return conn
        except BaseException:
            conn.close()
            raise

    # -- Row shaping -------------------------------------------------------

    @staticmethod
    def _campaign(row: Sequence[Any], counts: dict[str, int]) -> dict[str, Any]:
        """One ``campaigns`` row as the API's campaign shape.

        Field-for-field the same dictionary
        :meth:`CampaignStore._row_to_campaign` builds, including the progress
        counts, so the response models and the frontend are unchanged.
        """
        return {
            "id": int(row["id"]), "user_id": row["user_id"], "account_id": int(row["account_id"]),
            "name": row["name"], "subject": row["subject"], "body": row["body"], "status": row["status"],
            "paused_reason": row["paused_reason"] or "", "resume_at": _ts(row["resume_at"]),
            "start_at": _ts(row["start_at"]), "daily_limit": int(row["daily_limit"]),
            "delay_min_s": int(row["delay_min_s"]), "delay_max_s": int(row["delay_max_s"]),
            "ai_personalize": bool(row["ai_personalize"]),
            "created_at": _ts(row["created_at"]), "updated_at": _ts(row["updated_at"]),
            "pending": counts.get("pending", 0),
            "sent": counts.get("sent", 0),
            "failed": counts.get("failed", 0),
            "skipped": counts.get("skipped", 0),
            "replied": counts.get("replied", 0),
            "step0_sent": counts.get("step0_sent", 0),
            "step0_pending": counts.get("step0_pending", 0),
            "step0_failed": counts.get("step0_failed", 0),
            "step0_skipped": counts.get("step0_skipped", 0),
            "step0_total": counts.get("step0_total", 0),
            "followup_count": counts.get("followup_count", 0),
            "followup_sent": counts.get("followup_sent", 0),
            "followup_pending": counts.get("followup_pending", 0),
            "followup_failed": counts.get("followup_failed", 0),
            "followup_skipped": counts.get("followup_skipped", 0),
            "next_followup_at": counts.get("next_followup_at", ""),
        }

    @staticmethod
    def _counts(cur: Any, campaign_ids: list[int]) -> dict[int, dict[str, Any]]:
        """Per-campaign send-state tallies plus the reply count.

        Read under the same tenant context as the campaigns themselves, so a
        campaign id that belongs to another company contributes nothing rather
        than inflating a tally.
        """
        if not campaign_ids:
            return {}
        out: dict[int, dict[str, Any]] = {
            cid: _empty_counts() for cid in campaign_ids
        }
        cur.execute(
            "SELECT campaign_id, state, COUNT(*) AS cnt FROM lead_hunter.campaign_sends "
            "WHERE campaign_id = ANY(%s) GROUP BY campaign_id, state",
            (list(campaign_ids),),
        )
        for row in cur.fetchall():
            out.setdefault(int(row["campaign_id"]), _empty_counts())[row["state"]] = int(row["cnt"])
        cur.execute(
            "SELECT campaign_id, COUNT(*) AS cnt FROM lead_hunter.campaign_replies "
            "WHERE campaign_id = ANY(%s) GROUP BY campaign_id",
            (list(campaign_ids),),
        )
        for row in cur.fetchall():
            out.setdefault(int(row["campaign_id"]), _empty_counts())["replied"] = int(row["cnt"])

        # Step breakdown (step 0 vs step > 0)
        cur.execute(
            "SELECT campaign_id, CASE WHEN step = 0 THEN 0 ELSE 1 END AS is_fu, state, COUNT(*) AS cnt "
            "FROM lead_hunter.campaign_sends WHERE campaign_id = ANY(%s) "
            "GROUP BY campaign_id, CASE WHEN step = 0 THEN 0 ELSE 1 END, state",
            (list(campaign_ids),),
        )
        for row in cur.fetchall():
            cid = int(row["campaign_id"])
            counts = out.setdefault(cid, _empty_counts())
            if row["is_fu"] == 0:
                counts[f"step0_{row['state']}"] = int(row["cnt"])
            else:
                counts[f"followup_{row['state']}"] = counts.get(f"followup_{row['state']}", 0) + int(row["cnt"])

        for cid in campaign_ids:
            counts = out.setdefault(cid, _empty_counts())
            counts["step0_total"] = (counts.get("step0_sent", 0) +
                                     counts.get("step0_pending", 0) +
                                     counts.get("step0_failed", 0) +
                                     counts.get("step0_skipped", 0))

        # Followup ladder count
        cur.execute(
            "SELECT campaign_id, COUNT(*) AS cnt FROM lead_hunter.campaign_followups "
            "WHERE campaign_id = ANY(%s) GROUP BY campaign_id",
            (list(campaign_ids),),
        )
        for row in cur.fetchall():
            out.setdefault(int(row["campaign_id"]), _empty_counts())["followup_count"] = int(row["cnt"])

        # Earliest pending follow-up time
        cur.execute(
            "SELECT campaign_id, MIN(not_before) AS next_nb FROM lead_hunter.campaign_sends "
            "WHERE campaign_id = ANY(%s) AND state = 'pending' AND not_before IS NOT NULL "
            "GROUP BY campaign_id",
            (list(campaign_ids),),
        )
        for row in cur.fetchall():
            nb = row["next_nb"]
            out.setdefault(int(row["campaign_id"]), _empty_counts())["next_followup_at"] = (
                nb.isoformat() if hasattr(nb, "isoformat") else str(nb or "")
            )

        return out

    # -- Create ------------------------------------------------------------

    def create(
        self, user_id: str, *, account_id: int, name: str, subject: str,
        body: str, emails: list[str], start_at: str,
        daily_limit: int = 30, delay_min_s: int = 180, delay_max_s: int = 420,
        followups: list[dict[str, Any]] | None = None,
        account_ids: list[int] | None = None,
        ai_personalize: bool = False,
        tenant_id: str | None = None,
        recipient_limit: int | None = None,
    ) -> dict[str, Any]:
        """One campaign + its pending step-0 queue + its follow-up ladder.

        Same reservation rule as the SQLite store and for the same reason: a lead
        already queued in another of this user's campaigns is unavailable even
        when nothing has been sent yet, and the reservation is taken in the same
        transaction that writes the new queue so two campaigns created at once
        cannot both claim the same address. The user row is locked ``FOR UPDATE``
        to serialize those two transactions against each other -- SQLite gets the
        same effect from ``BEGIN IMMEDIATE``.
        """
        tenant_id = _required_tenant(tenant_id)
        seen: list[str] = []
        for e in emails:
            clean = e.strip().lower()
            if clean and clean not in seen:
                seen.append(clean)
        accounts = [account_id]
        for a in account_ids or []:
            if a and int(a) not in accounts:
                accounts.append(int(a))
        now = datetime.now(timezone.utc)

        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT id FROM platform.users "
                    "WHERE id = %s AND tenant_id = %s AND status = 'active' "
                    "FOR UPDATE",
                    (user_id, tenant_id),
                )
                if cur.fetchone() is None:
                    raise PermissionError(
                        "active campaign user is not in tenant"
                    )

                cur.execute(
                    "SELECT DISTINCT lower(s.email) AS email FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "WHERE c.user_id = %s AND s.step = 0",
                    (user_id,),
                )
                reserved = {r["email"] for r in cur.fetchall()}
                available = [email for email in seen if email not in reserved]
                if recipient_limit is not None:
                    available = available[:recipient_limit]
                    if len(available) < recipient_limit:
                        raise ValueError(
                            "Some leads were reserved by another campaign. "
                            "Refresh the audience and try again."
                        )
                if not available:
                    raise ValueError(
                        "No available recipients remain for this campaign"
                    )
                excluded = len(seen) - len(
                    [email for email in seen if email not in reserved]
                )

                cur.execute(
                    "INSERT INTO lead_hunter.campaigns "
                    "(tenant_id, user_id, account_id, name, subject, body, status, "
                    " start_at, daily_limit, delay_min_s, delay_max_s, "
                    " ai_personalize, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, 'scheduled', %s, %s, %s, %s, "
                    "        %s, %s, %s) RETURNING id",
                    (tenant_id, user_id, int(account_id), name, subject, body,
                     _at(start_at), int(daily_limit), int(delay_min_s),
                     int(delay_max_s), bool(ai_personalize), now, now),
                )
                campaign_id = int(cur.fetchone()["id"])

                cur.executemany(
                    "INSERT INTO lead_hunter.campaign_sends "
                    "(campaign_id, tenant_id, email) VALUES (%s, %s, %s)",
                    [(campaign_id, tenant_id, email) for email in available],
                )
                cur.executemany(
                    "INSERT INTO lead_hunter.campaign_accounts "
                    "(campaign_id, tenant_id, account_id) VALUES (%s, %s, %s) "
                    "ON CONFLICT (campaign_id, account_id) DO NOTHING",
                    [(campaign_id, tenant_id, a) for a in accounts],
                )
                for i, fu in enumerate(followups or []):
                    cur.execute(
                        "INSERT INTO lead_hunter.campaign_followups "
                        "(campaign_id, tenant_id, step, after_days, subject, body) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (campaign_id, tenant_id, i + 1, int(fu["after_days"]),
                         fu["subject"], fu["body"]),
                    )
        finally:
            conn.close()

        result = self.get(campaign_id, user_id, tenant_id=tenant_id) or {}
        result["excluded"] = excluded
        return result

    # -- Read --------------------------------------------------------------

    def get(self, campaign_id: int, user_id: str,
            tenant_id: str | None = None) -> dict[str, Any] | None:
        """One campaign (None when missing or not the caller's) + progress."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    f"SELECT {_CAMPAIGN_COLS} FROM lead_hunter.campaigns "
                    "WHERE id = %s AND user_id = %s",
                    (campaign_id, user_id),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                counts = self._counts(cur, [campaign_id]).get(campaign_id, {})
                out = self._campaign(row, counts)
                out["account_ids"] = self._accounts(cur, campaign_id)
                return out
        finally:
            conn.close()

    def list_for_user(self, user_id: str,
                      tenant_id: str | None = None) -> list[dict[str, Any]]:
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    f"SELECT {_CAMPAIGN_COLS} FROM lead_hunter.campaigns "
                    "WHERE user_id = %s ORDER BY id DESC",
                    (user_id,),
                )
                rows = cur.fetchall()
                counts = self._counts(cur, [int(r["id"]) for r in rows])
                out = [
                    self._campaign(r, counts.get(int(r["id"]), {})) for r in rows
                ]
                for campaign in out:
                    campaign["account_ids"] = self._accounts(cur, campaign["id"])
                return out
        finally:
            conn.close()

    @staticmethod
    def _accounts(cur: Any, campaign_id: int) -> list[int]:
        """The campaign's sending accounts, primary first (E5).

        The primary (``campaigns.account_id``) always leads, even if a later edit
        left the join table out of order -- the same repair the SQLite store
        makes after reading.
        """
        cur.execute(
            "SELECT ca.account_id FROM lead_hunter.campaign_accounts ca "
            "WHERE ca.campaign_id = %s",
            (campaign_id,),
        )
        ids = [int(r["account_id"]) for r in cur.fetchall()]
        cur.execute(
            "SELECT account_id FROM lead_hunter.campaigns WHERE id = %s",
            (campaign_id,),
        )
        row = cur.fetchone()
        if row is not None and int(row["account_id"]) in ids:
            ids.remove(int(row["account_id"]))
            ids.insert(0, int(row["account_id"]))
        return ids

    def campaign_accounts(self, campaign_id: int,
                          tenant_id: str | None = None) -> list[int]:
        """The campaign's sending accounts, primary first (public shape)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                return self._accounts(cur, campaign_id)
        finally:
            conn.close()

    def sends(self, campaign_id: int, user_id: str, limit: int = 200,
              tenant_id: str | None = None) -> list[dict[str, Any]] | None:
        """The send queue (pending first, then the terminal states).

        ``None`` when the campaign is not the caller's -- the routes turn that
        into a 404 rather than an empty list, so "not yours" and "nothing queued
        yet" stay distinguishable.
        """
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.campaigns "
                    "WHERE id = %s AND user_id = %s",
                    (campaign_id, user_id),
                )
                if cur.fetchone() is None:
                    return None
                cur.execute(
                    "SELECT s.id, s.email, s.step, s.state, s.subject, s.sent_at, "
                    "s.not_before, s.attempts, s.error, "
                    "COALESCE(NULLIF(s.account_id, 0), c.account_id) AS account_id, "
                    "s.opened_at, s.opened_count, r.received_at "
                    "FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "LEFT JOIN lead_hunter.campaign_replies r "
                    "ON r.campaign_id = s.campaign_id AND r.email = s.email "
                    "WHERE s.campaign_id = %s "
                    "ORDER BY CASE s.state WHEN 'pending' THEN 0 ELSE 1 END, s.id "
                    "LIMIT %s",
                    (campaign_id, int(limit)),
                )
                return [
                    {"id": int(r["id"]), "email": r["email"], "step": int(r["step"]),
                     "state": r["state"], "subject": r["subject"] or "", "sent_at": _ts(r["sent_at"]),
                     "not_before": _ts(r["not_before"]), "attempts": int(r["attempts"]),
                     "error": r["error"] or "", "account_id": int(r["account_id"] or 0),
                     "opened_at": _ts(r["opened_at"]), "opened_count": int(r["opened_count"] or 0),
                     "replied_at": _ts(r["received_at"])}
                    for r in cur.fetchall()
                ]
        finally:
            conn.close()

    def followups(self, campaign_id: int,
                  tenant_id: str | None = None) -> list[dict[str, Any]]:
        """The campaign's follow-up definitions, in step order."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT step, after_days, subject, body "
                    "FROM lead_hunter.campaign_followups "
                    "WHERE campaign_id = %s ORDER BY step ASC",
                    (campaign_id,),
                )
                return [
                    {"step": int(r["step"]), "after_days": int(r["after_days"]),
                     "subject": r["subject"], "body": r["body"]}
                    for r in cur.fetchall()
                ]
        finally:
            conn.close()

    def followup(self, campaign_id: int, step: int,
                 tenant_id: str | None = None) -> dict[str, Any] | None:
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT step, after_days, subject, body "
                    "FROM lead_hunter.campaign_followups "
                    "WHERE campaign_id = %s AND step = %s",
                    (campaign_id, int(step)),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return {"step": int(row["step"]), "after_days": int(row["after_days"]),
                        "subject": row["subject"], "body": row["body"]}
        finally:
            conn.close()

    def followup_after_days(self, campaign_id: int, step: int,
                            tenant_id: str | None = None) -> int | None:
        """The ``after_days`` of one follow-up step (None = no such step)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT after_days FROM lead_hunter.campaign_followups "
                    "WHERE campaign_id = %s AND step = %s",
                    (campaign_id, int(step)),
                )
                row = cur.fetchone()
                return int(row["after_days"]) if row else None
        finally:
            conn.close()

    def recipient_status(
        self, user_id: str, tenant_id: str | None = None,
    ) -> dict[str, list[str]]:
        """All first-send addresses allocated to this user's campaigns."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT lower(s.email) AS email, s.state FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "WHERE c.user_id = %s AND s.step = 0",
                    (user_id,),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        queued = sorted({r["email"] for r in rows if r["state"] != "sent"})
        emailed = sorted({r["email"] for r in rows if r["state"] == "sent"})
        return {"queued": queued, "emailed": emailed}

    def already_sent_emails(self, user_id: str, emails: list[str],
                            tenant_id: str | None = None) -> set[str]:
        """Which of these addresses were ALREADY sent to (any of this user's
        campaigns)? Never double-email a lead."""
        tenant_id = _required_tenant(tenant_id)
        if not emails:
            return set()
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT DISTINCT s.email FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "WHERE c.user_id = %s AND s.state = 'sent' "
                    "AND s.email = ANY(%s)",
                    (user_id, list(emails)),
                )
                return {r["email"] for r in cur.fetchall()}
        finally:
            conn.close()

    def activity_for_user(
        self, user_id: str, tenant_id: str | None = None,
        limit: int = 100, offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Sent rows across campaigns, newest first, with detected replies."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT s.id, s.email, s.step, s.sent_at, s.subject, "
                    "CASE WHEN s.account_id > 0 THEN s.account_id "
                    "     ELSE c.account_id END, "
                    "c.id, c.name, r.received_at, r.subject "
                    "FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "LEFT JOIN lead_hunter.campaign_replies r "
                    "ON r.campaign_id = c.id AND r.email = s.email "
                    "WHERE c.user_id = %s AND s.state = 'sent' "
                    "ORDER BY s.sent_at DESC NULLS LAST, s.id DESC "
                    "LIMIT %s OFFSET %s",
                    (user_id, int(limit), int(offset)),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        return [
            {"send_id": int(r["id"]), "email": r["email"], "step": int(r["step"]),
             "sent_at": _ts(r["sent_at"]), "subject": r["subject"] or "",
             "account_id": int(r["account_id"]), "campaign_id": int(r["id"]),
             "campaign_name": r["name"], "replied_at": _ts(r["received_at"]),
             "reply_subject": r["subject"] or ""}
            for r in rows
        ]

    def bounces(
        self, campaign_id: int, user_id: str, tenant_id: str | None = None,
    ) -> list[dict[str, Any]] | None:
        """The campaign's recorded bounces (None = not the caller's campaign)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.campaigns "
                    "WHERE id = %s AND user_id = %s",
                    (campaign_id, user_id),
                )
                if cur.fetchone() is None:
                    return None
                cur.execute(
                    "SELECT email, account_id, bounced_at, reason "
                    "FROM lead_hunter.campaign_bounces "
                    "WHERE campaign_id = %s ORDER BY bounced_at DESC",
                    (campaign_id,),
                )
                return [
                    {"email": r["email"], "account_id": int(r["account_id"] or 0),
                     "bounced_at": _ts(r["bounced_at"]), "reason": r["reason"] or ""}
                    for r in cur.fetchall()
                ]
        finally:
            conn.close()

    def recipient_history(
        self, send_id: int, user_id: str, tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        """All saved send steps and outcomes for one owned campaign recipient."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT s.campaign_id, s.email, c.name "
                    "FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "WHERE s.id = %s AND c.user_id = %s",
                    (send_id, user_id),
                )
                anchor = cur.fetchone()
                if anchor is None:
                    return None
                campaign_id, email, campaign_name = int(anchor["campaign_id"]), anchor["email"], anchor["name"]
                cur.execute(
                    "SELECT s.id, s.step, s.state, s.subject, s.sent_at, "
                    "s.not_before, s.error, "
                    "CASE WHEN s.account_id > 0 THEN s.account_id "
                    "     ELSE c.account_id END "
                    "FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "WHERE s.campaign_id = %s AND s.email = %s "
                    "ORDER BY s.step, s.id",
                    (campaign_id, email),
                )
                sends = cur.fetchall()
                cur.execute(
                    "SELECT received_at, subject FROM lead_hunter.campaign_replies "
                    "WHERE campaign_id = %s AND email = %s",
                    (campaign_id, email),
                )
                reply = cur.fetchone()
                cur.execute(
                    "SELECT bounced_at, reason FROM lead_hunter.campaign_bounces "
                    "WHERE campaign_id = %s AND email = %s",
                    (campaign_id, email),
                )
                bounce = cur.fetchone()
        finally:
            conn.close()
        return {
            "campaign_id": campaign_id, "campaign_name": campaign_name,
            "email": email,
            "sends": [
                {"send_id": int(r["id"]), "step": int(r["step"]), "state": r["state"],
                 "subject": r["subject"] or "", "sent_at": _ts(r["sent_at"]),
                 "not_before": _ts(r["not_before"]), "error": r["error"] or "",
                 "account_id": int(r["account_id"])}
                for r in sends
            ],
            "reply": ({"received_at": _ts(reply["received_at"]), "subject": reply["subject"]}
                      if reply else None),
            "bounce": ({"bounced_at": _ts(bounce["bounced_at"]), "reason": bounce["reason"]}
                       if bounce else None),
        }

    def reply_context(
        self, send_id: int, user_id: str, tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Owner-only context needed to fetch one detected reply from Gmail."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT s.email, s.sent_at, "
                    "CASE WHEN s.account_id > 0 THEN s.account_id "
                    "     ELSE c.account_id END, "
                    "r.received_at, r.subject "
                    "FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "JOIN lead_hunter.campaign_replies r "
                    "ON r.campaign_id = c.id AND r.email = s.email "
                    "WHERE s.id = %s AND c.user_id = %s AND s.state = 'sent'",
                    (send_id, user_id),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {"email": row["email"], "sent_at": _ts(row["sent_at"]), "account_id": int(row["account_id"]),
                "replied_at": _ts(row["received_at"]), "reply_subject": row["subject"] or ""}

    def explore_activity(
        self, user_id: str, tenant_id: str | None = None, *,
        view: str = "sent", from_date: str = "", to_date: str = "",
        account_id: int = 0, campaign_id: int = 0, email: str = "",
        limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        """Paged, owner-scoped history with totals for every matching filter.

        The four views are the SQLite store's four views. The only translation
        is the date arithmetic: SQLite slices ISO text with ``substr(x, 1, 10)``,
        so PostgreSQL formats the timestamp with ``to_char(... 'YYYY-MM-DD')``
        instead. Both compare against the same ``YYYY-MM-DD`` filter strings, so
        the from/to boundaries mean the same UTC days on either engine.
        """
        if view not in ("sent", "replied", "bounced", "followup"):
            raise ValueError("unknown activity view")
        tenant_id = _required_tenant(tenant_id)
        account = ("CASE WHEN s.account_id > 0 THEN s.account_id "
                   "ELSE c.account_id END")
        day = "to_char(event_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')"
        if view == "bounced":
            source = (
                "SELECT COALESCE(s.id, 0) AS send_id, b.email, 0 AS step, "
                "b.bounced_at AS event_at, s.sent_at AS sent_at, "
                "COALESCE(s.subject, '') AS subject, "
                "CASE WHEN b.account_id > 0 THEN b.account_id "
                "     ELSE c.account_id END AS account_id, "
                "c.id AS campaign_id, c.name AS campaign_name, "
                "NULL::timestamptz AS replied_at, '' AS reply_subject, "
                "b.reason AS reason "
                "FROM lead_hunter.campaign_bounces b "
                "JOIN lead_hunter.campaigns c ON c.id = b.campaign_id "
                "LEFT JOIN lead_hunter.campaign_sends s "
                "ON s.campaign_id = b.campaign_id AND s.email = b.email "
                "AND s.step = 0 "
                "WHERE c.user_id = %s"
            )
        elif view == "replied":
            source = (
                "SELECT s.id AS send_id, s.email, s.step, r.received_at AS event_at, "
                "s.sent_at, s.subject, " + account + " AS account_id, "
                "c.id AS campaign_id, c.name AS campaign_name, "
                "r.received_at AS replied_at, r.subject AS reply_subject, "
                "'' AS reason "
                "FROM lead_hunter.campaign_replies r "
                "JOIN lead_hunter.campaigns c ON c.id = r.campaign_id "
                "JOIN lead_hunter.campaign_sends s ON s.campaign_id = c.id "
                "AND s.email = r.email AND s.step = 0 "
                "WHERE c.user_id = %s"
            )
        else:
            step_clause = "s.step > 0" if view == "followup" else "s.step = 0"
            source = (
                "SELECT s.id AS send_id, s.email, s.step, s.sent_at AS event_at, "
                "s.sent_at, s.subject, " + account + " AS account_id, "
                "c.id AS campaign_id, c.name AS campaign_name, "
                "r.received_at AS replied_at, "
                "COALESCE(r.subject, '') AS reply_subject, '' AS reason "
                "FROM lead_hunter.campaign_sends s "
                "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                "LEFT JOIN lead_hunter.campaign_replies r "
                "ON r.campaign_id = c.id AND r.email = s.email "
                "WHERE c.user_id = %s AND s.state = 'sent' AND " + step_clause
            )
        filters = ["event_at IS NOT NULL"]
        values: list[Any] = []
        if from_date:
            filters.append(f"{day} >= %s")
            values.append(from_date)
        if to_date:
            filters.append(f"{day} <= %s")
            values.append(to_date)
        if account_id:
            filters.append("account_id = %s")
            values.append(int(account_id))
        if campaign_id:
            filters.append("campaign_id = %s")
            values.append(int(campaign_id))
        if email:
            filters.append("lower(email) LIKE %s")
            values.append("%" + email.strip().lower() + "%")
        filtered = ("WITH activity AS (" + source + ") SELECT * FROM activity "
                    "WHERE " + " AND ".join(filters))
        args = (user_id, *values)

        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    filtered + " ORDER BY event_at DESC, send_id DESC "
                    "LIMIT %s OFFSET %s",
                    (*args, int(limit), int(offset)),
                )
                rows = cur.fetchall()
                cur.execute(
                    "SELECT COUNT(*) AS cnt, MIN(" + day + ") FROM (" + filtered + ") "
                    "AS counted",
                    args,
                )
                total_row = cur.fetchone()
                total, first_date = total_row["cnt"], total_row["min"]
                cur.execute(
                    "SELECT " + day + " AS d, COUNT(*) AS cnt FROM (" + filtered + ") "
                    "AS by_day GROUP BY 1 ORDER BY 1 DESC",
                    args,
                )
                by_date = cur.fetchall()
                cur.execute(
                    "SELECT account_id, COUNT(*) AS cnt FROM (" + filtered + ") "
                    "AS by_account GROUP BY account_id ORDER BY 2 DESC",
                    args,
                )
                by_account = cur.fetchall()
        finally:
            conn.close()

        out_rows: list[dict[str, Any]] = []
        for row in rows:
            record = dict(row)
            for key in ("event_at", "sent_at", "replied_at"):
                if key in record:
                    record[key] = _ts(record[key])
            out_rows.append(record)
        return {
            "rows": out_rows,
            "total": int(total or 0),
            "first_date": first_date or "",
            "by_date": [{"date": r["d"], "count": int(r["cnt"])} for r in by_date],
            "by_account": [{"account_id": int(r["account_id"]), "count": int(r["cnt"])}
                           for r in by_account],
        }

    # -- Scheduler support -------------------------------------------------

    def running_campaigns(self,
                          tenant_id: str | None = None) -> list[dict[str, Any]]:
        """Every RUNNING campaign of this company -- the scheduler's worklist."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    f"SELECT {_CAMPAIGN_COLS} FROM lead_hunter.campaigns "
                    "WHERE status = 'running' ORDER BY id ASC"
                )
                return [self._campaign(r, {}) for r in cur.fetchall()]
        finally:
            conn.close()

    def promote_scheduled(self, now_iso: str,
                          tenant_id: str | None = None) -> list[int]:
        """``start_at`` reached -> running. Returns the promoted ids (logged)."""
        tenant_id = _required_tenant(tenant_id)
        now = _at(now_iso) or datetime.now(timezone.utc)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaigns "
                    "SET status = 'running', updated_at = %s "
                    "WHERE status = 'scheduled' AND start_at <= %s RETURNING id",
                    (now, now),
                )
                return [int(r["id"]) for r in cur.fetchall()]
        finally:
            conn.close()

    def next_pending(self, campaign_id: int, now_iso: str = "",
                     tenant_id: str | None = None) -> dict[str, Any] | None:
        """The next send due: oldest pending row whose ``not_before`` has passed.

        An empty ``now_iso`` ignores ``not_before`` entirely -- the E3 store-call
        shape the tests and admin inspection use.
        """
        tenant_id = _required_tenant(tenant_id)
        where = "state = 'pending'"
        params: list[Any] = [campaign_id]
        if now_iso:
            where += " AND (not_before IS NULL OR not_before <= %s)"
            params.append(_at(now_iso))
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT id, email, step, attempts FROM lead_hunter.campaign_sends "
                    f"WHERE campaign_id = %s AND {where} ORDER BY id LIMIT 1",
                    params,
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return {"id": int(row["id"]), "email": row["email"],
                        "step": int(row["step"]),
                        "attempts": int(row["attempts"])}
        finally:
            conn.close()

    def last_sent_at(self, campaign_id: int,
                     tenant_id: str | None = None) -> str:
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT MAX(sent_at) AS last_sent "
                    "FROM lead_hunter.campaign_sends "
                    "WHERE campaign_id = %s AND state = 'sent'",
                    (campaign_id,),
                )
                row = cur.fetchone()
                return _ts(row["last_sent"]) if row else ""
        finally:
            conn.close()

    def last_sent_at_for_account(self, account_id: int,
                                 tenant_id: str | None = None) -> str:
        """Latest send BY ONE ACCOUNT (all campaigns) -- the E5 pacing input.

        Gmail's sending rhythm is per account, so the 3-7 minute gap is measured
        per account rather than per campaign.
        """
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT MAX(s.sent_at) AS last_sent "
                    "FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON s.campaign_id = c.id "
                    "WHERE s.state = 'sent' AND "
                    "(CASE WHEN s.account_id > 0 THEN s.account_id "
                    "      ELSE c.account_id END) = %s",
                    (int(account_id),),
                )
                row = cur.fetchone()
                return _ts(row["last_sent"]) if row else ""
        finally:
            conn.close()

    def sent_today_for_account(self, account_id: int, today: str,
                               tenant_id: str | None = None) -> int:
        """Sent count for the ACCOUNT (all campaigns) on one UTC date.

        The daily cap is per Gmail account, not per campaign. Pre-E5 rows carry
        no send-level account and count via the campaign's primary.
        """
        tenant_id = _required_tenant(tenant_id)
        start, end = _day_bounds(today or "")
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON s.campaign_id = c.id "
                    "WHERE s.state = 'sent' AND "
                    "(CASE WHEN s.account_id > 0 THEN s.account_id "
                    "      ELSE c.account_id END) = %s "
                    "AND s.sent_at >= %s AND s.sent_at < %s",
                    (int(account_id), start, end),
                )
                return int(cur.fetchone()["cnt"])
        finally:
            conn.close()

    def record_bounce(self, campaign_id: int, email: str, *, account_id: int = 0,
                      reason: str = "", tenant_id: str | None = None) -> None:
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "INSERT INTO lead_hunter.campaign_bounces "
                    "(campaign_id, tenant_id, email, account_id, bounced_at, reason) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (campaign_id, email) DO NOTHING",
                    (campaign_id, tenant_id, email.strip().lower(),
                     int(account_id), datetime.now(timezone.utc), reason[:300]),
                )
        finally:
            conn.close()

    def accounts_with_activity(self, tenant_id: str | None = None
                               ) -> list[tuple[int, str]]:
        """DISTINCT (account, user) that actually SENT email -- the
        reply-detection worklist (E5: keyed on the send's real account)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT DISTINCT "
                    "CASE WHEN s.account_id > 0 THEN s.account_id "
                    "     ELSE c.account_id END AS account_id, c.user_id "
                    "FROM lead_hunter.campaigns c "
                    "JOIN lead_hunter.campaign_sends s ON s.campaign_id = c.id "
                    "WHERE s.state = 'sent'"
                )
                return [(int(r["account_id"]), r["user_id"])
                        for r in cur.fetchall()]
        finally:
            conn.close()

    def unreplied_sent(self, account_id: int,
                       tenant_id: str | None = None) -> list[dict[str, Any]]:
        """Sent leads on one account that have not replied (latest send per
        campaign+lead) -- the addresses reply detection matches against."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT s.campaign_id, c.user_id, s.email, "
                    "MAX(s.sent_at) AS sent_at "
                    "FROM lead_hunter.campaign_sends s "
                    "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                    "LEFT JOIN lead_hunter.campaign_replies r "
                    "ON r.campaign_id = s.campaign_id AND r.email = s.email "
                    "WHERE (CASE WHEN s.account_id > 0 THEN s.account_id "
                    "            ELSE c.account_id END) = %s "
                    "AND s.state = 'sent' AND r.email IS NULL "
                    "GROUP BY s.campaign_id, c.user_id, s.email",
                    (int(account_id),),
                )
                return [
                    {"campaign_id": int(r["campaign_id"]), "user_id": r["user_id"],
                     "email": r["email"],
                     "sent_at": _ts(r["sent_at"])}
                    for r in cur.fetchall()
                ]
        finally:
            conn.close()

    def get_reply_check(self, account_id: int,
                        tenant_id: str | None = None) -> str:
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT last_check FROM lead_hunter.reply_checks "
                    "WHERE account_id = %s",
                    (int(account_id),),
                )
                row = cur.fetchone()
                return _ts(row["last_check"]) if row else ""
        finally:
            conn.close()

    def set_reply_check(self, account_id: int, now_iso: str,
                        tenant_id: str | None = None) -> None:
        tenant_id = _required_tenant(tenant_id)
        now = _at(now_iso) or datetime.now(timezone.utc)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "INSERT INTO lead_hunter.reply_checks "
                    "(tenant_id, account_id, last_check) VALUES (%s, %s, %s) "
                    "ON CONFLICT (tenant_id, account_id) DO UPDATE "
                    "SET last_check = EXCLUDED.last_check",
                    (tenant_id, int(account_id), now),
                )
        finally:
            conn.close()

    # -- Follow-up queueing + replies (Phase E4) ---------------------------

    def queue_followup(self, campaign_id: int, email: str, *, step: int,
                       not_before: str, tenant_id: str | None = None) -> bool:
        """Queue one follow-up row (pending, gated by ``not_before``).

        A no-op when the row already exists. Decisions about WHETHER to queue
        live in the scheduler -- this is persistence.
        """
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "INSERT INTO lead_hunter.campaign_sends "
                    "(campaign_id, tenant_id, email, step, not_before) "
                    "VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT (campaign_id, email, step) DO NOTHING",
                    (campaign_id, tenant_id, email, int(step), _at(not_before)),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def is_replied(self, campaign_id: int, email: str,
                   tenant_id: str | None = None) -> bool:
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.campaign_replies "
                    "WHERE campaign_id = %s AND email = %s",
                    (campaign_id, email),
                )
                return cur.fetchone() is not None
        finally:
            conn.close()

    def mark_replied(self, campaign_id: int, email: str, *, received_at: str,
                     subject: str = "", tenant_id: str | None = None) -> bool:
        """Record a reply and CANCEL every pending follow-up for that lead.

        The ladder stops the moment they answer; the cancelled rows become
        'skipped', which is the system working as designed and never an error.
        """
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "INSERT INTO lead_hunter.campaign_replies "
                    "(campaign_id, tenant_id, email, received_at, subject) "
                    "VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT (campaign_id, email) DO NOTHING",
                    (campaign_id, tenant_id, email,
                     _at(received_at) or datetime.now(timezone.utc), subject),
                )
                cur.execute(
                    "UPDATE lead_hunter.campaign_sends "
                    "SET state = 'skipped', error = 'lead replied' "
                    "WHERE campaign_id = %s AND email = %s AND state = 'pending'",
                    (campaign_id, email),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def mark_skipped(self, send_id: int, *, error: str,
                     tenant_id: str | None = None) -> None:
        """Drop one pending send without sending (e.g. a follow-up whose lead
        replied between queueing and send time)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaign_sends "
                    "SET state = 'skipped', error = %s WHERE id = %s",
                    (error, send_id),
                )
        finally:
            conn.close()

    # -- Send outcomes -----------------------------------------------------

    def mark_sent(self, send_id: int, *, subject: str, sent_at: str,
                  account_id: int = 0, tenant_id: str | None = None) -> None:
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaign_sends "
                    "SET state = 'sent', subject = %s, sent_at = %s, "
                    "account_id = %s, error = '' WHERE id = %s",
                    (subject, _at(sent_at), int(account_id), send_id),
                )
        finally:
            conn.close()

    def mark_failed(self, send_id: int, *, error: str,
                    tenant_id: str | None = None) -> None:
        """``attempts++`` and state=failed -- a send that exhausted its retries.
        Pending sends left alone are simply retried on the next pass."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaign_sends "
                    "SET state = 'failed', error = %s, attempts = attempts + 1 "
                    "WHERE id = %s",
                    (error, send_id),
                )
        finally:
            conn.close()

    def bump_attempts(self, send_id: int, tenant_id: str | None = None) -> None:
        """Count one failed try but stay 'pending' -- the scheduler's retry path
        (the attempts cap is enforced by the scheduler, not here)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaign_sends "
                    "SET attempts = attempts + 1 WHERE id = %s",
                    (send_id,),
                )
        finally:
            conn.close()

    def mark_completed_if_drained(self, campaign_id: int,
                                  tenant_id: str | None = None) -> bool:
        """No pending sends left -> completed (failed/skipped do not block it)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM lead_hunter.campaign_sends "
                    "WHERE campaign_id = %s AND state = 'pending'",
                    (campaign_id,),
                )
                if int(cur.fetchone()["cnt"]) != 0:
                    return False
                cur.execute(
                    "UPDATE lead_hunter.campaigns "
                    "SET status = 'completed', updated_at = %s "
                    "WHERE id = %s AND status = 'running'",
                    (datetime.now(timezone.utc), campaign_id),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def retry_failed(self, campaign_id: int, user_id: str, *, send_id: int | None = None,
                     tenant_id: str | None = None) -> int:
        """Reset failed sends back to 'pending' with attempts=0 so the scheduler tries them again.
        If the campaign was 'completed', restore it to 'running'."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT status FROM lead_hunter.campaigns WHERE id = %s AND user_id = %s",
                    (campaign_id, user_id),
                )
                row = cur.fetchone()
                if row is None:
                    return 0
                status = row["status"]
                if send_id is not None:
                    cur.execute(
                        "UPDATE lead_hunter.campaign_sends "
                        "SET state = 'pending', attempts = 0, error = '' "
                        "WHERE campaign_id = %s AND id = %s AND state = 'failed'",
                        (campaign_id, send_id),
                    )
                else:
                    cur.execute(
                        "UPDATE lead_hunter.campaign_sends "
                        "SET state = 'pending', attempts = 0, error = '' "
                        "WHERE campaign_id = %s AND state = 'failed'",
                        (campaign_id,),
                    )
                count = cur.rowcount
                if count > 0 and status == "completed":
                    cur.execute(
                        "UPDATE lead_hunter.campaigns "
                        "SET status = 'running', paused_reason = '', updated_at = %s "
                        "WHERE id = %s",
                        (datetime.now(timezone.utc), campaign_id),
                    )
                return count
        finally:
            conn.close()

    def retry_all_failed(self, user_id: str, tenant_id: str | None = None) -> int:
        """Reset all failed sends across all user campaigns back to 'pending',
        and reactivate any completed campaigns that now have pending sends."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaign_sends "
                    "SET state = 'pending', attempts = 0, error = '' "
                    "WHERE state = 'failed' AND campaign_id IN "
                    "(SELECT id FROM lead_hunter.campaigns WHERE user_id = %s)",
                    (user_id,),
                )
                count = cur.rowcount
                if count > 0:
                    cur.execute(
                        "UPDATE lead_hunter.campaigns "
                        "SET status = 'running', paused_reason = '', updated_at = %s "
                        "WHERE user_id = %s AND status = 'completed' AND EXISTS "
                        "(SELECT 1 FROM lead_hunter.campaign_sends "
                        "WHERE campaign_id = lead_hunter.campaigns.id AND state = 'pending')",
                        (datetime.now(timezone.utc), user_id),
                    )
                return count
        finally:
            conn.close()

    # -- Status transitions ------------------------------------------------

    def mark_opened(self, send_id: int, *, opened_at: str,
                    tenant_id: str | None = None) -> bool:
        """The tracking pixel fired -- count it, unless it isn't a real NEW open.

        Only a SENT row can open, and a fire that is (a) within the post-send
        grace (the sender viewing their own Sent copy) or (b) within the dedupe
        window of the last counted open (the mail client's image proxy
        re-fetching the pixel for the SAME view) is skipped. The first counted
        open time is kept forever. A forged token naming a pending or failed row
        marks nothing.
        """
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT sent_at, last_open_at FROM lead_hunter.campaign_sends "
                    "WHERE id = %s AND state = 'sent'",
                    (send_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return False
                if is_sender_selfcheck(_ts(row["sent_at"]), opened_at) \
                        or is_repeat_view(_ts(row["last_open_at"]), opened_at):
                    return False
                cur.execute(
                    "UPDATE lead_hunter.campaign_sends SET "
                    "opened_count = opened_count + 1, "
                    "opened_at = CASE WHEN opened_at IS NULL THEN %s "
                    "                ELSE opened_at END, "
                    "last_open_at = %s "
                    "WHERE id = %s AND state = 'sent'",
                    (_at(opened_at), _at(opened_at), send_id),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def set_status(self, campaign_id: int, *, status: str,
                   paused_reason: str = "", resume_at: str = "",
                   tenant_id: str | None = None) -> bool:
        if status not in CAMPAIGN_STATUSES:
            raise ValueError(f"invalid campaign status: {status}")
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaigns "
                    "SET status = %s, paused_reason = %s, resume_at = %s, "
                    "updated_at = %s WHERE id = %s",
                    (status, paused_reason, _at(resume_at),
                     datetime.now(timezone.utc), campaign_id),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def resume_rate_limited(self, now_iso: str,
                            tenant_id: str | None = None) -> list[int]:
        """429 cooldown over -> back to running (the user's pause/resume design:
        rate-limit pauses are temporary, self-healing)."""
        tenant_id = _required_tenant(tenant_id)
        now = _at(now_iso) or datetime.now(timezone.utc)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaigns "
                    "SET status = 'running', paused_reason = '', resume_at = NULL, "
                    "updated_at = %s WHERE status = 'paused' "
                    "AND paused_reason = 'rate_limited' AND resume_at IS NOT NULL "
                    "AND resume_at <= %s RETURNING id",
                    (now, now),
                )
                return [int(r["id"]) for r in cur.fetchall()]
        finally:
            conn.close()

    def resume_for_accounts(self, account_ids: list[int],
                            tenant_id: str | None = None) -> int:
        """Account healthy again -> its account-paused campaigns resume
        (disconnect -> paused -> reconnect -> resume)."""
        tenant_id = _required_tenant(tenant_id)
        if not account_ids:
            return 0
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "UPDATE lead_hunter.campaigns "
                    "SET status = 'running', paused_reason = '', resume_at = NULL, "
                    "updated_at = %s WHERE status = 'paused' "
                    "AND paused_reason = 'account' AND id IN "
                    "(SELECT campaign_id FROM lead_hunter.campaign_accounts "
                    " WHERE account_id = ANY(%s))",
                    (datetime.now(timezone.utc), [int(a) for a in account_ids]),
                )
                return cur.rowcount
        finally:
            conn.close()

    def account_paused_accounts(self, tenant_id: str | None = None
                                ) -> list[tuple[int, str]]:
        """DISTINCT (account, user) of every account on an account-paused
        campaign -- the scheduler health-checks these to auto-resume."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT DISTINCT ca.account_id, c.user_id "
                    "FROM lead_hunter.campaigns c "
                    "JOIN lead_hunter.campaign_accounts ca "
                    "ON ca.campaign_id = c.id "
                    "WHERE c.status = 'paused' AND c.paused_reason = 'account'"
                )
                return [(int(r["account_id"]), r["user_id"])
                        for r in cur.fetchall()]
        finally:
            conn.close()

    def delete(self, campaign_id: int, user_id: str,
               tenant_id: str | None = None) -> bool:
        """Delete one of the caller's campaigns and everything hanging off it.

        The child rows go through the composite foreign keys' ``ON DELETE
        CASCADE`` rather than six explicit deletes -- the database already knows
        every table that points at a campaign, and a table added later cannot be
        forgotten here.
        """
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.campaigns "
                    "WHERE id = %s AND user_id = %s",
                    (campaign_id, user_id),
                )
                if cur.fetchone() is None:
                    return False
                cur.execute(
                    "DELETE FROM lead_hunter.campaigns WHERE id = %s",
                    (campaign_id,),
                )
                return True
        finally:
            conn.close()

    # -- AI opening lines (Phase E5) ---------------------------------------

    def get_hook(self, campaign_id: int, email: str,
                 tenant_id: str | None = None) -> str | None:
        """The cached AI opening line for one lead. ``None`` = never generated
        (generate it); ``''`` = generated and honestly empty (don't re-ask)."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT hook FROM lead_hunter.campaign_hooks "
                    "WHERE campaign_id = %s AND email = %s",
                    (campaign_id, email),
                )
                row = cur.fetchone()
                return None if row is None else (row["hook"] or "")
        finally:
            conn.close()

    def set_hook(self, campaign_id: int, email: str, hook: str,
                 tenant_id: str | None = None) -> None:
        """Cache the generated opening line -- first generation wins, so a retry
        never re-calls the AI."""
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "INSERT INTO lead_hunter.campaign_hooks "
                    "(campaign_id, tenant_id, email, hook) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (campaign_id, email) DO NOTHING",
                    (campaign_id, tenant_id, email, hook or ""),
                )
        finally:
            conn.close()

    # -- Edit (Phase E3 polish) --------------------------------------------

    def update_campaign(self, campaign_id: int, user_id: str, *,
                        name: str, subject: str, body: str,
                        account_id: int | None = None,
                        account_ids: list[int] | None = None,
                        emails: list[str] | None = None,
                        start_at: str | None = None,
                        daily_limit: int | None = None,
                        delay_min_s: int | None = None,
                        delay_max_s: int | None = None,
                        followups: list[dict[str, Any]] | None = None,
                        ai_personalize: bool | None = None,
                        tenant_id: str | None = None) -> bool:
        """Edit future sends atomically; preserve sent rows and their history.

        The three rules the SQLite store enforces are enforced here unchanged:
        a completed campaign is not editable; moving ``start_at`` into the future
        puts a running campaign back to ``scheduled``; and an audience edit can
        never turn an already-sent or terminally-failed first email back into a
        pending send.
        """
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT status, account_id, start_at, daily_limit, delay_min_s, "
                    "delay_max_s, ai_personalize FROM lead_hunter.campaigns "
                    "WHERE id = %s AND user_id = %s FOR UPDATE",
                    (campaign_id, user_id),
                )
                row = cur.fetchone()
                if row is None or row["status"] == "completed":
                    return False
                primary = int(account_id if account_id is not None
                              else row["account_id"])
                new_start = (_at(start_at) if start_at is not None
                             else row["start_at"])
                new_status = row["status"]
                if start_at is not None and row["status"] == "running":
                    parsed = _at(start_at)
                    if parsed is not None and parsed.astimezone(
                            timezone.utc) > datetime.now(timezone.utc):
                        new_status = "scheduled"
                cur.execute(
                    "UPDATE lead_hunter.campaigns SET "
                    "name = %s, subject = %s, body = %s, account_id = %s, "
                    "start_at = %s, status = %s, daily_limit = %s, "
                    "delay_min_s = %s, delay_max_s = %s, ai_personalize = %s, "
                    "updated_at = %s WHERE id = %s AND user_id = %s",
                    (name, subject, body, primary, new_start, new_status,
                     int(daily_limit if daily_limit is not None
                         else row["daily_limit"]),
                     int(delay_min_s if delay_min_s is not None
                         else row["delay_min_s"]),
                     int(delay_max_s if delay_max_s is not None
                         else row["delay_max_s"]),
                     bool(ai_personalize if ai_personalize is not None
                          else row["ai_personalize"]),
                     datetime.now(timezone.utc), campaign_id, user_id),
                )

                if account_id is not None or account_ids is not None:
                    cur.execute(
                        "SELECT account_id FROM lead_hunter.campaign_accounts "
                        "WHERE campaign_id = %s",
                        (campaign_id,),
                    )
                    existing = [int(r["account_id"]) for r in cur.fetchall()]
                    extras = (account_ids if account_ids is not None
                              else existing)
                    wanted = list(dict.fromkeys(
                        [primary, *(int(a) for a in extras if int(a) != primary)]
                    ))
                    cur.execute(
                        "DELETE FROM lead_hunter.campaign_accounts "
                        "WHERE campaign_id = %s",
                        (campaign_id,),
                    )
                    cur.executemany(
                        "INSERT INTO lead_hunter.campaign_accounts "
                        "(campaign_id, tenant_id, account_id) "
                        "VALUES (%s, %s, %s) "
                        "ON CONFLICT (campaign_id, account_id) DO NOTHING",
                        [(campaign_id, tenant_id, aid) for aid in wanted],
                    )

                if emails is not None:
                    wanted_emails = list(dict.fromkeys(
                        e.strip().lower() for e in emails if e.strip()))
                    cur.execute(
                        "SELECT DISTINCT s.email FROM lead_hunter.campaign_sends s "
                        "JOIN lead_hunter.campaigns c ON c.id = s.campaign_id "
                        "WHERE c.user_id = %s AND s.state = 'sent'",
                        (user_id,),
                    )
                    sent_elsewhere = {r["email"] for r in cur.fetchall()}
                    cur.execute(
                        "SELECT email FROM lead_hunter.campaign_sends "
                        "WHERE campaign_id = %s AND step = 0 "
                        "AND state IN ('failed', 'skipped')",
                        (campaign_id,),
                    )
                    terminal_here = {r["email"] for r in cur.fetchall()}
                    desired = [e for e in wanted_emails
                               if e not in sent_elsewhere and e not in terminal_here]
                    keep = set(desired)
                    cur.execute(
                        "SELECT id, email FROM lead_hunter.campaign_sends "
                        "WHERE campaign_id = %s AND step = 0 AND state = 'pending'",
                        (campaign_id,),
                    )
                    for r in cur.fetchall():
                        send_id, email = r["id"], r["email"]
                        if email not in keep:
                            cur.execute(
                                "DELETE FROM lead_hunter.campaign_sends "
                                "WHERE id = %s",
                                (send_id,),
                            )
                    cur.executemany(
                        "INSERT INTO lead_hunter.campaign_sends "
                        "(campaign_id, tenant_id, email) VALUES (%s, %s, %s) "
                        "ON CONFLICT (campaign_id, email, step) DO NOTHING",
                        [(campaign_id, tenant_id, e) for e in desired],
                    )

                if followups is not None:
                    cur.execute(
                        "DELETE FROM lead_hunter.campaign_followups "
                        "WHERE campaign_id = %s",
                        (campaign_id,),
                    )
                    cur.executemany(
                        "INSERT INTO lead_hunter.campaign_followups "
                        "(campaign_id, tenant_id, step, after_days, subject, body) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        [(campaign_id, tenant_id, step, int(fu["after_days"]),
                          fu["subject"], fu["body"])
                         for step, fu in enumerate(followups, 1)],
                    )
                    # A shortened ladder drops the steps that no longer exist.
                    cur.execute(
                        "DELETE FROM lead_hunter.campaign_sends "
                        "WHERE campaign_id = %s AND state = 'pending' AND step > %s",
                        (campaign_id, len(followups)),
                    )
                    for step, fu in enumerate(followups, 1):
                        cur.execute(
                            "SELECT p.email, p.sent_at, queued.id "
                            "FROM lead_hunter.campaign_sends p "
                            "LEFT JOIN lead_hunter.campaign_sends queued "
                            "ON queued.campaign_id = p.campaign_id "
                            "AND queued.email = p.email AND queued.step = %s "
                            "WHERE p.campaign_id = %s AND p.step = %s "
                            "AND p.state = 'sent' "
                            "AND NOT EXISTS (SELECT 1 FROM "
                            "  lead_hunter.campaign_replies r "
                            "  WHERE r.campaign_id = p.campaign_id "
                            "  AND r.email = p.email)",
                            (step, campaign_id, step - 1),
                        )
                        for row in cur.fetchall():
                            # Read by name: ``open_connection`` hands out a
                            # RealDictCursor, and unpacking a mapping row
                            # directly would silently bind its *keys*
                            # ("email", "sent_at", ...) instead of its values.
                            email, sent_at, queued_id = (
                                row["email"], row["sent_at"], row["queued_id"],
                            )
                            due = _at(sent_at) + timedelta(
                                days=int(fu["after_days"]))
                            if queued_id is None:
                                cur.execute(
                                    "INSERT INTO lead_hunter.campaign_sends "
                                    "(campaign_id, tenant_id, email, step, "
                                    " not_before) VALUES (%s, %s, %s, %s, %s)",
                                    (campaign_id, tenant_id, email, step, due),
                                )
                            else:
                                cur.execute(
                                    "UPDATE lead_hunter.campaign_sends "
                                    "SET not_before = %s "
                                    "WHERE id = %s AND state = 'pending'",
                                    (due, queued_id),
                                )
                return True
        finally:
            conn.close()
