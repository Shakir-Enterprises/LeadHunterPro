"""PostgreSQL research evidence store — platform-wide shared inventory adapter.

This adapter mirrors :class:`app.research.store.ResearchEvidenceStore` but targets
the PostgreSQL tables created by migration ``b9c0d1e2f3a4``. The research_evidence
domain is a SHARED platform inventory (like phone_leads) — companies and their
evidence are discoverable by all tenants. Tables have WITH CHECK (true) policies.

Shape decisions mirror the SQLite store:
- companies keyed by stable company_id, company_key is normalized domain lookup
- company_domains: domain is PRIMARY KEY -> exactly one company per domain
- evidence: canonical observations, deduped by (company_id, content_hash)
- events, signals, pain_hypotheses, outreach_triggers, research_runs: all shared
- Timestamps are timestamptz; SQLite '' becomes NULL at the boundary
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import json
import uuid

import psycopg2.extras

from app.core.store_backend import BACKEND_POSTGRES, open_connection, store_backend
from app.core.tenant_transaction import tenant_transaction
from app.research.events.models import EventRecord
from app.research.models import CanonicalEvidence, CompanyIdentity
from app.research.outreach.models import OutreachTriggerRecord
from app.research.pain.models import PainHypothesisRecord, PainVerdict
from app.research.signals.models import SignalRecord
from app.research.taxonomy import ResearchState


def _now() -> str:
    """Current UTC timestamp in ISO format (PostgreSQL timestamptz compatible)."""
    return datetime.now(timezone.utc).isoformat()


def _normalize_company_key(domain: str) -> str:
    """The lookup handle for a company: its normalized registrable host.

    Reuses :func:`app.email.pattern_inference.domain_of` rather than adding
    a fourth domain parser to the repo.
    """
    from app.email.pattern_inference import domain_of

    return domain_of(domain)


def _new_company_id() -> str:
    """A fresh, stable company id — deliberately not derived from a domain."""
    return "cmp_" + uuid.uuid4().hex[:16]


def _lead_dict(description: Any, row: tuple[Any, ...] | dict[str, Any]) -> dict[str, Any]:
    """Convert a psycopg2 row to a dict with datetime -> isoformat.

    Works with both regular cursors (tuple rows) and RealDictCursor (dict rows).
    """
    if isinstance(row, dict):
        lead = dict(row)
    else:
        lead = dict(zip((col[0] for col in description), row, strict=True))
    for key, value in lead.items():
        if isinstance(value, datetime):
            lead[key] = value.isoformat()
    return lead


def _required_tenant(tenant_id: str | None) -> str | None:
    """Validate tenant_id for PostgreSQL operations.

    For research_evidence (shared inventory), tenant_id can be None —
    RLS policies WITH CHECK (true) allow all tenants to see the data.
    The tenant context is still set (as empty string) for audit trail.
    """
    if tenant_id is None:
        return None
    if not isinstance(tenant_id, str):
        raise TypeError(f"tenant_id must be a string or None, not {type(tenant_id).__name__}")
    if not tenant_id.strip():
        raise ValueError("tenant_id must not be blank; use None for no tenant context")
    return tenant_id


class PostgresResearchEvidenceStore:
    """Runtime-role access to the research_evidence domain (shared inventory)."""

    def __init__(self, tenant_id: str | None):
        """Store the tenant_id for all database operations.

        For research_evidence (shared inventory), tenant_id can be None.
        The connection will carry it as an empty string for audit trail.
        """
        self._tenant_id = _required_tenant(tenant_id)

    def _connect(self):
        """Open a connection and verify we're the runtime role."""
        if store_backend("research_evidence") != BACKEND_POSTGRES:
            raise RuntimeError("research_evidence PostgreSQL backend is not selected")
        conn = open_connection("research_evidence", "")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_user")
                role = cur.fetchone()["current_user"]
            conn.rollback()
            if role != "leadhunter_app":
                raise RuntimeError(
                    "research_evidence PostgreSQL store requires the leadhunter_app runtime role"
                )
            return conn
        except BaseException:
            conn.close()
            raise

    def _tx(self, conn):
        """Context manager for a tenant-scoped transaction."""
        return tenant_transaction(conn, self._tenant_id)

    # -- company identity --------------------------------------------------

    def resolve_company(self, domain: str, *, name: str = "") -> CompanyIdentity:
        """Find or create the company that owns *domain*.

        Resolution is by domain (the lookup handle); the returned identity
        carries the STABLE ``company_id``, so a caller that keeps only the
        id is unaffected by a later domain change.
        """
        key = _normalize_company_key(domain)
        if not key:
            raise ValueError(
                "resolve_company requires a domain — a domainless lookup "
                "would create a duplicate company per call; use "
                "create_company() for a company known only by name"
            )
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT company_id FROM lead_hunter.company_domains WHERE domain = %s",
                    (key,),
                )
                row = cur.fetchone()
                if row is not None:
                    return self._identity(cur, row["company_id"])

                company_id = _new_company_id()
                now = _now()
                cur.execute(
                    "INSERT INTO lead_hunter.companies (company_id, company_key, name, "
                    "created_at, updated_at) VALUES (%s, %s, %s, %s, %s)",
                    (company_id, key, name or "", now, now),
                )
                cur.execute(
                    "INSERT INTO lead_hunter.company_domains (domain, company_id, "
                    "is_primary, first_seen_at) VALUES (%s, %s, true, %s)",
                    (key, company_id, now),
                )
                return self._identity(cur, company_id)
        finally:
            conn.close()

    def create_company(self, name: str) -> CompanyIdentity:
        """Create a company known only by name (no domain yet)."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                company_id = _new_company_id()
                now = _now()
                cur.execute(
                    "INSERT INTO lead_hunter.companies (company_id, company_key, name, "
                    "created_at, updated_at) VALUES (%s, '', %s, %s, %s)",
                    (company_id, name or "", now, now),
                )
                return self._identity(cur, company_id)
        finally:
            conn.close()

    def link_domain(
        self, company_id: str, domain: str, *, primary: bool = False
    ) -> bool:
        """Attach another domain to an existing company."""
        key = _normalize_company_key(domain)
        if not key:
            return False
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.companies WHERE company_id = %s",
                    (company_id,),
                )
                if cur.fetchone() is None:
                    raise ValueError(f"unknown company_id {company_id!r}")

                # Check the alias BEFORE the cap
                cur.execute(
                    "SELECT company_id FROM lead_hunter.company_domains WHERE domain = %s",
                    (key,),
                )
                known = cur.fetchone()
                if known is not None:
                    if known["company_id"] == company_id and primary:
                        self._set_primary(cur, company_id, key)
                    return False

                from app.research.store import MAX_DOMAINS_PER_COMPANY

                cur.execute(
                    "SELECT COUNT(*) AS n FROM lead_hunter.company_domains WHERE company_id = %s",
                    (company_id,),
                )
                held = cur.fetchone()["n"]
                if held >= MAX_DOMAINS_PER_COMPANY:
                    raise ValueError(
                        f"company {company_id!r} already holds {held} domains "
                        f"(max {MAX_DOMAINS_PER_COMPANY}) — refusing to merge more"
                    )

                try:
                    cur.execute(
                        "INSERT INTO lead_hunter.company_domains (domain, company_id, "
                        "is_primary, first_seen_at) VALUES (%s, %s, %s, %s)",
                        (key, company_id, primary, _now()),
                    )
                except Exception:
                    conn.rollback()
                    return False

                if primary:
                    self._set_primary(cur, company_id, key)

                cur.execute(
                    "UPDATE lead_hunter.companies SET updated_at = %s WHERE company_id = %s",
                    (_now(), company_id),
                )
                return True
        finally:
            conn.close()

    @staticmethod
    def _set_primary(cur: Any, company_id: str, domain: str) -> None:
        """Flag *domain* primary and demote every other domain of the company."""
        cur.execute(
            "UPDATE lead_hunter.company_domains SET is_primary = true "
            "WHERE company_id = %s AND domain = %s",
            (company_id, domain),
        )
        cur.execute(
            "UPDATE lead_hunter.company_domains SET is_primary = false "
            "WHERE company_id = %s AND domain <> %s",
            (company_id, domain),
        )

    def get_company(self, company_id: str) -> CompanyIdentity | None:
        """The identity for *company_id*, or ``None`` when unknown."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                return self._identity(cur, company_id)
        finally:
            conn.close()

    def set_name(self, company_id: str, name: str) -> bool:
        """Fill a company's display name when it has none yet."""
        cleaned = (name or "").strip()
        if not cleaned:
            return False
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT name FROM lead_hunter.companies WHERE company_id = %s",
                    (company_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise ValueError(f"unknown company_id {company_id!r}")
                if (row["name"] or "").strip():
                    return False
                cur.execute(
                    "UPDATE lead_hunter.companies SET name = %s, updated_at = %s "
                    "WHERE company_id = %s",
                    (cleaned, _now(), company_id),
                )
                return True
        finally:
            conn.close()

    def companies_for_domain(self, domain: str) -> CompanyIdentity | None:
        """The company that owns *domain*, or ``None``."""
        key = _normalize_company_key(domain)
        if not key:
            return None
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT company_id FROM lead_hunter.company_domains WHERE domain = %s",
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return self._identity(cur, row["company_id"])
        finally:
            conn.close()

    @staticmethod
    def _identity(cur: Any, company_id: str) -> CompanyIdentity | None:
        """Build a :class:`CompanyIdentity` from the row + its domains."""
        cur.execute(
            "SELECT company_id, company_key, name FROM lead_hunter.companies "
            "WHERE company_id = %s",
            (company_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute(
            "SELECT domain FROM lead_hunter.company_domains WHERE company_id = %s "
            "ORDER BY is_primary DESC, first_seen_at ASC",
            (company_id,),
        )
        domains = tuple(r["domain"] for r in cur.fetchall())
        return CompanyIdentity(
            company_id=row["company_id"],
            company_key=row["company_key"],
            name=row["name"],
            domains=domains,
        )

    # -- evidence ----------------------------------------------------------

    def add_evidence(self, evidence: CanonicalEvidence) -> bool:
        """Store one observation, deduplicated by content.

        Idempotent by construction: the same sentence from the same page is
        one row (UNIQUE(company_id, content_hash)), so re-research refines
        rather than duplicates.
        """
        row = evidence.to_row()
        # PostgreSQL timestamptz columns don't accept empty strings — convert to None
        for key in ("published_at", "retrieved_at"):
            if row.get(key) == "":
                row[key] = None
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.companies WHERE company_id = %s",
                    (row["company_id"],),
                )
                if cur.fetchone() is None:
                    raise ValueError(
                        f"unknown company_id {row['company_id']!r} — resolve the "
                        f"company before storing evidence about it"
                    )

                cur.execute(
                    """
                    INSERT INTO lead_hunter.evidence (
                        evidence_id, company_id, source_url, source_type,
                        publisher, title, excerpt, published_at, retrieved_at,
                        company_match, evidence_type, project_key, event_candidate,
                        confidence, legacy_type, verification, content_hash
                    ) VALUES (
                        %(evidence_id)s, %(company_id)s, %(source_url)s, %(source_type)s,
                        %(publisher)s, %(title)s, %(excerpt)s, %(published_at)s, %(retrieved_at)s,
                        %(company_match)s, %(evidence_type)s, %(project_key)s,
                        %(event_candidate)s, %(confidence)s, %(legacy_type)s, %(verification)s,
                        %(content_hash)s
                    )
                    ON CONFLICT (company_id, content_hash) DO NOTHING
                    RETURNING evidence_id
                    """,
                    row,
                )
                if cur.fetchone() is not None:
                    return True

                # The insert was ignored. Confirm which case this is.
                cur.execute(
                    "SELECT company_id, content_hash FROM lead_hunter.evidence "
                    "WHERE evidence_id = %s",
                    (row["evidence_id"],),
                )
                existing = cur.fetchone()
                if existing is not None and (
                    existing["company_id"] != row["company_id"]
                    or existing["content_hash"] != row["content_hash"]
                ):
                    raise ValueError(
                        f"evidence_id {row['evidence_id']!r} is already held by a "
                        f"different observation (company "
                        f"{existing['company_id']!r}) — evidence ids are derived "
                        f"from the observation; reusing one silently drops a fact"
                    )
                return False
        finally:
            conn.close()

    def add_many(self, evidence: list[CanonicalEvidence]) -> int:
        """Store several observations; returns the count actually added."""
        return sum(1 for item in evidence if self.add_evidence(item))

    def evidence_for_company(
        self, company_id: str, *, project_key: str | None = None
    ) -> list[CanonicalEvidence]:
        """Every observation for a company, newest-published first.

        Ordering note: rows with an EMPTY ``published_at`` sort last, not
        first. Undated evidence is not "newest" — it is undated, and sorting
        it to the top would let an undated claim lead a recency-ranked view.
        """
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                sql = "SELECT * FROM lead_hunter.evidence WHERE company_id = %s"
                params: list[Any] = [company_id]
                if project_key is not None:
                    sql += " AND project_key = %s"
                    params.append(project_key)
                sql += (
                    " ORDER BY (published_at IS NULL) ASC, published_at DESC NULLS LAST, "
                    "retrieved_at DESC NULLS LAST"
                )
                cur.execute(sql, params)
                rows = cur.fetchall()
                description = cur.description
                return [
                    CanonicalEvidence.from_row(_lead_dict(description, r))
                    for r in rows
                ]
        finally:
            conn.close()

    def count_evidence(self, company_id: str) -> int:
        """How many observations are stored for a company."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM lead_hunter.evidence WHERE company_id = %s",
                    (company_id,),
                )
                row = cur.fetchone()
                return int(row["n"]) if row else 0
        finally:
            conn.close()

    def project_keys(self, company_id: str) -> list[str]:
        """Distinct non-empty project keys seen for a company."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT DISTINCT project_key FROM lead_hunter.evidence "
                    "WHERE company_id = %s AND project_key <> '' "
                    "ORDER BY project_key",
                    (company_id,),
                )
                return [r["project_key"] for r in cur.fetchall()]
        finally:
            conn.close()

    # -- events ------------------------------------------------------------

    def add_event(self, event: EventRecord) -> bool:
        """Store one validated event, refusing foreign or missing evidence."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.companies WHERE company_id = %s",
                    (event.company_id,),
                )
                if cur.fetchone() is None:
                    raise ValueError(f"unknown company_id {event.company_id!r}")

                if event.evidence_ids:
                    placeholders = ",".join(["%s"] * len(event.evidence_ids))
                    cur.execute(
                        f"SELECT evidence_id, company_id FROM lead_hunter.evidence "
                        f"WHERE evidence_id IN ({placeholders})",
                        event.evidence_ids,
                    )
                    rows = cur.fetchall()
                    found = {row["evidence_id"]: row["company_id"] for row in rows}
                    missing = [v for v in event.evidence_ids if v not in found]
                    if missing:
                        raise ValueError(f"unknown evidence_id(s): {', '.join(missing)}")
                    foreign = [v for v, owner in found.items() if owner != event.company_id]
                    if foreign:
                        raise ValueError("event evidence belongs to another company")

                row = event.to_row()
                row["evidence_ids"] = json.dumps(row["evidence_ids"])
                cur.execute(
                    "INSERT INTO lead_hunter.events (event_id, company_id, event_type, "
                    "project_key, occurred_at, confidence, evidence_ids) VALUES "
                    "(%(event_id)s, %(company_id)s, %(event_type)s, %(project_key)s, "
                    "%(occurred_at)s, %(confidence)s, %(evidence_ids)s)"
                    " ON CONFLICT (event_id) DO NOTHING",
                    row,
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def events_for_company(self, company_id: str) -> list[EventRecord]:
        """Return stored events newest first, with undated events last."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT * FROM lead_hunter.events WHERE company_id = %s "
                    "ORDER BY (occurred_at IS NULL) ASC, occurred_at DESC NULLS LAST, event_id",
                    (company_id,),
                )
                rows = cur.fetchall()
                description = cur.description
                return [
                    EventRecord(
                        event_id=row["event_id"],
                        company_id=row["company_id"],
                        event_type=row["event_type"],
                        project_key=row["project_key"],
                        occurred_at=row["occurred_at"],
                        confidence=row["confidence"],
                        evidence_ids=tuple(json.loads(row["evidence_ids"])),
                    )
                    for row in (_lead_dict(description, r) for r in rows)
                ]
        finally:
            conn.close()

    # -- signals -----------------------------------------------------------

    def replace_signals(
        self,
        company_id: str,
        signals: list[SignalRecord] | tuple[SignalRecord, ...],
    ) -> None:
        """Atomically replace one company's computed signal snapshot."""
        snapshot = tuple(signals)
        if any(item.company_id != company_id for item in snapshot):
            raise ValueError("signal belongs to another company")
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.companies WHERE company_id = %s",
                    (company_id,),
                )
                if cur.fetchone() is None:
                    raise ValueError(f"unknown company_id {company_id!r}")

                # Validate all evidence_ids belong to this company
                evidence_ids = tuple(dict.fromkeys(
                    value for signal in snapshot for value in signal.evidence_ids
                ))
                if evidence_ids:
                    placeholders = ",".join(["%s"] * len(evidence_ids))
                    cur.execute(
                        f"SELECT evidence_id, company_id FROM lead_hunter.evidence "
                        f"WHERE evidence_id IN ({placeholders})",
                        evidence_ids,
                    )
                    rows = cur.fetchall()
                    found = {row["evidence_id"]: row["company_id"] for row in rows}
                    missing = [v for v in evidence_ids if v not in found]
                    if missing:
                        raise ValueError(f"unknown evidence_id(s): {', '.join(missing)}")
                    if any(owner != company_id for owner in found.values()):
                        raise ValueError("signal evidence belongs to another company")

                # Delete old signals and their evidence links
                cur.execute(
                    "SELECT signal_id FROM lead_hunter.signals WHERE company_id = %s",
                    (company_id,),
                )
                old_ids = [row["signal_id"] for row in cur.fetchall()]
                if old_ids:
                    placeholders = ",".join(["%s"] * len(old_ids))
                    cur.execute(
                        f"DELETE FROM lead_hunter.signal_evidence WHERE signal_id IN ({placeholders})",
                        old_ids,
                    )
                cur.execute(
                    "DELETE FROM lead_hunter.signals WHERE company_id = %s",
                    (company_id,),
                )

                for signal in snapshot:
                    row = signal.to_row()
                    row["contradiction"] = json.dumps(row["contradiction"])
                    row["event_ids"] = json.dumps(row["event_ids"])
                    cur.execute(
                        "INSERT INTO lead_hunter.signals (signal_id, company_id, signal_type, "
                        "strength, score, computed_at, contradiction, event_ids, "
                        "event_count, independent_source_count, recency) VALUES "
                        "(%(signal_id)s, %(company_id)s, %(signal_type)s, %(strength)s, "
                        "%(score)s, %(computed_at)s, %(contradiction)s, %(event_ids)s, "
                        "%(event_count)s, %(independent_source_count)s, %(recency)s)",
                        row,
                    )
                    cur.executemany(
                        "INSERT INTO lead_hunter.signal_evidence "
                        "(signal_id, evidence_id, contribution) VALUES (%s, %s, 'support')",
                        [(signal.signal_id, value) for value in signal.evidence_ids],
                    )
        finally:
            conn.close()

    def signals_for_company(self, company_id: str) -> list[SignalRecord]:
        """Return the latest deterministic signal snapshot for a company."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT * FROM lead_hunter.signals WHERE company_id = %s "
                    "ORDER BY score DESC, signal_type",
                    (company_id,),
                )
                rows = cur.fetchall()
                records: list[SignalRecord] = []
                for row in rows:
                    cur.execute(
                        "SELECT evidence_id FROM lead_hunter.signal_evidence "
                        "WHERE signal_id = %s ORDER BY rowid",
                        (row["signal_id"],),
                    )
                    evidence_ids = tuple(r["evidence_id"] for r in cur.fetchall())
                    records.append(SignalRecord(
                        signal_id=row["signal_id"],
                        company_id=row["company_id"],
                        signal_type=row["signal_type"],
                        strength=row["strength"],
                        score=row["score"],
                        computed_at=row["computed_at"],
                        contradiction=tuple(json.loads(row["contradiction"])),
                        evidence_ids=evidence_ids,
                        event_ids=tuple(json.loads(row["event_ids"])),
                        event_count=row["event_count"],
                        independent_source_count=row["independent_source_count"],
                        recency=row["recency"],
                    ))
                return records
        finally:
            conn.close()

    # -- pain hypotheses ---------------------------------------------------

    def replace_pain_hypotheses(
        self,
        company_id: str,
        hypotheses: list[PainHypothesisRecord] | tuple[PainHypothesisRecord, ...],
        *,
        basis_hash: str = "",
    ) -> None:
        """Atomically replace one company's gated pain snapshot."""
        snapshot = tuple(hypotheses)
        if any(item.company_id != company_id for item in snapshot):
            raise ValueError("pain hypothesis belongs to another company")
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.companies WHERE company_id = %s",
                    (company_id,),
                )
                if cur.fetchone() is None:
                    raise ValueError(f"unknown company_id {company_id!r}")

                evidence_ids = tuple(dict.fromkeys(
                    value for item in snapshot for value in item.evidence_ids
                ))
                found: dict[str, str] = {}
                if evidence_ids:
                    placeholders = ",".join(["%s"] * len(evidence_ids))
                    cur.execute(
                        f"SELECT evidence_id, company_id FROM lead_hunter.evidence "
                        f"WHERE evidence_id IN ({placeholders})",
                        evidence_ids,
                    )
                    rows = cur.fetchall()
                    found = {row["evidence_id"]: row["company_id"] for row in rows}
                    if any(owner != company_id for owner in found.values()):
                        raise ValueError("pain evidence belongs to another company")
                    missing = [v for v in evidence_ids if v not in found]
                    unsafe_missing = [
                        v for v in missing
                        if any(
                            v in item.evidence_ids
                            and item.verdict is not PainVerdict.BLOCKED
                            for item in snapshot
                        )
                    ]
                    if unsafe_missing:
                        raise ValueError(
                            f"unknown evidence_id(s): {', '.join(unsafe_missing)}"
                        )

                old_ids = [
                    row["hypothesis_id"] for row in cur.execute(
                        "SELECT hypothesis_id FROM lead_hunter.pain_hypotheses WHERE company_id = %s",
                        (company_id,),
                    )
                ]
                if old_ids:
                    placeholders = ",".join(["%s"] * len(old_ids))
                    cur.execute(
                        f"DELETE FROM lead_hunter.pain_evidence WHERE hypothesis_id IN ({placeholders})",
                        old_ids,
                    )
                cur.execute(
                    "DELETE FROM lead_hunter.pain_hypotheses WHERE company_id = %s",
                    (company_id,),
                )
                for hypothesis in snapshot:
                    row = hypothesis.to_row()
                    for name in (
                        "blocked_by", "evidence_ids", "signal_ids", "direct_evidence_ids",
                    ):
                        row[name] = json.dumps(row[name])
                    cur.execute(
                        "INSERT INTO lead_hunter.pain_hypotheses (hypothesis_id, company_id, "
                        "pain_type, confidence, licensed_confidence, verdict, blocked_by, "
                        "computed_at, reasoning, evidence_ids, signal_ids, "
                        "direct_evidence_ids) VALUES (%(hypothesis_id)s, %(company_id)s, "
                        "%(pain_type)s, %(confidence)s, %(licensed_confidence)s, %(verdict)s, "
                        "%(blocked_by)s, %(computed_at)s, %(reasoning)s, %(evidence_ids)s, "
                        "%(signal_ids)s, %(direct_evidence_ids)s)",
                        row,
                    )
                    cur.executemany(
                        "INSERT INTO lead_hunter.pain_evidence (hypothesis_id, evidence_id, role) "
                        "VALUES (%s, %s, %s)",
                        [
                            (
                                hypothesis.hypothesis_id,
                                value,
                                "direct" if value in hypothesis.direct_evidence_ids else "support",
                            )
                            for value in hypothesis.evidence_ids if value in found
                        ],
                    )
                cur.execute(
                    "UPDATE lead_hunter.companies SET pain_basis_hash = %s, updated_at = %s "
                    "WHERE company_id = %s",
                    ((basis_hash or "").strip(), _now(), company_id),
                )
        finally:
            conn.close()

    def pain_hypotheses_for_company(
        self, company_id: str
    ) -> list[PainHypothesisRecord]:
        """Return the latest gated pain snapshot for a company."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT * FROM lead_hunter.pain_hypotheses WHERE company_id = %s "
                    "ORDER BY confidence DESC, pain_type",
                    (company_id,),
                )
                rows = cur.fetchall()
                return [
                    PainHypothesisRecord(
                        hypothesis_id=row["hypothesis_id"],
                        company_id=row["company_id"],
                        pain_type=row["pain_type"],
                        confidence=row["confidence"],
                        licensed_confidence=row["licensed_confidence"],
                        verdict=row["verdict"],
                        blocked_by=tuple(json.loads(row["blocked_by"])),
                        computed_at=row["computed_at"],
                        reasoning=row["reasoning"],
                        evidence_ids=tuple(json.loads(row["evidence_ids"])),
                        signal_ids=tuple(json.loads(row["signal_ids"])),
                        direct_evidence_ids=tuple(json.loads(row["direct_evidence_ids"])),
                    )
                    for row in rows
                ]
        finally:
            conn.close()

    def pain_basis_hash(self, company_id: str) -> str:
        """Hash of the signal snapshot last sent through AI Call #2."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT pain_basis_hash FROM lead_hunter.companies WHERE company_id = %s",
                    (company_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise ValueError(f"unknown company_id {company_id!r}")
                return row["pain_basis_hash"] or ""
        finally:
            conn.close()

    # -- outreach triggers -------------------------------------------------

    def replace_outreach_trigger(
        self, company_id: str, trigger: OutreachTriggerRecord
    ) -> None:
        """Replace one company's licensed outreach trigger atomically."""
        if trigger.company_id != company_id:
            raise ValueError("outreach trigger belongs to another company")
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT 1 FROM lead_hunter.companies WHERE company_id = %s",
                    (company_id,),
                )
                if cur.fetchone() is None:
                    raise ValueError(f"unknown company_id {company_id!r}")

                if trigger.evidence_ids:
                    placeholders = ",".join(["%s"] * len(trigger.evidence_ids))
                    cur.execute(
                        f"SELECT evidence_id, company_id FROM lead_hunter.evidence "
                        f"WHERE evidence_id IN ({placeholders})",
                        trigger.evidence_ids,
                    )
                    rows = cur.fetchall()
                    found = {row["evidence_id"]: row["company_id"] for row in rows}
                    missing = [item for item in trigger.evidence_ids if item not in found]
                    if missing:
                        raise ValueError(f"unknown evidence_id(s): {', '.join(missing)}")
                    if any(owner != company_id for owner in found.values()):
                        raise ValueError("outreach evidence belongs to another company")

                cur.execute(
                    "DELETE FROM lead_hunter.outreach_triggers WHERE company_id = %s",
                    (company_id,),
                )
                row = trigger.to_dict()
                row["evidence_ids"] = json.dumps(row["evidence_ids"])
                cur.execute(
                    "INSERT INTO lead_hunter.outreach_triggers (trigger_id, company_id, angle, basis, "
                    "strength, wording, computed_at, evidence_ids) VALUES "
                    "(%(trigger_id)s, %(company_id)s, %(angle)s, %(basis)s, "
                    "%(strength)s, %(wording)s, %(computed_at)s, %(evidence_ids)s)",
                    row,
                )
        finally:
            conn.close()

    def outreach_trigger_for_company(
        self, company_id: str
    ) -> OutreachTriggerRecord | None:
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT * FROM lead_hunter.outreach_triggers WHERE company_id = %s",
                    (company_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return OutreachTriggerRecord(
                    trigger_id=row["trigger_id"],
                    company_id=row["company_id"],
                    angle=row["angle"],
                    basis=row["basis"],
                    strength=row["strength"],
                    wording=row["wording"],
                    computed_at=row["computed_at"],
                    evidence_ids=tuple(json.loads(row["evidence_ids"])),
                )
        finally:
            conn.close()

    # -- research runs -----------------------------------------------------

    def start_run(self, company_id: str) -> str:
        """Open a research run. Returns its id."""
        run_id = "run_" + uuid.uuid4().hex[:16]
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "INSERT INTO lead_hunter.research_runs (run_id, company_id, state, "
                    "started_at) VALUES (%s, %s, 'running', %s)",
                    (run_id, company_id, _now()),
                )
                return run_id
        finally:
            conn.close()

    def finish_run(
        self,
        run_id: str,
        state: str,
        *,
        honest_reason: str = "",
        coverage: dict[str, Any] | None = None,
    ) -> None:
        """Close a run with one of the four honest states."""
        try:
            normalized = ResearchState(state).value
        except ValueError as exc:
            raise ValueError(
                f"unknown research state {state!r} — must be one of "
                f"{[s.value for s in ResearchState]}"
            ) from exc
        if normalized != ResearchState.VERIFIED.value and not honest_reason.strip():
            raise ValueError(
                f"state {normalized} requires an honest_reason — a negative "
                f"result with no reason is not diagnostic (CLAUDE.md §6)"
            )
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "UPDATE lead_hunter.research_runs SET state = %s, finished_at = %s, "
                    "coverage_json = %s, honest_reason = %s WHERE run_id = %s",
                    (
                        normalized,
                        _now(),
                        json.dumps(coverage or {}, sort_keys=True),
                        honest_reason,
                        run_id,
                    ),
                )
        finally:
            conn.close()

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """One run row as a dict, or ``None``."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT * FROM lead_hunter.research_runs WHERE run_id = %s",
                    (run_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                d = dict(row)
                for key, value in d.items():
                    if isinstance(value, datetime):
                        d[key] = value.isoformat()
                return d
        finally:
            conn.close()

    def latest_coverage_for_company(self, company_id: str) -> dict[str, Any]:
        """Decoded coverage from the company's latest completed research run."""
        conn = self._connect()
        try:
            with self._tx(conn) as cur:
                cur.execute(
                    "SELECT coverage_json FROM lead_hunter.research_runs WHERE company_id = %s "
                    "AND state != 'running' ORDER BY started_at DESC, rowid DESC LIMIT 1",
                    (company_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return {}
                value = json.loads(row["coverage_json"] or "{}")
                return value if isinstance(value, dict) else {}
        finally:
            conn.close()