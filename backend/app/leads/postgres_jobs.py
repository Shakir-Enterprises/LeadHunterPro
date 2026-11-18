"""The job ledger on PostgreSQL: one company's runs, and a real lease.

``JobStore`` in :mod:`app.leads.jobs` persists to SQLite and owns no notion of
who is running what. That is not a gap in the store; it is a gap the store
cannot close, because in SQLite the only thing that can run a job is the process
that imported the module. The comment on ``JobManager.recover_orphans`` says as
much: *a job left in-flight when a JobManager boots CANNOT belong to this
process.* One process per deployment makes that true.

Two replicas make it false, and it fails in the direction that costs money.
Replica B boots while replica A is mid-run, sweeps A's live job to ``failed``,
and A's worker keeps going -- writing results into a row the database has
already declared dead. The lead is researched, the AI is billed, and the run
reads as a failure. Neither replica did anything wrong; the store simply had no
way to ask whether anyone was actually working.

So ``jobs`` carries ``locked_by`` and ``lease_expires_at`` from revision
``a7c5e91d4b28``, and this module is what uses them.

The lease
---------
Taken in **one** statement::

    UPDATE ... SET locked_by = %(worker)s,
                   lease_expires_at = now() + %(ttl)s
    WHERE id = %(id)s
      AND state IN ('queued', 'running', 'paused')
      AND (lease_expires_at IS NULL
           OR lease_expires_at < now()
           OR locked_by = %(worker)s)

A read-then-write pair would have a window between the two statements where
both replicas see a free lease and both proceed. Here the row lock the UPDATE
takes *is* the mutual exclusion: exactly one statement can match the free-lease
branch, and the loser updates zero rows.

``locked_by = %(worker)s`` is in the same predicate because a worker renews its
own lease by re-claiming it -- including after its own lease lapsed while it
was blocked in a long AI call, which is the difference between a lease and a
lock.

Replacing ``recover_orphans``
-----------------------------
``recover_orphans`` cannot be ported as written: "in-flight at boot means dead"
is the guess this store exists to stop making. :meth:`sweep_expired` is its
honest form -- it fails a job only after the lease has actually run out, so a
job another replica is still working on is left alone, and a genuinely dead
worker's job is still recovered. The honest counts (§6) are computed the same
way: from the results that really landed.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Iterator

from app.core.rows import row_to_dict
from app.core.store_backend import BACKEND_POSTGRES, open_connection, store_backend
from app.core.tenant_transaction import tenant_transaction
from app.core.tenant_usage import METRIC_RESEARCH_RUNS, record_usage
from app.leads.jobs import _elapsed_now, _honest_counts, _now
from app.leads.models import Job, JobEvent, JobState

#: How long a claim stays valid without being renewed. Long enough to cover a
#: discovery pass plus its AI calls, short enough that a killed worker's job is
#: recoverable in a reasonable time. Passed in by the caller so the pipeline's
#: own budget, not this module, decides.
DEFAULT_LEASE_S = 900.0

_IN_FLIGHT = ("queued", "running", "paused")


class PostgresJobStore:
    """``JobStore``'s twin against ``lead_hunter.jobs``, scoped to one tenant.

    Row level security does the scoping, so ``list_all()`` with no user is that
    company's whole history rather than the deployment's — the same collapse the
    lead reads make, and the reason an admin's view needed no new argument.
    """

    def __init__(self, tenant_id: str, *, worker: str = "") -> None:
        self._tenant_id = tenant_id
        self._worker = worker

    def _connect(self):
        if store_backend("lead_research") != BACKEND_POSTGRES:
            raise RuntimeError("lead_research PostgreSQL backend is not selected")
        # Jobs live beside the dossiers they produce, so they follow the same
        # store switch rather than inventing a second one.
        return open_connection("lead_research", "")

    @contextmanager
    def _tx(self, tenant_id: str | None = None) -> Iterator[Any]:
        conn = self._connect()
        try:
            with tenant_transaction(
                conn, self._tenant_id if tenant_id is None else tenant_id
            ) as cur:
                yield cur
        finally:
            conn.close()

    # -- reads -----------------------------------------------------------

    @staticmethod
    def _row_to_job(d: dict[str, Any]) -> Job:
        """One row -> ``Job``. Shared by ``get`` and ``list_all`` so the two
        cannot disagree about which column is which."""
        return Job(
            id=d["id"],
            query=json.loads(d["query_json"]),
            state=JobState(d["state"]),
            events=[JobEvent.from_dict(e) for e in json.loads(d["events_json"])],
            results=json.loads(d["results_json"]),
            pass_log=json.loads(d["pass_log_json"]),
            error=d["error"] or "",
            created_at=_text(d["created_at"]),
            updated_at=_text(d["updated_at"]),
            elapsed_s=float(d["elapsed_s"] or 0),
            working_leads=int(d["working_leads"] or 0),
            leads_found=int(d["leads_found"] or 0),
            shortfall=int(d["shortfall"] or 0),
            shortfall_reason=d["shortfall_reason"] or "",
            user_id=d["user_id"] or "",
        )

    def get(self, job_id: str) -> Job | None:
        with self._tx() as cur:
            cur.execute(
                "SELECT * FROM lead_hunter.jobs WHERE id = %s", (job_id,)
            )
            row = cur.fetchone()
            description = cur.description if row else None
        if row is None:
            return None
        return self._row_to_job(row_to_dict(description, row))

    def list_all(self, user_id: str | None = None,
                 include_legacy: bool = False) -> list[Job]:
        """This company's jobs, newest first.

        The SQLite scoping survives intact: a named user sees their own jobs,
        an admin's own dashboard adds the pre-auth ``user_id = ''`` runs, and a
        user who names nobody inherits nothing. What changed is the outer bound
        — where SQLite had one deployment, row level security has one company,
        so "every job" now means every job of this tenant.
        """
        where, args = "true", []
        if user_id and include_legacy:
            where = "(user_id = %s OR user_id = '')"
            args.append(user_id)
        elif user_id:
            where = "user_id = %s"
            args.append(user_id)
        with self._tx() as cur:
            cur.execute(
                f"SELECT * FROM lead_hunter.jobs WHERE {where} "
                "ORDER BY created_at DESC",
                args,
            )
            rows = cur.fetchall()
            description = cur.description if rows else None
        return [self._row_to_job(row_to_dict(description, r)) for r in rows]

    # -- writes ----------------------------------------------------------

    def save(self, job: Job) -> None:
        """Persist a job, billing the run only when the row is first created.

        ``RETURNING (xmax = 0)`` is how PostgreSQL reports "this was an INSERT
        rather than an UPDATE": a freshly inserted row has no deleting
        transaction id. That is what makes the meter honest -- a job saved two
        hundred times as it progresses is one research run, and the ledger's
        ``(tenant, metric, unit)`` key would refuse the second charge anyway.
        Recording in the same transaction means a rolled-back save takes its
        charge with it.

        ``locked_by`` and ``lease_expires_at`` are deliberately absent from the
        ``DO UPDATE SET`` list: a worker saving progress must not clear the
        lease it is holding, and a sweep must not be able to leave the row
        looking unowned.
        """
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO lead_hunter.jobs "
                "(id, tenant_id, user_id, query_json, state, events_json, "
                " results_json, pass_log_json, error, created_at, updated_at, "
                " elapsed_s, working_leads, leads_found, shortfall, "
                " shortfall_reason) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                "        %s, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET "
                "  state = EXCLUDED.state, "
                "  events_json = EXCLUDED.events_json, "
                "  results_json = EXCLUDED.results_json, "
                "  pass_log_json = EXCLUDED.pass_log_json, "
                "  error = EXCLUDED.error, "
                "  updated_at = EXCLUDED.updated_at, "
                "  elapsed_s = EXCLUDED.elapsed_s, "
                "  working_leads = EXCLUDED.working_leads, "
                "  leads_found = EXCLUDED.leads_found, "
                "  shortfall = EXCLUDED.shortfall, "
                "  shortfall_reason = EXCLUDED.shortfall_reason, "
                "  user_id = EXCLUDED.user_id "
                "RETURNING (xmax = 0) AS inserted",
                (
                    job.id, self._tenant_id, job.user_id, json.dumps(job.query),
                    job.state.value,
                    json.dumps([e.to_dict() for e in job.events]),
                    json.dumps(job.results), json.dumps(job.pass_log),
                    job.error, job.created_at, job.updated_at, job.elapsed_s,
                    job.working_leads, job.leads_found, job.shortfall,
                    job.shortfall_reason,
                ),
            )
            # ``RETURNING (xmax = 0) AS inserted`` — read by that name, never by
            # position: ``open_connection`` hands out a ``RealDictCursor``.
            inserted = cur.fetchone()["inserted"]
            if inserted:
                record_usage(
                    cur, self._tenant_id, METRIC_RESEARCH_RUNS, job.id
                )

    # -- the lease -------------------------------------------------------

    def claim(self, job_id: str, *, ttl_s: float = DEFAULT_LEASE_S,
              worker: str = "") -> bool:
        """Take (or renew) the lease on one job. False means someone else has it.

        One statement, so the row lock is the mutual exclusion — see the module
        docstring. Returns True for a renewal by the same worker, which is what
        lets a long AI call outlive its own lease without the job being swept.
        """
        worker = worker or self._worker
        if not worker:
            raise ValueError("claim needs a worker identity to record")
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.jobs SET locked_by = %s, "
                "       lease_expires_at = now() + make_interval(secs => %s) "
                "WHERE id = %s "
                f"  AND state IN {_IN_FLIGHT} "
                "  AND (lease_expires_at IS NULL OR lease_expires_at < now() "
                "       OR locked_by = %s)",
                (worker, float(ttl_s), job_id, worker),
            )
            return cur.rowcount > 0

    def release(self, job_id: str, *, worker: str = "") -> None:
        """Drop a lease this worker holds. Another worker's lease is left alone.

        Not a force-unlock: releasing a lease you do not hold is precisely the
        cross-replica interference the lease was added to stop, and a no-op here
        is the correct outcome rather than a silent success.
        """
        worker = worker or self._worker
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.jobs SET locked_by = NULL, "
                "       lease_expires_at = NULL "
                "WHERE id = %s AND locked_by = %s",
                (job_id, worker),
            )

    def sweep_expired(self, *, worker: str = "", ttl_s: float = 1.0) -> int:
        """Fail the in-flight jobs whose lease has actually run out.

        The honest form of ``recover_orphans``. Where SQLite failed every
        in-flight job at boot -- right for one process, catastrophic for two --
        this fails a job only when nobody has renewed its lease, and it *claims*
        the job before touching it, so two replicas booting together cannot both
        sweep the same row.

        The short claim is the reservation, not a real lease: it makes "I am the
        one failing this job" atomic, and is released as soon as the row is
        written. A crash between the two leaves the job leased for ``ttl_s``,
        which the next sweep collects.

        Returns how many jobs were failed.
        """
        worker = worker or self._worker
        if not worker:
            raise ValueError("sweep_expired needs a worker identity")
        with self._tx() as cur:
            cur.execute(
                "SELECT id FROM lead_hunter.jobs "
                f"WHERE state IN {_IN_FLIGHT} "
                "  AND lease_expires_at IS NOT NULL "
                "  AND lease_expires_at < now() "
                "  AND (locked_by IS NULL OR locked_by <> %s) "
                "ORDER BY created_at ASC",
                (worker,),
            )
            candidates = [r["id"] for r in cur.fetchall()]

        swept = 0
        for job_id in candidates:
            if not self.claim(job_id, ttl_s=ttl_s, worker=worker):
                continue  # another replica got there first, or it was renewed
            job = self.get(job_id)
            if job is None:  # deleted between the sweep and the claim
                self.release(job_id, worker=worker)
                continue
            job.state = JobState.failed
            job.error = "lease expired with no worker renewing it; re-run to continue"
            job.leads_found, job.working_leads = _honest_counts(job)
            job.elapsed_s = _elapsed_now(job.created_at)
            job.updated_at = _now()
            self.save(job)
            self.release(job_id, worker=worker)
            swept += 1
        return swept


def _text(value: Any) -> str:
    """A timestamp as the naive ``YYYY-MM-DDTHH:MM:SS`` string SQLite stores.

    The frontend slices ``[:19]`` and ``_elapsed_now`` parses the same shape, so
    a ``datetime`` (what PostgreSQL returns) has to be rendered rather than
    passed through — a ``timestamptz`` string would carry an offset and change
    both readers' meaning.
    """
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    return str(value)
