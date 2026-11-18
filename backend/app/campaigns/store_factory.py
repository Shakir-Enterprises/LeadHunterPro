"""Which campaign store a *request* reads from.

The port built a PostgreSQL twin of :class:`CampaignStore`
(``app/campaigns/postgres_campaigns.py``), but nothing in the running
application builds one. The API holds a single module-level
``get_campaign_store()`` singleton.

That singleton is not merely "not wired up yet" — it is unusable under tenancy.
**A module-level store cannot carry a tenant**, and under row level security a
connection with no tenant set reads *nothing*: the campaign list would come back
empty, the detail page would 404, and the operator would be told their own
campaigns do not exist. Re-binding one shared store per request would be worse
still, because the store another request is holding would change underneath it.

So the store is built per request, and this module is the one place that decides
which store that is:

* **PostgreSQL selected** — a :class:`PostgresCampaignStore` bound to *this
  request's* tenant. A request with no tenant is refused rather than served from
  the shared store.
* **Anything else** — the shared SQLite store, unchanged. This is the shipping
  product, and the seam must not alter it in any way.

Unlike the lead and phone seams this one has no per-user binding to carry: a
campaign belongs to whoever created it, and ``user_id`` is an argument to every
call rather than a property of the store, so the tenant is the whole context.

The shared store is passed *in* rather than created here on purpose: the API
module owns it, tests replace it with a tmp-database instance
(``monkeypatch.setattr(campaigns_module, "_store", store)``), and a factory
holding its own copy would quietly stop honouring those replacements.
"""

from __future__ import annotations

from app.campaigns.store import CampaignStore
from app.core.store_backend import BACKEND_POSTGRES, store_backend
from app.lead_research.store_factory import NoTenantContext

__all__ = ["NoTenantContext", "request_campaign_store"]


def request_campaign_store(
    shared: CampaignStore,
    *,
    tenant_id: str | None,
) -> CampaignStore:
    """The campaign store for one request.

    ``shared`` is the process-wide SQLite store the caller already holds. It is
    returned untouched unless PostgreSQL is selected for ``campaigns``, which
    keeps the single-tenant path byte-identical to what it was before this seam
    existed.
    """
    if store_backend("campaigns") != BACKEND_POSTGRES:
        return shared

    if not tenant_id:
        raise NoTenantContext(
            "campaigns runs on PostgreSQL but this request has no tenant; "
            "refusing to fall back to the shared store"
        )

    # Imported here, not at module scope: psycopg2 is only needed by the
    # PostgreSQL path, and the auth/store layers are imported by scripts and by
    # alembic's env, which must not depend on a database driver being present.
    from app.campaigns.postgres_campaigns import PostgresCampaignStore

    return PostgresCampaignStore()
