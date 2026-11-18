"""Which job ledger — and which lead store — a run reads and writes.

``JobManager`` was built around a single ``JobStore``, and its worker derived the
pipeline's lead store from that ledger's *path*::

    lead_store = LeadResearchStore(db_path=self._store._db_path)

Both halves of that are single-deployment assumptions, and under tenancy both
break for the reason §7.10 of ``docs/architecture/port_03_leads_design.md``
records: **a module-level store cannot carry a tenant**, and a tenant is a
per-request value while the manager is one object per process.

The manager itself has to stay one object per process. Its in-flight state
(``_workers``, ``_cancel_flags``, ``_pause_events``) and its admission slots are
facts about *this process's threads*, not about a company, so a per-request
manager could neither cancel a job another request started nor hold a budget
that means anything. The split is therefore the one §7.10 already made: the
manager keeps the process, and the *stores* are chosen per request, here.

``request_run_stores`` is the one place that decides, mirroring
``app/lead_research/store_factory.py``:

* **PostgreSQL selected** — a ``PostgresJobStore`` and a
  ``PostgresLeadResearchStore`` bound to *this request's* tenant. Without a
  tenant it refuses instead of falling back: row level security would answer an
  unbound connection with "nothing", and an empty job history is
  indistinguishable from a company that has never searched.
* **Anything else** — the two shared SQLite stores, returned unchanged. This is
  the shipping product, and the seam must not alter it in any way.

The shared stores are passed *in* rather than created here for the reason §7.10
records: the API module owns them, the whole test suite replaces them with
tmp-database instances, and a factory holding its own copy would quietly stop
honouring every one of those replacements.

The worker identity
-------------------
``jobs.locked_by`` is a lease, not a lock, so it names the *process* holding it —
that is what a person reading the row needs in order to go and look. Host and pid
is exactly that; anything finer (a thread name, a per-call uuid) would change
between a claim and its renewal, and a renewal that cannot be recognised as
renewal is a steal.
"""

from __future__ import annotations

import os
import socket

from app.core.store_backend import BACKEND_POSTGRES, store_backend
from app.lead_research.store_factory import NoTenantContext, request_lead_store
from app.lead_research.service import LeadResearchStore
from app.leads.jobs import JobStore, RunStores

#: Who holds a job's lease. See the module docstring.
WORKER_ID: str = f"{socket.gethostname()}:{os.getpid()}"


def request_job_store(
    shared: JobStore, *, tenant_id: str | None, worker: str = WORKER_ID
) -> JobStore:
    """The job ledger for one request.

    ``shared`` is the process-wide SQLite ledger the caller already holds. It
    comes back untouched unless PostgreSQL is selected for ``lead_research``,
    which keeps the single-tenant path byte-identical to what it was.
    """
    if store_backend("lead_research") != BACKEND_POSTGRES:
        return shared

    if not tenant_id:
        raise NoTenantContext(
            "the job ledger runs on PostgreSQL but this request has no tenant; "
            "refusing to fall back to the shared ledger"
        )

    # Imported here, not at module scope: psycopg2 is only needed by the
    # PostgreSQL path, and this module is imported by the API, which scripts and
    # alembic also load.
    from app.leads.postgres_jobs import PostgresJobStore

    return PostgresJobStore(tenant_id, worker=worker)


def request_run_stores(
    shared_ledger: JobStore,
    shared_leads: LeadResearchStore,
    *,
    tenant_id: str | None,
    user_id: str = "",
    is_admin: bool = False,
    worker: str = WORKER_ID,
) -> RunStores:
    """Both stores one run writes to, bound to the same request's tenant.

    They are built together and not separately because a run that wrote its
    dossiers to one company and its job row to another would be worse than a run
    that failed: the history would look right while the leads were missing.
    """
    return RunStores(
        ledger=request_job_store(shared_ledger, tenant_id=tenant_id, worker=worker),
        leads=request_lead_store(
            shared_leads, tenant_id=tenant_id, user_id=user_id, is_admin=is_admin
        ),
    )
