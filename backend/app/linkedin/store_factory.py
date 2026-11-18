"""Which LinkedIn store a *request* reads from.

The port built a PostgreSQL twin of :class:`LinkedInLeadsStore`
(``app/linkedin/postgres_linkedin.py``), but nothing in the running
application builds one. The API holds a single module-level
``get_store()`` singleton.

That singleton is not merely "not wired up yet" — it is unusable under
tenancy. **A module-level store cannot carry a tenant**, and under row
level security a connection with no tenant set reads *nothing* from the
private tables and only the public pool from the mixed table: the
exclusive-claim logic would answer "no leads available" and the operator
would be told the pool is empty. Re-binding one shared store per request
would be worse still, because the store another request is holding would
change underneath it.

So the store is built per request, and this module is the one place that
decides which store that is:

* **PostgreSQL selected** — a :class:`PostgresLinkedInStore` bound to
  *this request's* tenant. A request with no tenant is refused rather
  than served from the shared store: RLS would answer an unbound
  connection with "public pool only", so the alternative to raising is a
  silently limited page, and a silently limited page is indistinguishable
  from "this company holds no LinkedIn leads".
* **Anything else** — the shared SQLite store, unchanged. This is the
  shipping product, and the seam must not alter it in any way.

The shared store is passed *in* rather than created here on purpose: the
API module owns it, tests replace it with a tmp-database instance
(``monkeypatch.setattr(linkedin_module, "_store", store)``), and a
factory holding its own copy would quietly stop honouring those
replacements.

For background jobs (like the LinkedIn byproduct writer in
``app/lead_research/service.py``) that write to the **public platform
pool** (``tenant_id=None``), use :func:`get_linkedin_store_for_public_pool`
which returns a PostgresLinkedInStore without requiring a tenant context.
"""

from __future__ import annotations

from app.core.store_backend import BACKEND_POSTGRES, store_backend
from app.lead_research.store_factory import NoTenantContext
from app.linkedin.store import LinkedInLeadsStore

__all__ = ["NoTenantContext", "request_linkedin_store", "get_linkedin_store_for_public_pool"]


def request_linkedin_store(
    shared: LinkedInLeadsStore,
    *,
    tenant_id: str | None,
) -> LinkedInLeadsStore:
    """The LinkedIn store for one request.

    ``shared`` is the process-wide SQLite store the caller already holds. It is
    returned untouched unless PostgreSQL is selected for ``linkedin_leads``,
    which keeps the single-tenant path byte-identical to what it was before this
    seam existed.
    """
    if store_backend("linkedin_leads") != BACKEND_POSTGRES:
        return shared

    if not tenant_id:
        raise NoTenantContext(
            "linkedin_leads runs on PostgreSQL but this request has no tenant; "
            "refusing to fall back to the shared store"
        )

    # Imported here, not at module scope: psycopg2 is only needed by the
    # PostgreSQL path, and the auth/store layers are imported by scripts and by
    # alembic's env, which must not depend on a database driver being present.
    from app.linkedin.postgres_linkedin import PostgresLinkedInStore

    return PostgresLinkedInStore()


def get_linkedin_store_for_public_pool() -> LinkedInLeadsStore:
    """A LinkedIn store for background jobs that write to the public pool.

    This is used by the LinkedIn byproduct writer
    (``app/lead_research/service.py``) which runs outside a request context
    and stocks rows into the public platform pool (``tenant_id=None``).

    Under SQLite this returns the shared singleton; under PostgreSQL it returns
    a :class:`PostgresLinkedInStore` that can write to the public pool.
    """
    if store_backend("linkedin_leads") != BACKEND_POSTGRES:
        from app.linkedin.store import get_store
        return get_store()

    from app.linkedin.postgres_linkedin import PostgresLinkedInStore
    return PostgresLinkedInStore()