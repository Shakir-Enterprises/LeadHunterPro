"""Record what a company actually did, so it can be shown and billed.

The operator's rule for this module, stated once and enforced by the tests:

> A company may be billed only for work it actually caused, and the count must
> be reconcilable against the rows that prove it.

That is why nothing here is an incremented integer on its own. Every call writes
an append-only row to ``platform.tenant_usage_events`` and rolls the total up
into ``platform.tenant_usage`` **in the same transaction**. The ledger is the
truth; the total is a cache of it that ``scripts/verify_tenant_usage.py``
re-derives from scratch and compares.

Where this is called from
-------------------------
Metering is only meaningful once the caller knows *which tenant caused the
spend*. That is not known everywhere yet - the lead domain is still scoped by
``user_id`` and has no tenant context (see ``docs/architecture/
port_03_leads_design.md``). So the call sites are added as each domain is
ported, and the vocabulary below is deliberately the same list the migration
pins in a CHECK constraint.

Calling it
----------
Always inside the transaction that does the work being billed::

    with tenant_transaction(conn, tenant_id) as cur:
        ...do the work...
        record_usage(cur, tenant_id, METRIC_AI_CALLS, job_id)

Same transaction on purpose. A crash then loses the work and the charge
together, and there is no window in which one exists without the other.

Idempotency
-----------
``unit_id`` is the identity of the work: a job id, a claim id, a research run
id. Recording the same ``(tenant, metric, unit)`` twice is a no-op, not a second
charge - which is what makes a retry, or a re-run after an expired lease, safe.
A unit id is therefore required: without one there is nothing to deduplicate on,
and every retry would bill again.
"""

from __future__ import annotations

from typing import Any

from app.core.store_backend import BACKEND_POSTGRES, connection_backend

#: The billable metrics. Mirrored by a CHECK constraint in
#: ``c4e81b2f7a93`` - the two are a contract, and
#: ``tests/core/test_tenant_usage.py`` pins that they agree, so a metric added
#: on one side and not the other fails a test instead of failing a bill.
METRIC_AI_CALLS = "ai_calls"
METRIC_RESEARCH_RUNS = "research_runs"
METRIC_SEARCH_QUERIES = "search_queries"
METRIC_LEADS_SERVED = "leads_served"
METRIC_PHONE_CLAIMS = "phone_claims"

METRICS: tuple[str, ...] = (
    METRIC_AI_CALLS,
    METRIC_RESEARCH_RUNS,
    METRIC_SEARCH_QUERIES,
    METRIC_LEADS_SERVED,
    METRIC_PHONE_CLAIMS,
)


def record_usage(
    cur: Any,
    tenant_id: str | None,
    metric: str,
    unit_id: str,
    amount: int = 1,
) -> bool:
    """Record one billable unit. Returns True only if it was newly recorded.

    ``False`` means the unit was already counted (a retry), or that there is no
    tenant to bill. The two are distinguishable by ``tenant_id``: a caller that
    passed one and got ``False`` recorded a duplicate.
    """
    if tenant_id is None:
        # Not a failure. A deployment with no tenant context has nobody to bill
        # - single-tenant mode is one implicit account and no billing - so the
        # honest answer is "nothing recorded", not an exception that would make
        # the metering call sites unimplementable in the mode the product runs
        # in today.
        return False

    _checked(tenant_id, metric, unit_id, amount)

    if connection_backend(cur.connection) != BACKEND_POSTGRES:
        # A named tenant on an engine that has no tenants is a bug in the
        # caller, not a deployment choice. Refusing keeps the two cases apart:
        # "no tenant" is fine and silent, "a tenant on SQLite" is loud.
        raise RuntimeError(
            f"usage for tenant {tenant_id!r} cannot be recorded on SQLite: "
            "platform.tenant_usage_events exists only in PostgreSQL"
        )

    _require_matching_context(cur, tenant_id)

    cur.execute(
        """
        INSERT INTO platform.tenant_usage_events (tenant_id, metric, unit_id, amount)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (tenant_id, metric, unit_id) DO NOTHING
        """,
        (tenant_id, metric, unit_id, amount),
    )
    if cur.rowcount == 0:
        return False  # already counted - this is the retry path

    # Rollup, in the same transaction as the ledger row above. `used` is a cache
    # of `sum(amount)` over the ledger; the verification script is what keeps it
    # honest, and a divergence is a defect rather than a rounding difference.
    cur.execute(
        """
        INSERT INTO platform.tenant_usage (tenant_id, metric, period_start, used)
        VALUES (%s, %s, (now() AT TIME ZONE 'UTC')::date, %s)
        ON CONFLICT (tenant_id, metric, period_start)
        DO UPDATE SET used = platform.tenant_usage.used + EXCLUDED.used,
                      updated_at = now()
        """,
        (tenant_id, metric, amount),
    )
    return True


def usage_totals(cur: Any, tenant_id: str, metric: str | None = None) -> dict[str, int]:
    """Read the rollup back. The caller's tenant context scopes it, not this."""
    if metric is None:
        cur.execute(
            "SELECT metric, sum(used) AS total FROM platform.tenant_usage "
            "WHERE tenant_id = %s GROUP BY metric",
            (tenant_id,),
        )
        return {row["metric"]: int(row["total"]) for row in cur.fetchall()}
    cur.execute(
        "SELECT coalesce(sum(used), 0) AS total FROM platform.tenant_usage "
        "WHERE tenant_id = %s AND metric = %s",
        (tenant_id, metric),
    )
    return {metric: int(cur.fetchone()["total"])}


def ledger_totals(cur: Any, tenant_id: str, metric: str | None = None) -> dict[str, int]:
    """Re-derive the same numbers from the rows that prove them.

    This is the other half of :func:`usage_totals`, and the reason the total is
    allowed to be a cache. If the two disagree, the ledger is right.
    """
    if metric is None:
        cur.execute(
            "SELECT metric, sum(amount) AS total "
            "FROM platform.tenant_usage_events "
            "WHERE tenant_id = %s GROUP BY metric",
            (tenant_id,),
        )
        return {row["metric"]: int(row["total"]) for row in cur.fetchall()}
    cur.execute(
        "SELECT coalesce(sum(amount), 0) AS total "
        "FROM platform.tenant_usage_events "
        "WHERE tenant_id = %s AND metric = %s",
        (tenant_id, metric),
    )
    return {metric: int(cur.fetchone()["total"])}


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------

def _checked(tenant_id: str, metric: str, unit_id: str, amount: int) -> None:
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id must be a non-blank string")
    if metric not in METRICS:
        # The list is short and the failure is silent otherwise: an unknown
        # metric would be stored under its own name, sum to a number nobody
        # reads, and be absent from the bill with no error anywhere.
        raise ValueError(
            f"unknown metric {metric!r}; known metrics are {', '.join(METRICS)}"
        )
    if not isinstance(unit_id, str) or not unit_id.strip():
        raise ValueError(
            "unit_id must be a non-blank string: it is the idempotency key, and "
            "without one a retry bills a second time"
        )
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ValueError(f"amount must be a positive integer, not {amount!r}")


def _require_matching_context(cur: Any, tenant_id: str) -> None:
    """Refuse to write for a tenant the transaction is not scoped to.

    Without this the write still fails - ``WITH CHECK`` on the policy refuses a
    row whose tenant is not the current one - but it fails as a bare RLS
    violation, which reads like a permissions problem rather than "this
    transaction belongs to a different company". The check is one cheap read of
    the setting the policies themselves use, and it turns a confusing error into
    an actionable one at the only place that can explain it.
    """
    cur.execute("SELECT platform.current_tenant() AS tenant")
    current = cur.fetchone()["tenant"]
    if current != tenant_id:
        raise RuntimeError(
            f"usage recorded for tenant {tenant_id!r} inside a transaction scoped "
            f"to {current!r}: open the tenant_transaction for the tenant being billed"
        )
