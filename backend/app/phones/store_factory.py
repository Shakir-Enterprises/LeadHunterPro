"""Which phone store a *request* reads from.

The port built a PostgreSQL twin of :class:`PhoneLeadsStore` and proved it in
tests (tests/phones/test_pg_phone_reads.py, test_pg_phone_pool_reads.py,
test_pg_phone_semantics.py), but nothing in the running application ever built
one. Both stores were reachable only from the test suite, because the API holds
a single module-level ``PhoneLeadsStore()``.

That singleton is not merely "not wired up yet" — it is unusable under
tenancy. **A module-level store cannot carry a tenant**, and a tenant has to be
bound per request: it comes from the authenticated user, and two companies are
served by the same process at the same time. Re-binding one shared store per
request would be worse than not porting at all, because the store another
request is holding would change underneath it.

So the store is built per request, and this module is the one place that decides
which store that is:

* **PostgreSQL selected** — a :class:`PostgresPhoneClaims` bound to *this
  request's* tenant. A request with no tenant is refused rather than served from
  the shared store: RLS would answer an unbound connection with "nothing", so
  the alternative to raising is a silently empty page, and a silent empty page
  is indistinguishable from "this company holds no leads".
* **Anything else** — the shared SQLite store, unchanged. This is the shipping
  product, and the seam must not alter it in any way.

The shared store is passed *in* rather than created here on purpose: the API
module owns it, tests replace it with a tmp-database instance
(``monkeypatch.setattr(phones_module, "_store", store)``), and a factory holding
its own copy would quietly stop honouring those replacements. The caller reads
its module attribute at request time and hands it over.
"""

from __future__ import annotations

from app.core.store_backend import BACKEND_POSTGRES, store_backend
from app.phones.store import PhoneLeadsStore


class NoTenantContext(RuntimeError):
    """Raised when PostgreSQL is selected and the request carries no tenant.

    A distinct type rather than a bare ``RuntimeError`` so a caller can turn it
    into an honest HTTP response instead of a 500, and so a test can assert the
    refusal without matching on a message.
    """


def request_phone_store(
    shared: PhoneLeadsStore,
    *,
    tenant_id: str | None,
) -> PhoneLeadsStore:
    """The phone store for one request.

    ``shared`` is the process-wide SQLite store the caller already holds. It is
    returned untouched unless PostgreSQL is selected for ``phone_leads``,
    which keeps the single-tenant path byte-identical to what it was before this
    seam existed.
    """
    if store_backend("phone_leads") != BACKEND_POSTGRES:
        return shared

    if not tenant_id:
        raise NoTenantContext(
            "phone_leads runs on PostgreSQL but this request has no tenant; "
            "refusing to fall back to the shared store"
        )

    # Imported here, not at module scope: psycopg2 is only needed by the
    # PostgreSQL path, and the auth/store layers are imported by scripts and by
    # alembic's env, which must not depend on a database driver being present.
    from app.phones.postgres_claims import PostgresPhoneClaims

    return PostgresPhoneClaims()