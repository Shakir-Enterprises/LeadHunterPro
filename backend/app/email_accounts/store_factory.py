"""Which email accounts store a *request* reads from.

The port built a PostgreSQL twin of :class:`EmailAccountStore`
(``app/email_accounts/postgres_email_accounts.py``), but nothing in the running
application builds one. The API holds a single module-level
``get_email_store()`` singleton.

That singleton is not merely "not wired up yet" — it is unusable under tenancy.
**A module-level store cannot carry a tenant**, and under row level security a
connection with no tenant set reads *nothing*: the account list would come back
empty, and the operator would be told their own connected accounts do not exist.
Re-binding one shared store per request would be worse still, because the store
another request is holding would change underneath it.

So the store is built per request, and this module is the one place that decides
which store that is:

* **PostgreSQL selected** — a :class:`PostgresEmailAccountStore` bound to *this
  request's* tenant. A request with no tenant is refused rather than served from
  the shared store.
* **Anything else** — the shared SQLite store, unchanged. This is the shipping
  product, and the seam must not alter it in any way.

The shared store is passed *in* rather than created here on purpose: the API
module owns it, tests replace it with a tmp-database instance
(``monkeypatch.setattr(email_accounts_module, "_store", store)``), and a factory
holding its own copy would quietly stop honouring those replacements.
"""

from __future__ import annotations

from app.core.store_backend import BACKEND_POSTGRES, store_backend
from app.lead_research.store_factory import NoTenantContext
from app.email_accounts.store import EmailAccountStore

__all__ = ["NoTenantContext", "request_email_store"]


def request_email_store(
    shared: EmailAccountStore,
    *,
    tenant_id: str | None,
) -> EmailAccountStore:
    """The email accounts store for one request.

    ``shared`` is the process-wide SQLite store the caller already holds. It is
    returned untouched unless PostgreSQL is selected for ``email_accounts``,
    which keeps the single-tenant path byte-identical to what it was before this
    seam existed.
    """
    if store_backend("email_accounts") != BACKEND_POSTGRES:
        return shared

    if not tenant_id:
        raise NoTenantContext(
            "email_accounts runs on PostgreSQL but this request has no tenant; "
            "refusing to fall back to the shared store"
        )

    # Imported here, not at module scope: psycopg2 is only needed by the
    # PostgreSQL path, and the auth/store layers are imported by scripts and by
    # alembic's env, which must not depend on a database driver being present.
    from app.email_accounts.postgres_email_accounts import PostgresEmailAccountStore

    return PostgresEmailAccountStore()