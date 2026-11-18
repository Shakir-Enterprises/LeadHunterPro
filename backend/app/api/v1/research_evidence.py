"""Research Evidence API — platform-wide shared inventory endpoints.

Available to EVERY authenticated account: the research_evidence domain is a
SHARED platform inventory (like phone_leads) — companies and their evidence
are discoverable by all tenants. No quota, no live fetch — this is the
intelligence layer that powers signal/intent/pain/outreach.

Endpoints
---------
GET  /research/companies          list/search companies
GET  /research/companies/{id}     get company with domains
POST /research/companies          resolve or create company
POST /research/companies/{id}/domains  attach domain alias

GET  /research/evidence           list evidence (filter by company, project)
POST /research/evidence           add evidence
GET  /research/evidence/{id}      get single evidence

GET  /research/events             list events (filter by company)
POST  /research/events            add event

GET  /research/signals            list signals (filter by company)
GET  /research/signals/{id}       get signal with evidence links

GET  /research/pain               list pain hypotheses (filter by company)
GET  /research/pain/{id}          get pain hypothesis with evidence

GET  /research/outreach           list outreach triggers (filter by company)

GET  /research/runs               list research runs (filter by company)
GET  /research/runs/{id}          get run details
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import (
    get_current_user,
    get_tenant_context,
    multi_tenant_enabled,
    require_isolated_research_evidence,
)
from app.auth.models import User
from app.research.models import CanonicalEvidence
from app.research.store import ResearchEvidenceStore, CompanyIdentity, normalize_company_key
from app.research.store_factory import request_research_evidence_store
from app.research.events.models import EventRecord
from app.research.signals.models import SignalRecord
from app.research.pain.models import PainHypothesisRecord
from app.research.outreach.models import OutreachTriggerRecord
from app.research.taxonomy import ResearchState

logger = logging.getLogger(__name__)

# Shared singleton — tests override with a tmp-db instance.
_shared_store: ResearchEvidenceStore = ResearchEvidenceStore()

# Backwards-compat alias for tests that monkeypatch research_mod._store
_store = _shared_store


router = APIRouter(
    prefix="/research",
    tags=["Research Evidence"],
    dependencies=[Depends(require_isolated_research_evidence("research_evidence"))],
)

MAX_LIMIT = 1000


def _store_for(user: User, tenant_id: str | None) -> ResearchEvidenceStore:
    """Request-scoped research evidence store.

    Under single-tenant mode or when the store backend is SQLite, this returns
    the shared SQLite singleton (which tests can monkeypatch). Under multi-tenancy
    with PostgreSQL, it returns a PostgresResearchEvidenceStore bound to the
    request's tenant (or raises NoTenantContext → 503).
    """
    return request_research_evidence_store(_store, tenant_id=tenant_id)


def _tenant_id(request: Request, user: User = Depends(get_current_user)) -> str | None:
    """Recheck current membership on every tenant-mode research request."""
    if not multi_tenant_enabled():
        return None
    return get_tenant_context(request, user).tenant_id


# ============================================================================
# Company models
# ============================================================================

class CompanyIn(BaseModel):
    domain: str = Field(..., min_length=1, max_length=255)
    name: str = Field("", max_length=255)


class CompanyDomainIn(BaseModel):
    domain: str = Field(..., min_length=1, max_length=255)
    primary: bool = False


class CompanyOut(BaseModel):
    company_id: str
    company_key: str
    name: str
    domains: list[str]
    created_at: str
    updated_at: str
    pain_basis_hash: str = ""


def _company_out(identity: CompanyIdentity, created_at: str = "", updated_at: str = "", pain_basis_hash: str = "") -> CompanyOut:
    return CompanyOut(
        company_id=identity.company_id,
        company_key=identity.company_key,
        name=identity.name,
        domains=list(identity.domains),
        created_at=created_at,
        updated_at=updated_at,
        pain_basis_hash=pain_basis_hash,
    )


# ============================================================================
# Company routes
# ============================================================================

@router.get("/companies", response_model=list[CompanyOut])
def list_companies(
    q: str = Query("", max_length=255),
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> list[CompanyOut]:
    """List companies matching a query (by company_key or name)."""
    store = _store_for(user, tenant_id)
    from app.core.store_backend import BACKEND_POSTGRES, store_backend

    if store_backend("research_evidence") == BACKEND_POSTGRES:
        from app.core.store_backend import open_connection
        from app.core.tenant_transaction import tenant_transaction

        conn = open_connection("research_evidence", "")
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                # Build query
                sql = "SELECT company_id, company_key, name, created_at, updated_at, pain_basis_hash FROM lead_hunter.companies"
                params = []
                if q:
                    sql += " WHERE company_key ILIKE %s OR name ILIKE %s"
                    params.extend([f"%{q}%", f"%{q}%"])
                sql += " ORDER BY company_key LIMIT %s"
                params.append(limit)
                cur.execute(sql, params)
                rows = cur.fetchall()
                companies = []
                for row in rows:
                    # Get domains for each company
                    cur.execute(
                        "SELECT domain FROM lead_hunter.company_domains WHERE company_id = %s ORDER BY is_primary DESC, first_seen_at ASC",
                        (row["company_id"],),
                    )
                    domains = [r["domain"] for r in cur.fetchall()]
                    companies.append(CompanyOut(
                        company_id=row["company_id"],
                        company_key=row["company_key"],
                        name=row["name"] or "",
                        domains=domains,
                        created_at=row["created_at"].isoformat() if row["created_at"] else "",
                        updated_at=row["updated_at"].isoformat() if row["updated_at"] else "",
                        pain_basis_hash=row["pain_basis_hash"] or "",
                    ))
                return companies
        finally:
            conn.close()
    else:
        # SQLite path - use the store
        # Note: This is a simple implementation. A full implementation would
        # add proper search with pagination.
        # For now, we return empty list - the main use case is resolve_company
        return []


@router.post("/companies", response_model=CompanyOut)
def resolve_or_create_company(
    body: CompanyIn,
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> CompanyOut:
    """Resolve or create a company by domain."""
    store = _store_for(user, tenant_id)
    identity = store.resolve_company(body.domain, name=body.name)
    return _company_out(identity)


@router.get("/companies/{company_id}", response_model=CompanyOut)
def get_company(
    company_id: str,
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> CompanyOut:
    """Get a company by ID with its domains."""
    store = _store_for(user, tenant_id)
    identity = store.get_company(company_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Company not found")
    # Also fetch timestamps and pain_basis_hash
    from app.core.store_backend import BACKEND_POSTGRES, store_backend

    if store_backend("research_evidence") == BACKEND_POSTGRES:
        from app.core.store_backend import open_connection
        from app.core.tenant_transaction import tenant_transaction

        conn = open_connection("research_evidence", "")
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    "SELECT created_at, updated_at, pain_basis_hash FROM lead_hunter.companies WHERE company_id = %s",
                    (company_id,),
                )
                row = cur.fetchone()
                created_at = row["created_at"].isoformat() if row and row["created_at"] else ""
                updated_at = row["updated_at"].isoformat() if row and row["updated_at"] else ""
                pain_basis_hash = row["pain_basis_hash"] if row else ""
        finally:
            conn.close()
    else:
        # SQLite path - get from store's db
        conn = store._conn()
        try:
            row = conn.execute(
                "SELECT created_at, updated_at, pain_basis_hash FROM companies WHERE company_id = ?",
                (company_id,),
            ).fetchone()
            created_at = row["created_at"] if row and row["created_at"] else ""
            updated_at = row["updated_at"] if row and row["updated_at"] else ""
            pain_basis_hash = row["pain_basis_hash"] if row else ""
        finally:
            conn.close()

    return _company_out(identity, created_at, updated_at, pain_basis_hash)


@router.post("/companies/{company_id}/domains", response_model=dict)
def attach_domain(
    company_id: str,
    body: CompanyDomainIn,
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> dict:
    """Attach another domain to an existing company."""
    store = _store_for(user, tenant_id)
    ok = store.link_domain(company_id, body.domain, primary=body.primary)
    if not ok:
        raise HTTPException(status_code=409, detail="Domain already attached")
    return {"ok": True}


@router.post("/companies/{company_id}/name", response_model=dict)
def set_company_name(
    company_id: str,
    name: str = Query(..., max_length=255),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> dict:
    """Set a company's display name (only if blank)."""
    store = _store_for(user, tenant_id)
    ok = store.set_name(company_id, name)
    if not ok:
        raise HTTPException(status_code=409, detail="Name already set or blank")
    return {"ok": True}


# ============================================================================
# Evidence models
# ============================================================================

class EvidenceIn(BaseModel):
    evidence_id: str
    company_id: str
    source_url: str
    source_type: str = ""
    publisher: str = ""
    title: str = ""
    excerpt: str = ""
    published_at: str = ""
    retrieved_at: str = ""
    company_match: str = "unknown"
    evidence_type: str = ""
    project_key: str = ""
    event_candidate: str = ""
    confidence: float = 0.0
    legacy_type: str = ""
    verification: str = ""
    content_hash: str = ""


class EvidenceOut(BaseModel):
    evidence_id: str
    company_id: str
    source_url: str
    source_type: str
    publisher: str
    title: str
    excerpt: str
    published_at: str | None = None
    retrieved_at: str | None = None
    company_match: str
    evidence_type: str
    project_key: str
    event_candidate: str
    confidence: float
    legacy_type: str
    verification: str
    content_hash: str


def _evidence_out(ev: CanonicalEvidence) -> EvidenceOut:
    row = ev.to_row()
    # Handle empty strings -> None for optional datetime fields
    for key in ("published_at", "retrieved_at"):
        if row.get(key) == "":
            row[key] = None
    return EvidenceOut(**row)


# ============================================================================
# Evidence routes
# ============================================================================

@router.get("/evidence", response_model=list[EvidenceOut])
def list_evidence(
    company_id: str = Query(..., max_length=64),
    project_key: str = Query("", max_length=128),
    limit: int = Query(200, ge=1, le=MAX_LIMIT),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> list[EvidenceOut]:
    """List evidence for a company, newest-published first."""
    store = _store_for(user, tenant_id)
    evidence = store.evidence_for_company(company_id, project_key=project_key or None)
    return [_evidence_out(e) for e in evidence[:limit]]


@router.post("/evidence", response_model=dict)
def add_evidence(
    body: EvidenceIn,
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> dict:
    """Add a canonical evidence record."""
    store = _store_for(user, tenant_id)
    # content_hash is computed from source_url + excerpt, not passed in
    data = body.model_dump()
    data.pop("content_hash", None)
    ev = CanonicalEvidence(**data)
    ok = store.add_evidence(ev)
    return {"ok": ok, "evidence_id": body.evidence_id}


@router.post("/evidence/bulk", response_model=dict)
def add_evidence_bulk(
    items: list[EvidenceIn],
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> dict:
    """Add multiple canonical evidence records."""
    store = _store_for(user, tenant_id)
    count = store.add_many([CanonicalEvidence(**{k: v for k, v in item.model_dump().items() if k != "content_hash"}) for item in items])
    return {"inserted": count, "total": len(items)}


@router.get("/evidence/{evidence_id}", response_model=EvidenceOut)
def get_evidence(
    evidence_id: str,
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> EvidenceOut:
    """Get a single evidence record by ID."""
    # Note: would need a direct lookup method; for now use company scan
    # In practice, evidence is always queried by company
    raise HTTPException(status_code=404, detail="Use /evidence?company_id=...")


# ============================================================================
# Events models
# ============================================================================

class EventIn(BaseModel):
    event_id: str
    company_id: str
    event_type: str
    project_key: str = ""
    occurred_at: str = ""
    confidence: float = 0.0
    evidence_ids: list[str] = []


class EventOut(BaseModel):
    event_id: str
    company_id: str
    event_type: str
    project_key: str
    occurred_at: str
    confidence: float
    evidence_ids: list[str]


def _event_out(event: EventRecord) -> EventOut:
    return EventOut(
        event_id=event.event_id,
        company_id=event.company_id,
        event_type=event.event_type,
        project_key=event.project_key,
        occurred_at=event.occurred_at,
        confidence=event.confidence,
        evidence_ids=list(event.evidence_ids),
    )


# ============================================================================
# Events routes
# ============================================================================

@router.get("/events", response_model=list[EventOut])
def list_events(
    company_id: str = Query(..., max_length=64),
    limit: int = Query(200, ge=1, le=MAX_LIMIT),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> list[EventOut]:
    """List events for a company, newest first."""
    store = _store_for(user, tenant_id)
    events = store.events_for_company(company_id)
    return [_event_out(e) for e in events[:limit]]


@router.post("/events", response_model=dict)
def add_event(
    body: EventIn,
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> dict:
    """Add a validated event."""
    store = _store_for(user, tenant_id)
    event = EventRecord(**body.model_dump())
    ok = store.add_event(event)
    return {"ok": ok, "event_id": body.event_id}


# ============================================================================
# Signals routes
# ============================================================================

class SignalOut(BaseModel):
    signal_id: str
    company_id: str
    signal_type: str
    strength: str
    score: int
    computed_at: str
    contradiction: list[str]
    event_ids: list[str]
    event_count: int
    independent_source_count: int
    recency: str
    evidence_ids: list[str]


def _signal_out(signal: SignalRecord) -> SignalOut:
    return SignalOut(
        signal_id=signal.signal_id,
        company_id=signal.company_id,
        signal_type=signal.signal_type,
        strength=signal.strength,
        score=signal.score,
        computed_at=signal.computed_at,
        contradiction=list(signal.contradiction),
        event_ids=list(signal.event_ids),
        event_count=signal.event_count,
        independent_source_count=signal.independent_source_count,
        recency=signal.recency,
        evidence_ids=list(signal.evidence_ids),
    )


@router.get("/signals", response_model=list[SignalOut])
def list_signals(
    company_id: str = Query(..., max_length=64),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> list[SignalOut]:
    """List signals for a company, highest score first."""
    store = _store_for(user, tenant_id)
    signals = store.signals_for_company(company_id)
    return [_signal_out(s) for s in signals]


# ============================================================================
# Pain hypotheses routes
# ============================================================================

class PainOut(BaseModel):
    hypothesis_id: str
    company_id: str
    pain_type: str
    confidence: float
    licensed_confidence: float
    verdict: str
    blocked_by: list[str]
    computed_at: str
    reasoning: str
    evidence_ids: list[str]
    signal_ids: list[str]
    direct_evidence_ids: list[str]


def _pain_out(pain: PainHypothesisRecord) -> PainOut:
    return PainOut(
        hypothesis_id=pain.hypothesis_id,
        company_id=pain.company_id,
        pain_type=pain.pain_type,
        confidence=pain.confidence,
        licensed_confidence=pain.licensed_confidence,
        verdict=pain.verdict,
        blocked_by=list(pain.blocked_by),
        computed_at=pain.computed_at,
        reasoning=pain.reasoning,
        evidence_ids=list(pain.evidence_ids),
        signal_ids=list(pain.signal_ids),
        direct_evidence_ids=list(pain.direct_evidence_ids),
    )


@router.get("/pain", response_model=list[PainOut])
def list_pain(
    company_id: str = Query(..., max_length=64),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> list[PainOut]:
    """List pain hypotheses for a company, highest confidence first."""
    store = _store_for(user, tenant_id)
    pains = store.pain_hypotheses_for_company(company_id)
    return [_pain_out(p) for p in pains]


# ============================================================================
# Outreach triggers routes
# ============================================================================

class OutreachOut(BaseModel):
    trigger_id: str
    company_id: str
    angle: str
    basis: str
    strength: str
    wording: str
    computed_at: str
    evidence_ids: list[str]


def _outreach_out(trigger: OutreachTriggerRecord) -> OutreachOut:
    return OutreachOut(
        trigger_id=trigger.trigger_id,
        company_id=trigger.company_id,
        angle=trigger.angle,
        basis=trigger.basis,
        strength=trigger.strength,
        wording=trigger.wording,
        computed_at=trigger.computed_at,
        evidence_ids=list(trigger.evidence_ids),
    )


@router.get("/outreach", response_model=list[OutreachOut])
def list_outreach(
    company_id: str = Query("", max_length=64),
    limit: int = Query(200, ge=1, le=MAX_LIMIT),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> list[OutreachOut]:
    """List outreach triggers (optionally filtered by company)."""
    store = _store_for(user, tenant_id)
    if company_id:
        trigger = store.outreach_trigger_for_company(company_id)
        return [_outreach_out(trigger)] if trigger else []
    # Full list would require a scan; for now return empty for no filter
    return []


# ============================================================================
# Research runs routes
# ============================================================================

class RunOut(BaseModel):
    run_id: str
    company_id: str
    state: str
    started_at: str
    finished_at: str | None
    coverage_json: dict[str, Any]
    honest_reason: str


@router.get("/runs", response_model=list[RunOut])
def list_runs(
    company_id: str = Query(..., max_length=64),
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> list[RunOut]:
    """List research runs for a company."""
    # The store doesn't have a list_runs method; this would need to be added
    # For now, return empty - the main use is get_run
    return []


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(
    run_id: str,
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> RunOut:
    """Get a single research run by ID."""
    store = _store_for(user, tenant_id)
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return RunOut(
        run_id=run["run_id"],
        company_id=run["company_id"],
        state=run["state"],
        started_at=run["started_at"],
        finished_at=run.get("finished_at") or None,
        coverage_json=run.get("coverage_json", {}),
        honest_reason=run.get("honest_reason", ""),
    )


# ============================================================================
# Stats
# ============================================================================

@router.get("/stats")
def stats(
    user: User = Depends(get_current_user),
    tenant_id: str | None = Depends(_tenant_id),
) -> dict:
    """Honest platform-wide inventory stats."""
    from app.core.store_backend import open_connection, store_backend, BACKEND_POSTGRES
    from app.core.tenant_transaction import tenant_transaction

    store = _store_for(user, tenant_id)

    if store_backend("research_evidence") == BACKEND_POSTGRES:
        conn = open_connection("research_evidence", "")
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute("SELECT COUNT(*) as cnt FROM lead_hunter.companies")
                companies = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) as cnt FROM lead_hunter.evidence")
                evidence = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) as cnt FROM lead_hunter.events")
                events = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) as cnt FROM lead_hunter.signals")
                signals = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) as cnt FROM lead_hunter.pain_hypotheses")
                pain = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) as cnt FROM lead_hunter.outreach_triggers")
                outreach = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) as cnt FROM lead_hunter.research_runs")
                runs = int(cur.fetchone()["cnt"])
        finally:
            conn.close()
    else:
        # SQLite path - use the store's connection which has the correct DB path
        conn = store._conn()
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) as cnt FROM companies")
            companies = int(cur.fetchone()["cnt"])
            cur.execute("SELECT COUNT(*) as cnt FROM evidence")
            evidence = int(cur.fetchone()["cnt"])
            cur.execute("SELECT COUNT(*) as cnt FROM events")
            events = int(cur.fetchone()["cnt"])
            cur.execute("SELECT COUNT(*) as cnt FROM signals")
            signals = int(cur.fetchone()["cnt"])
            cur.execute("SELECT COUNT(*) as cnt FROM pain_hypotheses")
            pain = int(cur.fetchone()["cnt"])
            cur.execute("SELECT COUNT(*) as cnt FROM outreach_triggers")
            outreach = int(cur.fetchone()["cnt"])
            cur.execute("SELECT COUNT(*) as cnt FROM research_runs")
            runs = int(cur.fetchone()["cnt"])
        finally:
            conn.close()

    return {
        "companies": companies,
        "evidence": evidence,
        "events": events,
        "signals": signals,
        "pain_hypotheses": pain,
        "outreach_triggers": outreach,
        "research_runs": runs,
    }