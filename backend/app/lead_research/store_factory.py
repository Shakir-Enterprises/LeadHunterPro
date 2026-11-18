"""Which lead store a *request* reads from.

The port built a PostgreSQL twin of :class:`LeadResearchStore` and proved it in
tests (§7.3–§7.8 of ``docs/architecture/port_03_leads_design.md``), but nothing
in the running application ever built one. Both stores were reachable only from
the test suite, because the API holds a single module-level
``LeadResearchStore()`` and a single ``JobManager()``.

That singleton is not merely "not wired up yet" — it is unusable under
tenancy. **A module-level store cannot carry a tenant**, and a tenant has to be
bound per request: it comes from the authenticated user, and two companies are
served by the same process at the same time. Re-binding one shared store per
request would be worse than not porting at all, because the store another
request is holding would change underneath it.

So the store is built per request, and this module is the one place that decides
which store that is:

* **PostgreSQL selected** — a :class:`PostgresLeadResearchStore` bound to *this
  request's* tenant. A request with no tenant is refused rather than served from
  the shared store: RLS would answer an unbound connection with "nothing", so
  the alternative to raising is a silently empty page, and a silent empty page
  is indistinguishable from "this company holds no leads".
* **Anything else** — the shared SQLite store, unchanged. This is the shipping
  product, and the seam must not alter it in any way.

The shared store is passed *in* rather than created here on purpose: the API
module owns it, tests replace it with a tmp-database instance
(``monkeypatch.setattr(leads_module, "_store", store)``), and a factory holding
its own copy would quietly stop honouring those replacements. The caller reads
its module attribute at request time and hands it over.
"""

from __future__ import annotations

from app.core.store_backend import BACKEND_POSTGRES, store_backend
from app.lead_research.service import LeadResearchStore, PendingLeadsStore


class NoTenantContext(RuntimeError):
    """Raised when PostgreSQL is selected and the request carries no tenant.

    A distinct type rather than a bare ``RuntimeError`` so a caller can turn it
    into an honest HTTP response instead of a 500, and so a test can assert the
    refusal without matching on a message.
    """


def request_lead_store(
    shared: LeadResearchStore,
    *,
    tenant_id: str | None,
    user_id: str = "",
    is_admin: bool = False,
) -> LeadResearchStore:
    """The lead store for one request.

    ``shared`` is the process-wide SQLite store the caller already holds. It is
    returned untouched unless PostgreSQL is selected for ``lead_research``,
    which keeps the single-tenant path byte-identical to what it was before this
    seam existed.
    """
    if store_backend("lead_research") != BACKEND_POSTGRES:
        return shared

    if not tenant_id:
        raise NoTenantContext(
            "lead_research runs on PostgreSQL but this request has no tenant; "
            "refusing to fall back to the shared store"
        )

    # Imported here, not at module scope: psycopg2 is only needed by the
    # PostgreSQL path, and the auth/store layers are imported by scripts and by
    # alembic's env, which must not depend on a database driver being present.
    from app.lead_research.postgres_store import PostgresLeadResearchStore

    return PostgresLeadResearchStore(
        tenant_id, user_id=user_id, is_admin=is_admin
    )


def request_pending_store(
    shared: PendingLeadsStore,
    *,
    tenant_id: str | None,
) -> PendingLeadsStore:
    """The discovery queue for one request — the pending half of the same seam.

    ``shared`` is the process-wide SQLite queue the caller already holds
    (``PendingLeadsStore(db_path=<the lead store's file>)`` — a queue has no
    life of its own; it lives beside the lead store it caches for). It is
    returned untouched unless PostgreSQL is selected for ``lead_research``,
    which keeps the single-tenant path byte-identical to what it was before
    this seam existed.

    PostgreSQL hands back :class:`PostgresPendingLeadsStore` bound to this
    request's tenant — the same refusal as :func:`request_lead_store` when the
    request has none: an unbound connection reads only the public pool, which
    for a tenant's own request would be "the cache is empty", a 200 that hides
    the failure the shared store hides.

    The mixed queue's public rows belong to the platform, not to a tenant, so
    a tenant's request sees exactly "public pool plus this tenant's rows" —
    the row-level-security policy that shape, and no statement in the ported
    store repeats a tenant predicate.
    """
    if store_backend("lead_research") != BACKEND_POSTGRES:
        return shared

    if not tenant_id:
        raise NoTenantContext(
            "lead_research runs on PostgreSQL but this request has no tenant; "
            "refusing to fall back to the shared discovery queue"
        )

    # Imported here, not at module scope: the same reason as
    # :func:`request_lead_store`.
    from app.lead_research.postgres_store import PostgresPendingLeadsStore

    return PostgresPendingLeadsStore(tenant_id)
