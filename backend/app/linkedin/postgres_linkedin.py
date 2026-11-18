"""PostgreSQL twin of :class:`LinkedInLeadsStore` (app/linkedin/store.py).

This adapter implements the same surface methods the SQLite store exposes:
``add`` (byproduct stocking), ``serve`` (exclusive claim at serve),
``unclaimed_count``, ``list_owned``, and ``pool_stats``. The schema is:

* ``linkedin_leads`` — the **shared pool** (nullable ``tenant_id``; ``NULL``
  = platform pool, value = tenant's private intake). Row-level security
  uses the ``mixed_visibility`` OR policy so a tenant-scoped connection
  reads the public pool **and** its own private rows.
* ``linkedin_lead_owners`` — **tenant-private** ownership junction with
  ``tenant_id NOT NULL`` and a **plain FK on ``lead_id``** to the shared
  pool (the ``dossier_access`` pattern).

All methods take an explicit ``tenant_id`` (the seam passes it per request);
a call without a tenant under multi-tenancy raises the seam's
``NoTenantContext`` rather than falling back.
"""

from __future__ import annotations

from typing import Any
from datetime import datetime, timezone

from app.core.rows import row_to_dict
from app.core.store_backend import BACKEND_POSTGRES, open_connection, store_backend
from app.core.tenant_transaction import tenant_transaction
from app.discovery.tradefold import normalize_trade
from app.linkedin.store import clean_linkedin_url, is_person_linkedin_url, split_location


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _required_tenant(tenant_id: str | None) -> str:
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id is required for PostgreSQL LinkedIn store")
    return tenant_id


def _lead_dict(description: Any, row: Any) -> dict[str, Any]:
    lead = row_to_dict(description, row)
    for key, value in lead.items():
        if isinstance(value, datetime):
            lead[key] = value.isoformat()
        elif value is None and key in ("tenant_id",):
            lead[key] = None
    return lead


class PostgresLinkedInStore:
    """Runtime-role access to the LinkedIn domain on PostgreSQL."""

    def _connect(self):
        if store_backend("linkedin_leads") != BACKEND_POSTGRES:
            raise RuntimeError("linkedin_leads PostgreSQL backend is not selected")
        conn = open_connection("linkedin_leads", "")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_user")
                role = cur.fetchone()["current_user"]
            conn.rollback()
            if role != "leadhunter_app":
                raise RuntimeError("LinkedIn PostgreSQL store requires the leadhunter_app runtime role")
            return conn
        except BaseException:
            conn.close()
            raise

    # -- write (byproduct stocking) ---------------------------------------------

    def add(self, records: list[dict[str, Any]], tenant_id: str | None = None) -> dict[str, int]:
        """Stock byproduct rows from email research.

        ``tenant_id=None`` writes to the public platform pool (the harvester/
        byproduct writer path); a tenant id writes the tenant's private intake
        row. Both are allowed by the ``mixed_visibility`` policy.
        """
        inserted = duplicate = dropped = 0
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                for rec in records:
                    url = clean_linkedin_url(rec.get("linkedin_url", ""))
                    if not is_person_linkedin_url(url):
                        dropped += 1
                        continue
                    city, state = split_location(rec.get("location", ""))
                    cur.execute(
                        """
                        INSERT INTO lead_hunter.linkedin_leads
                            (person_name, role, linkedin_url, company_name,
                             domain, trade, city, state, source, source_email,
                             tenant_id, created_at, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now())
                        ON CONFLICT (linkedin_url) DO NOTHING RETURNING id
                        """,
                        (
                            (rec.get("person_name", "") or "").strip(),
                            (rec.get("role", "") or "").strip(),
                            url,
                            (rec.get("company_name", "") or "").strip(),
                            (rec.get("domain", "") or "").strip(),
                            normalize_trade(rec.get("trade", "")),
                            city,
                            state,
                            rec.get("source", "") or "email_research",
                            rec.get("source_email", "") or "",
                            tenant_id,
                        ),
                    )
                    if cur.fetchone() is None:
                        duplicate += 1
                    else:
                        inserted += 1
        finally:
            conn.close()
        return {"inserted": inserted, "duplicate": duplicate, "dropped": dropped}

    # -- serve (exclusive claim at serve) ---------------------------------------

    def _serve_clauses(
        self, trade: str, state: str, city: str,
    ) -> tuple[str, list[Any]]:
        """AND-fragment for the serve filters. Same shape as SQLite store."""
        clauses: list[str] = []
        args: list[Any] = []
        if trade:
            clauses.append("l.trade = %s")
            args.append(trade)
        if state:
            clauses.append("l.state = %s")
            args.append(state.upper())
        if city:
            clauses.append("l.city LIKE %s")
            args.append(f"%{city.strip().upper()}%")
        frag = (" AND " + " AND ".join(clauses)) if clauses else ""
        return frag, args

    def serve(
        self,
        trade: str,
        state: str,
        city: str,
        limit: int,
        user_id: str,
        tenant_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Claim up to ``limit`` unowned-or-mine leads and stamp ownership.

        Exclusivity: a lead claimed by one user (in any tenant) never
        serves to another. Cross-tenant exclusivity is handled by the
        ``held_linkedin_leads()`` SECURITY DEFINER function which returns
        all lead_ids owned across all tenants.
        """
        if limit <= 0:
            return []
        frag, args = self._serve_clauses(trade, state, city)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                tenant_id = _required_tenant(tenant_id)

                # Verify the user is an active member of this tenant
                cur.execute(
                    "SELECT id FROM platform.users WHERE id = %s "
                    "AND tenant_id = %s AND status = 'active' FOR UPDATE",
                    (user_id, tenant_id),
                )
                if cur.fetchone() is None:
                    raise PermissionError("active LinkedIn user is not in tenant")

                # Owner filter: exclude leads owned by ANY user in ANY tenant.
                # The held_linkedin_leads() function is a SECURITY DEFINER that
                # bypasses RLS and returns all owned lead_ids across tenants.
                owner_filter = (
                    "l.id NOT IN (SELECT * FROM lead_hunter.held_linkedin_leads())"
                )
                owner_args = []

                cur.execute(
                    f"""
                    SELECT l.* FROM lead_hunter.linkedin_leads l
                    WHERE {owner_filter}{frag}
                    ORDER BY l.id ASC
                    LIMIT %s
                    """,
                    [*owner_args, *args, limit],
                )
                rows = cur.fetchall()
                description = cur.description
                leads = [row_to_dict(description, r) for r in rows]

                ts = _now()
                for lead in leads:
                    cur.execute(
                        """
                        INSERT INTO lead_hunter.linkedin_lead_owners
                            (lead_id, user_id, tenant_id, created_at)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (tenant_id, lead_id, user_id) DO NOTHING
                        """,
                        (lead["id"], user_id, tenant_id, ts),
                    )
                return [_lead_dict(description, row) for row in rows]
        finally:
            conn.close()

    def unclaimed_count(self, trade: str, state: str = "", city: str = "") -> int:
        """Platform-wide: no tenant. Counts public pool rows that are unowned."""
        frag, args = self._serve_clauses(trade, state, city)
        conn = self._connect()
        try:
            with tenant_transaction(conn) as cur:
                cur.execute(
                    f"""
                    SELECT COUNT(*) AS n FROM lead_hunter.linkedin_leads l
                    WHERE l.tenant_id IS NULL
                      AND l.id NOT IN (
                          SELECT lead_id FROM lead_hunter.linkedin_lead_owners
                      ){frag}
                    """,
                    args,
                )
                row = cur.fetchone()
                return int(row["n"]) if row else 0
        finally:
            conn.close()

    # -- read -------------------------------------------------------------------

    def list_owned(
        self,
        user_id: str,
        trade: str = "",
        state: str = "",
        city: str = "",
        limit: int = 200,
        tenant_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """The user's own LinkedIn leads (claimed at serve), newest first."""
        frag, args = self._serve_clauses(trade, state, city)
        tenant_id = _required_tenant(tenant_id)
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    f"""
                    SELECT l.*, o.created_at AS claimed_at FROM lead_hunter.linkedin_leads l
                    JOIN lead_hunter.linkedin_lead_owners o ON o.lead_id = l.id
                    AND o.user_id = %s AND o.tenant_id = %s{frag}
                    ORDER BY o.created_at DESC, l.id DESC
                    LIMIT %s
                    """,
                    [user_id, tenant_id, *args, limit],
                )
                rows = cur.fetchall()
                description = cur.description
                return [_lead_dict(description, row) for row in rows]
        finally:
            conn.close()

    def pool_stats(self, tenant_id: str | None = None) -> dict[str, Any]:
        """Honest pool inventory.

        With a tenant: total/claimed/unclaimed include the tenant's private intake.
        Without a tenant (platform view): public pool only.
        """
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                if tenant_id:
                    _required_tenant(tenant_id)
                    cur.execute(
                        "SELECT COUNT(*) AS n FROM lead_hunter.linkedin_leads "
                        "WHERE tenant_id IS NULL OR tenant_id = %s",
                        (tenant_id,),
                    )
                    total = int(cur.fetchone()["n"])
                    cur.execute(
                        "SELECT COUNT(DISTINCT lead_id) AS n "
                        "FROM lead_hunter.linkedin_lead_owners "
                        "WHERE tenant_id = %s",
                        (tenant_id,),
                    )
                else:
                    cur.execute(
                        "SELECT COUNT(*) AS n FROM lead_hunter.linkedin_leads "
                        "WHERE tenant_id IS NULL"
                    )
                    total = int(cur.fetchone()["n"])
                    cur.execute(
                        "SELECT COUNT(DISTINCT lead_id) AS n "
                        "FROM lead_hunter.linkedin_lead_owners"
                    )
                claimed = int(cur.fetchone()["n"])

                if tenant_id:
                    _required_tenant(tenant_id)
                    cur.execute(
                        "SELECT trade, COUNT(*) AS n "
                        "FROM lead_hunter.linkedin_leads "
                        "WHERE tenant_id IS NULL OR tenant_id = %s "
                        "GROUP BY trade ORDER BY COUNT(*) DESC",
                        (tenant_id,),
                    )
                else:
                    cur.execute(
                        "SELECT trade, COUNT(*) AS n "
                        "FROM lead_hunter.linkedin_leads "
                        "WHERE tenant_id IS NULL GROUP BY trade "
                        "ORDER BY COUNT(*) DESC"
                    )
                by_trade = {r["trade"] or "(unknown)": int(r["n"])
                            for r in cur.fetchall()}

            return {
                "total": total,
                "claimed": claimed,
                "unclaimed": total - claimed,
                "by_trade": by_trade,
            }
        finally:
            conn.close()