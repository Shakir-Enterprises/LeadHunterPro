"""The lead domain on PostgreSQL, in the shape the SQLite store already has.

``LeadResearchStore`` keys everything on ``email_hash`` and scopes visibility
with an ``EXISTS`` over ``dossier_owners`` -- a per-user junction — while the
columns it reads back (``folder``, ``tags``, ``hidden``, ``crm_status``,
``next_action``) sit on the *shared* row. Revision ``a7c5e91d4b28`` moved that
half into ``lead_hunter.dossier_access`` and revision ``b8d6f2a4c19e`` gave the
shared row a discovery order to replace SQLite's ``rowid``.

What changes in the translation, and why
----------------------------------------
**Ownership is the access row.** SQLite asks two questions — "is this my
``user_id``?" and "does a ``dossier_owners`` row name me?" — because the first
researcher's id sits on the shared row. Every non-empty ``dossiers.user_id`` has
a matching ``dossier_owners`` row (``save`` writes one, and the boot backfill
copies the rest), so the second question already subsumes the first. PostgreSQL
therefore asks one: *is there a ``dossier_access`` row for this user?* That is
not a simplification made for convenience — it is the same set.

**Legacy rows are the ``user_id = ''`` access row.** SQLite's ``include_legacy``
admits ``d.user_id = ''`` — the pre-auth rows the admin's own dashboard owns.
The data migration gives exactly those rows a ``dossier_access`` row owned by
``''``, so the same predicate survives the port unchanged rather than turning
into a guess about which rows "look legacy".

**A tenant-wide view must pick one access row.** The admin's unfiltered list
shows each dossier once, because SQLite had one row for it. Under the split, two
users of one company may each hold their own access row, so "the" folder is
genuinely ambiguous. The ambiguity is resolved the only honest way — a
deterministic pick (earliest ``served_at``, then lowest ``user_id``) — rather
than by inventing a merge. It is the pre-existing ambiguity §2.1 of the design
records, not a new one.

**Dialect.** ``json_extract`` becomes ``#>>``, ``json_each`` becomes
``jsonb_array_elements_text``, ``date(created_at)`` becomes
``(created_at AT TIME ZONE 'UTC')::date``, ``rowid`` becomes ``seq``, and
``LIKE`` becomes ``ILIKE`` — SQLite's ``LIKE`` is case-insensitive for ASCII by
default and PostgreSQL's is not, so a literal port would silently stop matching
a company typed with different capitalisation.

What this module is not
-----------------------
It is not wired into the routes yet. ``lead_research/service.py`` keeps serving
every request until the endpoints are reopened one at a time (increment 3.7),
which is what keeps a half-ported domain from being reachable.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Iterator

from app.core.store_backend import BACKEND_POSTGRES, open_connection, store_backend
from app.core.tenant_transaction import tenant_transaction
from app.core.tenant_usage import METRIC_LEADS_SERVED, record_usage
from app.lead_research.models import LeadDossier, LeadMeta
from app.lead_research.service import (
    LeadResearchStore,
    _email_hash,
    _exclusivity_cutoff_moment,
    _live_claim_pg,
    is_dead_domain_dossier,
)

#: The columns that left the shared row for ``dossier_access``. Read through the
#: access alias ``a``, never from ``d``.
_PRIVATE = ("folder", "tags", "hidden", "crm_status", "next_action")

#: The columns the list readers return, in the order :meth:`_row_to_lead` unpacks
#: them. Named once so ``query_leads`` and ``all_matching`` cannot drift apart --
#: the two produce the same record shape by contract, and a column added to one
#: SELECT but not the other is a silent positional mis-read, not an error.
_LIST_COLS = (
    "d.email_hash, d.email, d.domain, "
    "(d.dossier_json::jsonb #>> '{company,name}') AS _cn, d.dossier_json, "
    "coalesce(a.folder, '') AS folder, coalesce(a.tags, '[]') AS tags, "
    "(d.created_at AT TIME ZONE 'UTC')::date::text AS created_on, "
    "d.recommendation, d.potential_score, d.bound, "
    "coalesce(a.crm_status, 'researched') AS crm_status, "
    "coalesce(a.next_action, '') AS next_action"
)

#: ``(created_at AT TIME ZONE 'UTC')::date`` is how SQLite's ``date(created_at)``
#: is spelled here. Named so a filter and a projection cannot drift.
_DAY = "(d.created_at AT TIME ZONE 'UTC')::date"


class PostgresLeadResearchStore:
    """Lead reads and writes against ``lead_hunter``, scoped to one tenant.

    The tenant is bound at construction and applied per statement through
    ``tenant_transaction``: an unbound connection would read ``dossier_access``
    as a stranger and answer every private read as empty. ``user_id`` and
    ``is_admin`` are defaults for the methods whose SQLite signature carries no
    user — ``get_crm(email)`` is the clearest one — and every method that *does*
    receive them uses the arguments it was given.
    """

    def __init__(self, tenant_id: str, *, user_id: str = "",
                 is_admin: bool = False) -> None:
        self._tenant_id = tenant_id
        self._user_id = user_id
        self._is_admin = is_admin

    # -- connection ----------------------------------------------------

    def _connect(self):
        if store_backend("lead_research") != BACKEND_POSTGRES:
            raise RuntimeError("lead_research PostgreSQL backend is not selected")
        return open_connection("lead_research", "")

    @contextmanager
    def _tx(self, tenant_id: str | None = None) -> Iterator[Any]:
        """A cursor whose connection carries this store's tenant.

        ``tenant_transaction`` commits on a clean exit, which is correct for the
        writes below and harmless for the reads: a read that committed nothing
        commits nothing.
        """
        conn = self._connect()
        try:
            with tenant_transaction(
                conn, self._tenant_id if tenant_id is None else tenant_id
            ) as cur:
                yield cur
        finally:
            conn.close()

    # -- the visibility join -------------------------------------------

    def _access(self, user_id: str, is_admin: bool, include_legacy: bool,
                ) -> tuple[str, list[Any], str]:
        """The FROM clause, its arguments, and whether a row must be found.

        Returns ``(from_sql, args, required)``:

        * user-scoped — the LATERAL finds *that user's* access row (plus the
          legacy ``''`` row when ``include_legacy``);
        * tenant-wide (admin, or no user named) — the LATERAL takes any access
          row this company holds.

        ``required`` is ``a.user_id IS NOT NULL`` in **both** cases, and that is
        the difference between this and the SQLite original. There, ``dossiers``
        *was* the scoped table: "no user filter" meant "every row in the one
        deployment", which is what an admin wants. Here ``dossiers`` is shared
        inventory that every company serves from, so the same query with no
        ownership predicate returns the whole **platform** — and an admin's
        export silently becomes every other company's lead list.

        The join therefore stays inner in the tenant-wide case too. "Tenant
        wide" means every lead this company holds, which is what the admin's
        dashboard is a view of; the platform's inventory is not theirs to see.
        Row level security already bounds the subquery to this company's access
        rows, so ``owner = "true"`` with a required match is exactly that set.
        """
        args: list[Any] = []
        if user_id and not is_admin:
            if include_legacy:
                owner = "(a.user_id = %s OR a.user_id = '')"
                args.append(user_id)
            else:
                owner = "a.user_id = %s"
                args.append(user_id)
        else:
            # No owner predicate needed: the subquery is already bounded to this
            # company's rows by policy, and ``required`` keeps the join inner.
            owner = "true"

        sql = (
            "FROM lead_hunter.dossiers d "
            "LEFT JOIN LATERAL ("
            f"  SELECT a.user_id, a.folder, a.tags, a.hidden, a.crm_status, "
            f"         a.next_action FROM lead_hunter.dossier_access a "
            f"  WHERE a.email_hash = d.email_hash AND {owner} "
            f"  ORDER BY a.served_at ASC, a.user_id ASC LIMIT 1"
            ") a ON true"
        )
        return sql, args, "a.user_id IS NOT NULL"

    # -- the shared WHERE builder --------------------------------------

    def _filter_where(self, *, recommendation: str | None = None,
                      bound: bool | None = None, min_score: float | None = None,
                      folder: str | None = None, tag: str | None = None,
                      date: str | None = None, source_emails: set[str] | None = None,
                      q: str | None = None, global_scope: bool = False,
                      user_id: str | None = None, is_admin: bool = False,
                      include_legacy: bool = False,
                      crm_status: str | None = None,
                      ) -> tuple[str, str, list[Any]]:
        """``(from_sql, where_sql, args)`` — the SQLite builder's PostgreSQL twin.

        Every condition mirrors ``LeadResearchStore._filter_where``; the
        docstrings there explain *what* each filter means, and this one exists so
        the two cannot disagree about the SQL. The one difference worth naming is
        the metadata source: SQLite reads ``d.folder`` and friends off the shared
        row, and this reads them off the access row with a default for the
        no-access case, so an unfiled legacy dossier keeps the same defaults both
        engines give it.
        """
        if user_id is None:
            user_id = self._user_id

        from_sql, args, required = self._access(user_id or "", is_admin, include_legacy)
        conds = [required, "coalesce(a.hidden, 0) = 0"]

        if recommendation is None:
            conds.append("d.recommendation NOT IN ('skip', '')")
        elif recommendation == "*":
            pass  # every recommendation incl. skip/ungated (the CSV "all" path)
        else:
            conds.append("d.recommendation = %s")
            args.append(recommendation)

        if bound is not None:
            conds.append("d.bound = %s")
            args.append(1 if bound else 0)

        if crm_status:
            if crm_status == "researched":
                # '' (pre-migration rows) reads as 'researched' -- same folding
                # the SQLite builder does, so the filter matches them too.
                conds.append("coalesce(a.crm_status, 'researched') IN ('researched', '')")
            else:
                conds.append("coalesce(a.crm_status, 'researched') = %s")
                args.append(crm_status)

        if min_score is not None:
            conds.append("d.potential_score >= %s")
            args.append(float(min_score))

        if folder is None:
            if not global_scope:
                conds.append("coalesce(a.folder, '') = ''")  # the Unfiled inbox
        elif folder != "*":
            conds.append("coalesce(a.folder, '') = %s")
            args.append(folder)

        if tag:
            conds.append(
                "EXISTS (SELECT 1 FROM "
                "jsonb_array_elements_text(coalesce(a.tags, '[]')::jsonb) AS jt(v) "
                "WHERE jt.v = %s)"
            )
            args.append(tag)

        if date:
            conds.append(f"{_DAY} = %s::date")
            args.append(date)

        if source_emails:
            ems = [e for e in dict.fromkeys(source_emails) if e]
            if ems:
                conds.append(f"d.email IN ({','.join('%s' for _ in ems)})")
                args.extend(ems)

        if q and q.strip():
            lit = (q or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{lit}%"
            # ILIKE, not LIKE: SQLite's LIKE folds ASCII case by default and
            # PostgreSQL's does not, so a literal translation would quietly stop
            # matching "Acme" against "acme" -- a search that returns nothing
            # looks like an empty store, not a bug.
            conds.append(
                "(d.email ILIKE %s ESCAPE '\\' OR d.domain ILIKE %s ESCAPE '\\' "
                "OR (d.dossier_json::jsonb #>> '{company,name}') ILIKE %s ESCAPE '\\' "
                "OR (d.dossier_json::jsonb #>> '{refined_company}') ILIKE %s ESCAPE '\\' "
                "OR (d.dossier_json::jsonb #>> '{person,name}') ILIKE %s ESCAPE '\\' "
                "OR (d.dossier_json::jsonb #>> '{person,role}') ILIKE %s ESCAPE '\\')"
            )
            args.extend([like] * 6)

        return from_sql, " AND ".join(conds), args

    # -- record shape ---------------------------------------------------

    @staticmethod
    def _row_to_lead(r) -> dict[str, Any]:
        """Row -> the record both SQL readers return (SQLite's column order)."""
        return {
            "email_hash": r["email_hash"], "email": r["email"], "domain": r["domain"],
            "dossier": LeadDossier.from_dict(json.loads(r["dossier_json"])),
            "folder": r["folder"] or "", "tags": LeadMeta.from_db(r["folder"], r["tags"]).tags,
            "created_at": r["created_on"] or "",
            "recommendation": r["recommendation"], "potential_score": r["potential_score"], "bound": r["bound"],
            "crm_status": r["crm_status"] or "researched", "next_action": r["next_action"] or "",
        }

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def get(self, email: str) -> LeadDossier | None:
        """One dossier by email. The row is shared inventory, so it is read
        without a visibility join — exactly as the SQLite store reads it."""
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "SELECT dossier_json FROM lead_hunter.dossiers WHERE email_hash = %s",
                (eh,),
            )
            row = cur.fetchone()
        return LeadDossier.from_dict(json.loads(row["dossier_json"])) if row else None

    def count(self) -> int:
        """How many leads this company holds.

        SQLite's ``COUNT(*) FROM dossiers`` was the deployment's row count,
        which under tenancy is the platform's inventory size -- a number no
        customer should be shown and no admin should be handed. The bound is the
        access join, the same one every list uses.
        """
        from_sql, args, required = self._access(
            self._user_id, self._is_admin, False
        )
        with self._tx() as cur:
            cur.execute(
                f"SELECT count(*) {from_sql} WHERE {required}", args
            )
            return cur.fetchone()["count"]

    def list_all(self, user_id: str = "", is_admin: bool = False,
                 include_legacy: bool = False) -> list[LeadDossier]:
        """Every dossier this caller may see, newest first.

        Sorted by ``updated_at`` as SQLite sorts it. An admin (or a caller that
        named no user) sees the whole tenant; a named user sees their own access
        rows, plus the legacy ``''`` rows when asked.
        """
        from_sql, args, required = self._access(user_id, is_admin, include_legacy)
        with self._tx() as cur:
            cur.execute(
                f"SELECT d.dossier_json {from_sql} "
                f"WHERE {required} ORDER BY d.updated_at DESC",
                args,
            )
            rows = cur.fetchall()
        return [LeadDossier.from_dict(json.loads(r["dossier_json"])) for r in rows]

    def get_meta(self, email: str) -> LeadMeta | None:
        """One dossier's folder + tags for the bound user, or None.

        None has two meanings here and they are the same answer to the caller:
        no such dossier, or no such dossier *for this user*. SQLite could not
        tell them apart either — it read one deployment-wide column.
        """
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "SELECT coalesce(folder, ''), coalesce(tags, '[]') "
                "FROM lead_hunter.dossier_access "
                "WHERE email_hash = %s AND user_id = %s",
                (eh, self._user_id),
            )
            row = cur.fetchone()
        return LeadMeta.from_db(row["folder"], row["tags"]) if row else None

    def all_meta(self, user_id: str = "", is_admin: bool = False,
                 include_legacy: bool = False) -> dict[str, LeadMeta]:
        """``{email_hash: LeadMeta}`` for every dossier this caller may see."""
        from_sql, args, required = self._access(user_id, is_admin, include_legacy)
        with self._tx() as cur:
            cur.execute(
                f"SELECT d.email_hash, coalesce(a.folder, '') AS folder, "
                f"coalesce(a.tags, '[]') AS tags {from_sql} WHERE {required}",
                args,
            )
            rows = cur.fetchall()
        return {r["email_hash"]: LeadMeta.from_db(r["folder"], r["tags"]) for r in rows}

    def query_leads(self, *, limit: int = 100, offset: int = 0,
                    **filters) -> tuple[list[dict[str, Any]], int]:
        """SQL filter + sort + paginate. ``(page, total)``, same as SQLite.

        ``total`` is counted with the SAME FROM and WHERE — counting through a
        different join would make the header disagree with the page it labels.
        Ordered by ``d.seq`` (the translation of SQLite's ``rowid``): discovery
        order, stable across calls, which is what pagination needs.
        """
        from_sql, where, args = self._filter_where(**filters)
        with self._tx() as cur:
            cur.execute(
                f"SELECT count(*) {from_sql} WHERE {where}", args
            )
            total = cur.fetchone()["count"]
            cur.execute(
                f"SELECT {_LIST_COLS} {from_sql} WHERE {where} "
                "ORDER BY d.seq ASC LIMIT %s OFFSET %s",
                [*args, int(limit), int(offset)],
            )
            rows = cur.fetchall()
        return [self._row_to_lead(r) for r in rows], total

    def all_matching(self, **filters) -> list[dict[str, Any]]:
        """Every dossier matching the user-view filters — the CSV-export path."""
        from_sql, where, args = self._filter_where(**filters)
        with self._tx() as cur:
            cur.execute(
                f"SELECT {_LIST_COLS} {from_sql} WHERE {where} ORDER BY d.seq ASC",
                args,
            )
            rows = cur.fetchall()
        return [self._row_to_lead(r) for r in rows]

    def distinct_dates(self, user_id: str = "", is_admin: bool = False,
                       include_legacy: bool = False) -> list[str]:
        """Every extraction date on a visible dossier, newest first."""
        from_sql, args, required = self._access(user_id, is_admin, include_legacy)
        with self._tx() as cur:
            cur.execute(
                f"SELECT DISTINCT {_DAY}::text AS d {from_sql} "
                f"WHERE {required} AND coalesce(a.hidden, 0) = 0 "
                f"AND {_DAY} IS NOT NULL ORDER BY d DESC",
                args,
            )
            rows = cur.fetchall()
        return [r["d"] for r in rows]

    def tag_counts(self, user_id: str = "", is_admin: bool = False,
                   include_legacy: bool = False) -> list[dict[str, Any]]:
        """Global tag counts over the actionable set, most used first."""
        from_sql, args, required = self._access(user_id, is_admin, include_legacy)
        with self._tx() as cur:
            cur.execute(
                "SELECT jt.v AS tag, count(*) AS cnt "
                f"{from_sql} "
                "CROSS JOIN LATERAL "
                "jsonb_array_elements_text(coalesce(a.tags, '[]')::jsonb) AS jt(v) "
                f"WHERE {required} AND coalesce(a.hidden, 0) = 0 "
                "AND d.recommendation NOT IN ('skip', '') "
                "GROUP BY jt.v ORDER BY cnt DESC, lower(jt.v) ASC",
                args,
            )
            rows = cur.fetchall()
        # The alias is ``cnt`` (so ``ORDER BY cnt`` above is unambiguous), while
        # the public contract with the SQLite store is ``{"tag", "count"}`` —
        # map across rather than reading ``r["count"]``, which is what this line
        # did and why it raised KeyError the first time it was ever run.
        return [{"tag": r["tag"], "count": r["cnt"]} for r in rows]

    def hidden_hashes(self) -> set[str]:
        """Hashes this company has hidden. Scoped by row level security to the
        tenant, which is stricter than the SQLite original — there the flag was
        one deployment-wide column."""
        with self._tx() as cur:
            cur.execute(
                "SELECT email_hash FROM lead_hunter.dossier_access WHERE hidden = 1"
            )
            rows = cur.fetchall()
        return {r["email_hash"] for r in rows}

    def research_dates(self) -> dict[str, str]:
        """``{email_hash: YYYY-MM-DD}`` — when each held dossier was first stored.

        Bounded by the access join for the same reason as :meth:`count`: the
        date cover on the admin's data-control screen is a view of this
        company's leads, not of everything the platform has ever researched.
        """
        from_sql, args, required = self._access(
            self._user_id, self._is_admin, False
        )
        with self._tx() as cur:
            cur.execute(
                f"SELECT d.email_hash, {_DAY}::text AS _day {from_sql} WHERE {required}",
                args,
            )
            rows = cur.fetchall()
        return {r["email_hash"]: (r["_day"] or "") for r in rows}

    def visibility_by_date(self) -> dict[str, dict[str, int]]:
        """``{date: {total, hidden}}`` — the admin's per-date data control view."""
        hidden = self.hidden_hashes()
        out: dict[str, dict[str, int]] = {}
        for eh, date in self.research_dates().items():
            if not date:
                continue
            rec = out.setdefault(date, {"total": 0, "hidden": 0})
            rec["total"] += 1
            if eh in hidden:
                rec["hidden"] += 1
        return out

    def get_crm(self, email: str) -> dict[str, Any] | None:
        """One lead's CRM state and its timeline.

        CRM state is private, so this reads the *bound user's* access row: a
        dossier the user has no access row for is not theirs and returns None,
        the same answer SQLite gives for a dossier that does not exist.
        """
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "SELECT crm_status, next_action FROM lead_hunter.dossier_access "
                "WHERE email_hash = %s AND user_id = %s",
                (eh, self._user_id),
            )
            row = cur.fetchone()
            if row is None:
                return None
            cur.execute(
                "SELECT id, kind, detail, user_id, username, created_at "
                "FROM lead_hunter.crm_events WHERE email_hash = %s "
                "ORDER BY id ASC LIMIT 200",
                (eh,),
            )
            events = cur.fetchall()
        return {
            "crm_status": row["crm_status"] or "",
            "next_action": row["next_action"] or "",
            "events": [
                {"id": r["id"], "kind": r["kind"], "detail": r["detail"],
                 "user_id": r["user_id"] or "", "username": r["username"] or "",
                 "created_at": r["created_at"].isoformat() if hasattr(r["created_at"], "isoformat") else (r["created_at"] or "")}
                for r in events
            ],
        }

    def deleted_log(self, limit: int = 100) -> dict[str, object]:
        """The delete audit feed, newest first. Tenant-scoped by policy."""
        with self._tx() as cur:
            cur.execute(
                "SELECT email, deleted_at, reason, user_id, username, admin_decision "
                "FROM lead_hunter.deleted_leads ORDER BY deleted_at DESC LIMIT %s",
                (int(limit),),
            )
            rows = cur.fetchall()
            cur.execute("SELECT count(*) FROM lead_hunter.deleted_leads")
            total = cur.fetchone()["count"]
        return {
            "total": total,
            "deleted": [
                {
                    "email": r["email"],
                    "deleted_at": r["deleted_at"].isoformat() if hasattr(r["deleted_at"], "isoformat") else r["deleted_at"],
                    "reason": r["reason"], "user_id": r["user_id"],
                    "username": r["username"] or r["user_id"] or "unknown",
                    "admin_decision": r["admin_decision"],
                }
                for r in rows
            ],
        }

    def deleted_emails(self) -> set[str]:
        """This company's suppression pool: deleted and not restored.

        Tenant-scoped, and that is the point of the ``(tenant_id, email)`` key —
        one company's delete no longer speaks for every other.
        """
        with self._tx() as cur:
            cur.execute(
                "SELECT email FROM lead_hunter.deleted_leads "
                "WHERE admin_decision <> 'restored'"
            )
            rows = cur.fetchall()
        return {r["email"] for r in rows}

    def taken_by_others(self, user_id: str = "") -> set[str]:
        """Emails another account already owns — the exclusivity snapshot.

        SQLite asks two questions (the first-owner column, and *some* other owner
        row); PostgreSQL asks one, because the first owner always has an access
        row of their own. See the module docstring.

        Exclusivity is now **company-scoped, and that is a change**. Row level
        security hides every other company's access rows, so "another owner" can
        only be a colleague: a lead two companies both researched is not a
        conflict, because the dossier is shared inventory and each of them holds
        its own claim. Under SQLite this compared against every account in the
        deployment, which would have made the second company's research fail on
        a lead the first had no exclusive right to.

        Windowed since increment 3.14: only a claim served *inside*
        ``LEAD_EXCLUSIVITY_DAYS`` makes a lead somebody else's. Past it the lead
        is intake again, which is why an aged row here stops blocking and the
        colleague's own copy is untouched — the window is a gate on new claims,
        never a delete.
        """
        user_id = user_id or self._user_id
        if not user_id:
            return set()
        live, live_args = _live_claim_pg(
            "o.served_at", _exclusivity_cutoff_moment()
        )
        with self._tx() as cur:
            cur.execute(
                "SELECT d.email FROM lead_hunter.dossiers d "
                "WHERE d.email <> '' "
                "  AND EXISTS (SELECT 1 FROM lead_hunter.dossier_access o "
                "              WHERE o.email_hash = d.email_hash "
                f"                AND o.user_id <> %s AND {live}) "
                "  AND NOT EXISTS (SELECT 1 FROM lead_hunter.dossier_access m "
                "                  WHERE m.email_hash = d.email_hash AND m.user_id = %s)",
                (user_id, *live_args, user_id),
            )
            rows = cur.fetchall()
        return {r["email"] for r in rows}

    def owned_by_another(self, email: str, user_id: str = "") -> bool:
        """The live per-email exclusivity check (the research-time race guard).

        Windowed on the same cutoff as :meth:`taken_by_others` — the two ask one
        question at two moments (run start, and the instant a lead is saved),
        and a window applied to only one of them would make a run skip a lead
        the gate had released, or save one it had just refused. Both directions
        are silent, so both sides carry ``_live_claim_pg``.
        """
        user_id = user_id or self._user_id
        if not user_id:
            return False
        eh = _email_hash(email)
        live, live_args = _live_claim_pg(
            "o.served_at", _exclusivity_cutoff_moment()
        )
        with self._tx() as cur:
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM lead_hunter.dossier_access m "
                "               WHERE m.email_hash = d.email_hash AND m.user_id = %s), "
                "       EXISTS (SELECT 1 FROM lead_hunter.dossier_access o "
                "               WHERE o.email_hash = d.email_hash "
                f"                 AND o.user_id <> %s AND {live}) "
                "FROM lead_hunter.dossiers d WHERE d.email_hash = %s",
                (user_id, user_id, *live_args, eh),
            )
            row = cur.fetchone()
        if row is None:
            return False
        mine, other_owner = row
        if mine:
            return False  # the caller is an owner -- their lead
        return bool(other_owner)

    def owned_by(self, email: str, user_id: str = "") -> bool:
        """True when this company holds this lead for ``user_id``.

        The backend-neutral twin of the SQLite method of the same name, and the
        one the route's access check needs: ``dossiers`` carries no owner here,
        so a raw ``SELECT user_id FROM dossiers`` — what ``_user_owns_dossier``
        did — would find no column, or, read through a SQLite connection, no
        row. Ownership lives on ``dossier_access``, which row level security has
        already bounded to this company; the tenant predicate is spelled out
        anyway so the statement means what it says on its own.

        An empty ``user_id`` means *nobody*, and deliberately does not fall back
        to the store's bound user the way ``owned_by_another`` does. The SQLite
        store has no bound user to fall back to, and a pair of twins that answer
        the same arguments differently is worse than one that always says no:
        the route passes ``user.id`` explicitly, so the fallback would never
        fire in production and could only ever be discovered by a test.
        """
        if not user_id:
            return False
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "SELECT 1 FROM lead_hunter.dossier_access "
                "WHERE email_hash = %s AND user_id = %s AND tenant_id = %s",
                (eh, user_id, self._tenant_id),
            )
            return cur.fetchone() is not None

    # -- folders --------------------------------------------------------

    def _folder_rows(self, user_id: str, is_admin: bool, include_legacy: bool,
                     ) -> tuple[list[tuple], dict[str, int]]:
        """``(catalog rows, {folder: live count})`` — one round trip for both.

        The counts are grouped once and matched in Python rather than correlated
        per folder: a correlated subquery needs the visibility join spelled a
        second time, and a copy of that join is exactly the thing that drifts
        away from the one the list uses.
        """
        if is_admin:
            owner_sql, owner_args = "true", []
        elif include_legacy:
            owner_sql, owner_args = "(f.user_id = %s OR f.user_id = '')", [user_id]
        else:
            owner_sql, owner_args = "f.user_id = %s", [user_id]

        from_sql, args, required = self._access(user_id, is_admin, include_legacy)
        with self._tx() as cur:
            # Self-heal the catalog FIRST, in this transaction, exactly as the
            # SQLite reader does on every call: a folder name that only rides on
            # leads -- pre-catalog legacy data, or a rename that moved them -- is
            # not in the catalog yet, and a folder filter that cannot offer it
            # hides every lead filed under it. Without this call the ported store
            # answered a narrower catalog than the engine it replaced, which the
            # parity gate found on the first migrated database rather than review.
            self._backfill_folders(cur)
            cur.execute(
                f"SELECT f.name, f.created_at FROM lead_hunter.folders f "
                f"WHERE {owner_sql} ORDER BY f.created_at DESC, lower(f.name) ASC",
                owner_args,
            )
            rows = cur.fetchall()
            cur.execute(
                f"SELECT coalesce(a.folder, '') AS folder, count(*) {from_sql} "
                f"WHERE {required} AND coalesce(a.hidden, 0) = 0 "
                "AND d.recommendation NOT IN ('skip', '') "
                "GROUP BY coalesce(a.folder, '')",
                args,
            )
            counts = {r["folder"]: r["count"] for r in cur.fetchall()}
        return rows, counts

    def list_folders(self, user_id: str = "", is_admin: bool = False,
                     include_legacy: bool = False) -> list[dict[str, Any]]:
        """Every owned catalog folder with its live lead count, newest first."""
        rows, counts = self._folder_rows(
            user_id or self._user_id, is_admin, include_legacy
        )
        return [
            {"name": r["name"], "created_at": _stamp(r["created_at"]), "count": counts.get(r["name"], 0)}
            for r in rows
        ]

    def folder_catalog(self, user_id: str = "", is_admin: bool = False,
                       include_legacy: bool = False) -> dict[str, Any]:
        """The organization mailbox overview — folders, unfiled, total.

        Counts only what the list would show (hidden and skip/ungated excluded),
        so the folder chips sum to ``total`` — the "chip says 313 but the view
        shows 38" defect the SQLite version was written to fix.
        """
        rows, by_folder = self._folder_rows(
            user_id or self._user_id, is_admin, include_legacy
        )
        total = sum(by_folder.values())
        listed = {name for name, _ in rows}
        # Honesty union: a folder name on a VISIBLE dossier must appear even when
        # this user owns no catalog row for it, or the chips stop summing.
        extra = [
            {"name": name, "created_at": "", "count": count}
            for name, count in sorted(by_folder.items(), key=lambda kv: kv[0].lower())
            if name and name not in listed
        ]
        return {
            "folders": [
                {"name": name, "created_at": _stamp(created),
                 "count": by_folder.get(name, 0)}
                for name, created in rows
            ] + extra,
            "unfiled": by_folder.get("", 0),
            "total": total,
        }

    # ------------------------------------------------------------------
    # Writes
    #
    # Every one of these lands on ``dossier_access``, never on the shared row.
    # That is the split: a write to the canonical row would be one company
    # editing what every other company reads.
    # ------------------------------------------------------------------

    def _bill_lead(self, cur, email_hash: str, owner: str) -> None:
        """Record the handover of one lead to one person, once.

        Called only when a NEW access row was actually inserted -- a re-save of
        a lead somebody already holds is not a second delivery, and the ledger's
        ``(tenant, metric, unit)`` key would refuse it anyway. Recording inside
        this transaction means a crash loses the row and the charge together.

        ``owner == ""`` is the legacy/unowned access row the admin's own
        dashboard uses. Nobody received it, so nothing is billed.
        """
        if not owner:
            return
        record_usage(
            cur, self._tenant_id, METRIC_LEADS_SERVED, f"{email_hash}:{owner}"
        )

    def _access_upsert(self, cur, email_hash: str, owner: str) -> bool:
        """Create this company's access row if the dossier has none for them.

        ``DO NOTHING`` on conflict, never an update: the folder, tags and CRM
        stage are the user's, and a re-research of the company must not wipe
        them -- the same survival rule the SQLite store states for its columns.
        Returns True only when a row was actually created.
        """
        cur.execute(
            "INSERT INTO lead_hunter.dossier_access "
            "(email_hash, tenant_id, user_id) VALUES (%s, %s, %s) "
            "ON CONFLICT (email_hash, user_id) DO NOTHING",
            (email_hash, self._tenant_id, owner),
        )
        return cur.rowcount > 0

    def save(self, dossier: LeadDossier, user_id: str = "") -> None:
        """Save or update a dossier, and record that this company received it.

        The canonical upsert deliberately does not rewrite ``email`` or
        ``domain`` on conflict -- the same columns SQLite's ``DO UPDATE SET``
        leaves alone, because the first research that found the company owns
        that spelling.
        """
        from app.discovery.tradefold import normalize_trade

        eh = _email_hash(dossier.email)
        rec, score, bound = LeadResearchStore._filter_values(dossier)
        trade = normalize_trade(dossier.company.industry)
        owner = user_id or ""
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO lead_hunter.dossiers "
                "(email_hash, email, domain, dossier_json, recommendation, "
                " potential_score, bound, trade, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now()) "
                "ON CONFLICT (email_hash) DO UPDATE SET "
                "  dossier_json = EXCLUDED.dossier_json, "
                "  recommendation = EXCLUDED.recommendation, "
                "  potential_score = EXCLUDED.potential_score, "
                "  bound = EXCLUDED.bound, "
                "  trade = EXCLUDED.trade, "
                "  updated_at = now()",
                (eh, dossier.email, dossier.domain, json.dumps(dossier.to_dict()),
                 rec, score, bound, trade),
            )
            if self._access_upsert(cur, eh, owner):
                self._bill_lead(cur, eh, owner)

    def add_owner(self, email: str, user_id: str) -> bool:
        """Record that ``user_id``'s own search surfaced an existing dossier.

        The cache-hit path: the lead was already researched, so no credits were
        spent, but it did land on this user's dashboard -- which is why the
        handover is billed and the shared row is not touched.
        """
        if not user_id:
            return False
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO lead_hunter.dossier_access "
                "(email_hash, tenant_id, user_id) "
                "SELECT d.email_hash, %s, %s FROM lead_hunter.dossiers d "
                "WHERE d.email_hash = %s "
                "ON CONFLICT (email_hash, user_id) DO NOTHING",
                (self._tenant_id, user_id, eh),
            )
            created = cur.rowcount > 0
            if created:
                self._bill_lead(cur, eh, user_id)
        return created

    def serve_shared(self, count: int, *, trade: str = "", location: str = "",
                     user_id: str = "") -> list[LeadDossier]:
        """Hand out researched inventory nobody owns yet — instant serve.

        The candidature is read through the canonical table (shared inventory)
        and the ownership test through :func:`claimed_dossier_hashes`, because
        the claim must be judged platform-wide: a lead another *company* holds
        is not available here, and ``dossier_access`` under row level security
        is not allowed to say so. See the function's own migration for why that
        is a gate rather than a widened policy.

        The claim itself is one ``INSERT ... SELECT ... WHERE NOT EXISTS``, so
        two servers racing the same lead cannot both win.

        **Not windowed, and that is a decision with a reason.** ``taken_by_others``
        and ``owned_by_another`` read ``dossier_access`` directly and carry the
        window; this method asks :func:`claimed_dossier_hashes`, which is not
        windowed, so here the pre-window rule still holds. Windowing that door
        without more is not a small change: the door reads ``dossier_access`` with
        no predicate, so it counts a ``user_id = ''`` stock row as a claim. Today
        both of those errors cancel — PostgreSQL refuses to hand out harvester
        stock *and* refuses to hand out anyone's paid research, which is the same
        answer SQLite gives for the second question and the wrong one for the
        first. Opening the window releases the whole backlog at once, and instant
        serve becomes both a giveaway of another company's paid research and, on
        a database whose inventory has aged, a way for a run to satisfy its whole
        target without researching anything — measured, not predicted: it is what
        broke ``test_pg_job_ledger``'s submitted run.

        Fixing it needs a canonical, non-private marker for "this row is stock",
        because the stock/claim distinction currently lives on the same private
        table as the claim and row level security confines it to one company.
        That is a schema change with its own migration, so it is a separate
        increment (see ``port_03_leads_design.md`` §7.15) rather than something
        folded into the window.
        """
        from app.harvester.store import state_from_location
        from app.lead_research.scoring import regate_recommendation

        if count <= 0 or not user_id:
            return []
        want_state = state_from_location(location)

        with self._tx() as cur:
            cur.execute(
                "SELECT d.email, d.dossier_json FROM lead_hunter.dossiers d "
                "WHERE NOT EXISTS ("
                "  SELECT 1 FROM lead_hunter.claimed_dossier_hashes() AS h(claimed) "
                "  WHERE h.claimed = d.email_hash) "
                "  AND (d.potential_score IS NULL OR d.potential_score >= 3.0) "
                + ("  AND d.trade = %s " if trade else "")
                + "ORDER BY d.updated_at ASC LIMIT %s",
                ([trade] if trade else []) + [count * 4 + 25],
            )
            candidates = cur.fetchall()

        served: list[LeadDossier] = []
        for email, dossier_json in candidates:
            if len(served) >= count:
                break
            dossier = LeadDossier.from_dict(json.loads(dossier_json))
            if regate_recommendation(dossier) == "skip":
                continue
            if want_state:
                have_state = state_from_location(dossier.company.location or "")
                if have_state and have_state != want_state:
                    continue
            if not self._claim(email, user_id):
                continue  # lost the race — another claimant took it first
            served.append(dossier)
        return served

    def _claim(self, email: str, user_id: str) -> bool:
        """Stamp one lead as ``user_id``'s, but only while nobody holds it.

        ``INSERT ... SELECT ... WHERE NOT EXISTS`` is a single statement, so a
        concurrent claimant's row makes this one insert nothing: exactly one
        wins. The ownership test runs against the gate rather than the table,
        for the reason the migration gives — and, like :meth:`serve_shared`, it
        asks that gate unwindowed, so the guard is the same predicate as the
        candidature above it. A windowed guard under an unwindowed candidature
        would refuse exactly the leads the candidature had just offered.
        """
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO lead_hunter.dossier_access "
                "(email_hash, tenant_id, user_id) "
                "SELECT d.email_hash, %s, %s FROM lead_hunter.dossiers d "
                "WHERE d.email_hash = %s "
                "  AND NOT EXISTS ("
                "    SELECT 1 FROM lead_hunter.claimed_dossier_hashes() AS h(claimed) "
                "    WHERE h.claimed = d.email_hash) "
                "ON CONFLICT (email_hash, user_id) DO NOTHING",
                (self._tenant_id, user_id, eh),
            )
            won = cur.rowcount > 0
            if won:
                self._bill_lead(cur, eh, user_id)
        return won

    def set_meta(self, email: str, *, folder: str = "",
                 tags: list[str] | None = None) -> bool:
        """Set the bound user's folder + tags. False when they hold no such lead."""
        f, tags_json = self._normalize(folder, tags)
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.dossier_access SET folder = %s, tags = %s "
                "WHERE email_hash = %s AND user_id = %s",
                (f, tags_json, eh, self._user_id),
            )
            return cur.rowcount > 0

    def set_meta_direct(self, email_hash: str, folder: str,
                        tags: list[str] | None) -> None:
        """Row-write for the sweep helpers, for the bound user.

        ``tags=None`` keeps the existing tags (a folder rename); a list replaces
        them (a tag rename or clear).
        """
        if tags is None:
            existing = self.get_meta_hash(email_hash)
            tags = list(existing.tags) if existing else []
        _, tags_json = self._normalize(folder, tags)
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.dossier_access SET folder = %s, tags = %s "
                "WHERE email_hash = %s AND user_id = %s",
                (folder, tags_json, email_hash, self._user_id),
            )

    def get_meta_hash(self, email_hash: str) -> LeadMeta | None:
        """``get_meta`` for a caller that already holds the hash."""
        with self._tx() as cur:
            cur.execute(
                "SELECT coalesce(folder, ''), coalesce(tags, '[]') "
                "FROM lead_hunter.dossier_access "
                "WHERE email_hash = %s AND user_id = %s",
                (email_hash, self._user_id),
            )
            row = cur.fetchone()
        return LeadMeta.from_db(row["folder"], row["tags"]) if row else None

    def set_crm(self, email: str, *, status: str | None = None,
                next_action: str | None = None, note: str = "",
                user_id: str = "", username: str = "") -> dict[str, Any] | None:
        """Update one lead's CRM state and append what actually changed.

        Every real transition appends one ``crm_events`` row; a no-op call writes
        nothing, so the timeline never records a change that did not happen.
        """
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "SELECT crm_status, next_action FROM lead_hunter.dossier_access "
                "WHERE email_hash = %s AND user_id = %s",
                (eh, self._user_id),
            )
            row = cur.fetchone()
            if row is None:
                return None
            old_status, old_action = row["crm_status"] or "", row["next_action"] or ""

            def event(kind: str, detail: str) -> None:
                cur.execute(
                    "INSERT INTO lead_hunter.crm_events "
                    "(tenant_id, email_hash, email, user_id, username, kind, detail) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (self._tenant_id, eh, email, user_id, username, kind, detail),
                )

            if status is not None and status != old_status:
                cur.execute(
                    "UPDATE lead_hunter.dossier_access SET crm_status = %s "
                    "WHERE email_hash = %s AND user_id = %s",
                    (status, eh, self._user_id),
                )
                event("status", f"{old_status or 'researched'} → {status}")
            if next_action is not None and next_action.strip() != old_action:
                na = next_action.strip()
                cur.execute(
                    "UPDATE lead_hunter.dossier_access SET next_action = %s "
                    "WHERE email_hash = %s AND user_id = %s",
                    (na, eh, self._user_id),
                )
                event("next_action", na if na else "(cleared)")
            if note.strip():
                event("note", note.strip())

            cur.execute(
                "SELECT crm_status, next_action FROM lead_hunter.dossier_access "
                "WHERE email_hash = %s AND user_id = %s",
                (eh, self._user_id),
            )
            final = cur.fetchone()
        return {"crm_status": final["crm_status"] or "", "next_action": final["next_action"] or ""}

    def set_hidden(self, email: str, hidden: bool) -> bool:
        """Hide or show one lead for the bound user. The shared row is untouched."""
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.dossier_access SET hidden = %s "
                "WHERE email_hash = %s AND user_id = %s",
                (1 if hidden else 0, eh, self._user_id),
            )
            return cur.rowcount > 0

    def set_hidden_bulk(self, emails: list[str], hidden: bool) -> int:
        hashes = [h for h in (_email_hash(e) for e in dict.fromkeys(emails) if e) if h]
        if not hashes:
            return 0
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.dossier_access SET hidden = %s "
                "WHERE hidden <> %s AND email_hash = ANY(%s) AND user_id = %s",
                (1 if hidden else 0, 1 if hidden else 0, hashes, self._user_id),
            )
            return cur.rowcount

    def set_user_bulk(self, emails: list[str], user_id: str) -> int:
        """Assign or unassign many leads to one account.

        Assignment creates that account's access rows; unassignment deletes
        them. SQLite also moved a ``user_id`` column on the shared row, which
        has no counterpart here -- and should not, since one company editing
        another's ownership is the thing the split removed.
        """
        hashes = [h for h in (_email_hash(e) for e in dict.fromkeys(emails) if e) if h]
        if not hashes:
            return 0
        with self._tx() as cur:
            if user_id:
                cur.execute(
                    "INSERT INTO lead_hunter.dossier_access "
                    "(email_hash, tenant_id, user_id) "
                    "SELECT d.email_hash, %s, %s FROM lead_hunter.dossiers d "
                    "WHERE d.email_hash = ANY(%s) "
                    "ON CONFLICT (email_hash, user_id) DO NOTHING",
                    (self._tenant_id, user_id, hashes),
                )
            else:
                cur.execute(
                    "DELETE FROM lead_hunter.dossier_access WHERE email_hash = ANY(%s)",
                    (hashes,),
                )
            return cur.rowcount

    def set_filter_columns(self, email_hash: str, recommendation: str,
                           potential_score: float, bound: bool) -> None:
        """Heal one row's persisted verdict. The verdict is research output, so
        it belongs on the shared row rather than on anyone's access row."""
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.dossiers SET recommendation = %s, "
                "potential_score = %s, bound = %s WHERE email_hash = %s",
                (recommendation, float(potential_score),
                 1 if bound else 0, email_hash),
            )

    def delete(self, email: str, *, reason: str = "manual", user_id: str = "",
               username: str = "", is_admin: bool = False) -> bool:
        """Drop this company's claim on a lead and file the delete.

        Deliberately NOT a delete of the shared row: the research is inventory
        every company serves from, and one company's "not our client" is not a
        reason to destroy it for the others. The ``(tenant_id, email)`` key on
        ``deleted_leads`` is what makes each company's delete and restore its own
        decision -- which is the defect revision ``a7c5e91d4b28`` removes.

        Deleting the access row instead of the dossier is also what keeps the
        suppression honest: the email stops being served to this company, and
        stays available to everyone else.
        """
        eh = _email_hash(email)
        owner = user_id or self._user_id
        with self._tx() as cur:
            cur.execute(
                "SELECT dossier_json FROM lead_hunter.dossiers WHERE email_hash = %s",
                (eh,),
            )
            row = cur.fetchone()
            payload = row["dossier_json"] if row else ""

            if owner:
                cur.execute(
                    "DELETE FROM lead_hunter.dossier_access "
                    "WHERE email_hash = %s AND user_id = %s",
                    (eh, owner),
                )
            else:
                cur.execute(
                    "DELETE FROM lead_hunter.dossier_access WHERE email_hash = %s",
                    (eh,),
                )
            removed = cur.rowcount > 0
            if not removed:
                return False

            # The CRM timeline goes with the claim -- a restored lead honestly
            # restarts at 'researched'. Tenant-scoped by policy.
            cur.execute(
                "DELETE FROM lead_hunter.crm_events WHERE email_hash = %s", (eh,)
            )
            cur.execute(
                "INSERT INTO lead_hunter.deleted_leads "
                "(tenant_id, email, reason, user_id, username, dossier_json, "
                " admin_decision) VALUES (%s, %s, %s, %s, %s, %s, '') "
                "ON CONFLICT (tenant_id, email) DO UPDATE SET "
                "  deleted_at = now(), reason = EXCLUDED.reason, "
                "  user_id = EXCLUDED.user_id, username = EXCLUDED.username, "
                "  dossier_json = EXCLUDED.dossier_json, admin_decision = ''",
                (self._tenant_id, email, reason or "manual", user_id, username,
                 payload),
            )
        return True

    def confirm_deleted(self, email: str) -> dict[str, str] | None:
        """The admin's CONFIRM answer. Marks the row; returns None if unknown."""
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.deleted_leads SET admin_decision = 'confirmed' "
                "WHERE email = %s",
                (email,),
            )
            if cur.rowcount == 0:
                return None
        return {"email": email, "admin_decision": "confirmed"}

    def restore_deleted(self, email: str) -> dict[str, str] | None:
        """The admin's RESTORE answer: bring a wrongly-deleted lead back.

        Restores the stashed dossier for the account that deleted it. This does
        not need the identity-learning rollback SQLite performs: that store has
        not been ported, and calling it here would write to a different database
        from inside this transaction.
        """
        with self._tx() as cur:
            cur.execute(
                "SELECT dossier_json, user_id FROM lead_hunter.deleted_leads "
                "WHERE email = %s",
                (email,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            payload = row["dossier_json"]
            owner_id = row["user_id"]
            cur.execute(
                "UPDATE lead_hunter.deleted_leads SET admin_decision = 'restored' "
                "WHERE email = %s",
                (email,),
            )
        if not payload:
            # Pre-snapshot delete: nothing to re-save, but the suppression is
            # lifted and the lead may be discovered fresh.
            return {"email": email, "admin_decision": "restored",
                    "restored_dossier": "no"}
        self.save(LeadDossier.from_dict(json.loads(payload)), user_id=owner_id or "")
        return {"email": email, "admin_decision": "restored",
                "restored_dossier": "yes"}

    # -- folders catalog ------------------------------------------------

    def create_folder(self, name: str, user_id: str = "") -> bool:
        name = (name or "").strip()
        if not name:
            return False
        with self._tx() as cur:
            cur.execute(
                "INSERT INTO lead_hunter.folders (tenant_id, user_id, name) "
                "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (self._tenant_id, user_id or self._user_id, name),
            )
            return cur.rowcount == 1

    def _backfill_folders(self, cur) -> None:
        """Self-heal the catalog with folder names no account has catalogued yet.

        SQLite runs this on every ``list_folders`` so a folder that only exists
        as a value on leads -- pre-catalog legacy data, or a rename that moved
        them -- becomes a clickable group. Same rule here, with one difference
        that the split forces and the parity gate found.

        **A name the catalog already knows is left alone.** SQLite filed a healed
        name under the DOSSIER's owner (``SELECT DISTINCT user_id, folder FROM
        dossiers``), and that column no longer exists here: two accounts hold the
        same dossier through two access rows, and nothing on either row says
        which of them was the one SQLite would have named. Re-filing a known name
        from *every* holder puts the same chip on the admin's screen twice, and
        re-filing it from the account this store's tenant-wide read happens to
        pick (§2.1, earliest ``served_at`` then lowest ``user_id``) files it under
        an arbitrary one of them -- so the second owner sees a folder chip the
        engine it replaced never gave them.

        The rows that matter are therefore written where the ownership is still
        readable: ``scripts/migrate_lead_domain.py`` copies SQLite's own healed
        catalog, attributed to ``dossiers.user_id``. What is left for this call is
        the genuinely new name -- and for that, one row per account holding a lead
        in it is SQLite's rule read through the split.
        """
        cur.execute(
            "INSERT INTO lead_hunter.folders (tenant_id, user_id, name) "
            "SELECT DISTINCT %s, a.user_id, a.folder "
            "FROM lead_hunter.dossier_access a "
            "WHERE a.folder <> '' AND NOT EXISTS ("
            "  SELECT 1 FROM lead_hunter.folders f WHERE f.name = a.folder"
            ") "
            "ON CONFLICT DO NOTHING",
            (self._tenant_id,),
        )

    def rename_folder(self, old: str, new: str, user_id: str = "",
                      is_admin: bool = False, include_legacy: bool = False) -> int:
        """Rename a folder across the caller's leads and the catalog."""
        old, new = (old or "").strip(), (new or "").strip()
        if not old or old == new:
            return 0
        user_id = user_id or self._user_id
        affected = [
            eh for eh, meta in self.all_meta(
                user_id=user_id, is_admin=is_admin, include_legacy=include_legacy
            ).items() if meta.folder == old
        ]
        for eh in affected:
            self.set_meta_direct(eh, new, None)
        self._swap_catalog(old, new, user_id, is_admin, include_legacy)
        return len(affected)

    def clear_folder(self, value: str, user_id: str = "", is_admin: bool = False,
                     include_legacy: bool = False) -> int:
        """Release a folder's leads and drop the group."""
        value = (value or "").strip()
        if not value:
            return 0
        user_id = user_id or self._user_id
        affected = [
            eh for eh, meta in self.all_meta(
                user_id=user_id, is_admin=is_admin, include_legacy=include_legacy
            ).items() if meta.folder == value
        ]
        for eh in affected:
            self.set_meta_direct(eh, "", None)
        self._swap_catalog(value, None, user_id, is_admin, include_legacy)
        return len(affected)

    def _swap_catalog(self, old: str, new: str | None, user_id: str,
                      is_admin: bool, include_legacy: bool) -> None:
        """Move or drop a catalog name, scoped to the caller's own rows.

        Another account's same-named folder is theirs and stays -- the rule the
        SQLite version states for its own per-owner catalog.
        """
        with self._tx() as cur:
            if is_admin:
                cur.execute(
                    "DELETE FROM lead_hunter.folders WHERE name = %s", (old,)
                )
                if new:
                    cur.execute(
                        "INSERT INTO lead_hunter.folders (tenant_id, user_id, name) "
                        "VALUES (%s, '', %s) ON CONFLICT DO NOTHING",
                        (self._tenant_id, new),
                    )
                return
            owners = [user_id] + ([""] if include_legacy else [])
            cur.execute(
                "DELETE FROM lead_hunter.folders "
                "WHERE name = %s AND user_id = ANY(%s)",
                (old, owners),
            )
            if new:
                for owner in owners:
                    cur.execute(
                        "INSERT INTO lead_hunter.folders (tenant_id, user_id, name) "
                        "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        (self._tenant_id, owner, new),
                    )

    def rename_tag(self, old: str, new: str, user_id: str = "",
                   is_admin: bool = False, include_legacy: bool = False) -> int:
        old, new = (old or "").strip(), (new or "").strip()
        if not old or old == new:
            return 0
        affected = 0
        for eh, meta in self.all_meta(
            user_id=user_id or self._user_id, is_admin=is_admin,
            include_legacy=include_legacy,
        ).items():
            if old in meta.tags:
                self.set_meta_direct(
                    eh, meta.folder, [new if t == old else t for t in meta.tags]
                )
                affected += 1
        return affected

    def clear_tag(self, value: str, user_id: str = "", is_admin: bool = False,
                  include_legacy: bool = False) -> int:
        value = (value or "").strip()
        if not value:
            return 0
        affected = 0
        for eh, meta in self.all_meta(
            user_id=user_id or self._user_id, is_admin=is_admin,
            include_legacy=include_legacy,
        ).items():
            if value in meta.tags:
                self.set_meta_direct(
                    eh, meta.folder, [t for t in meta.tags if t != value]
                )
                affected += 1
        return affected

    def clean_dead_domain_dossiers(self) -> int:
        """Release this company's claims on dossiers whose domain is dead.

        SQLite deletes the dossier row. That is wrong here: the row is shared
        inventory, and a dead domain is dead for one company's purposes, not a
        licence to destroy another's research. The claim goes; the row stays.
        """
        removed = 0
        for dossier in self.list_all():
            if is_dead_domain_dossier(dossier) and self.delete(dossier.email):
                removed += 1
        return removed

    @staticmethod
    def _normalize(folder: str, tags: list[str]) -> tuple[str, str]:
        """Trim the folder, dedupe and trim the tags, keep their order."""
        return LeadResearchStore._normalize(folder, tags)


class PostgresPendingLeadsStore:
    """The discovery queue on PostgreSQL, scoped to one tenant's view.

    The twin of :class:`app.lead_research.service.PendingLeadsStore`.
    ``pending_leads`` is the one *mixed* table (``a7c5e91d4b28``): public
    inventory (``tenant_id IS NULL``) and a tenant's own intake share one
    queue, and its row-level-security policy answers a tenant-bound
    connection with "the public pool plus this tenant's rows" — so no
    statement here carries a ``tenant_id`` predicate; the wall does the
    scoping.

    **The queue itself stays the shared platform pool.** SQLite had one
    deployment-wide cache, and a cached surplus is undiscovered — no claim,
    no paid research on it — so sharing it is the credit-saver the product
    already sells (cross-user sharing). A tenant's run therefore *writes*
    public rows (``tenant_id IS NULL``), exactly the way the SQLite twin
    wrote the one global table: its surplus serves every tenant's next run,
    and its ``dead``/``gated``/cooldown marks advance the whole pool's
    window, one fact about the address rather than one fact per company.
    What the tenant *reads* is bounded to its own view: public pool plus
    this tenant's private intake rows (the phone enricher's claims), never
    another tenant's.

    The table already exists (the migration created it with every column the
    SQLite store adds lazily), so there is no ``_init_db`` — unlike the SQLite
    store, nothing is created here, only read and written.
    """

    def __init__(self, tenant_id: str) -> None:
        self._tenant_id = tenant_id

    # -- connection -------------------------------------------------------

    def _connect(self):
        if store_backend("lead_research") != BACKEND_POSTGRES:
            raise RuntimeError("lead_research PostgreSQL backend is not selected")
        return open_connection("lead_research", "")

    @contextmanager
    def _tx(self) -> Iterator[Any]:
        """A cursor carrying this store's tenant.

        ``pending_leads`` is the mixed table, so the scope a tenant-bound
        connection sees is "public rows plus this tenant's rows" — the policy
        already spells that out and every statement below inherits it without
        repeating a tenant predicate.
        """
        conn = self._connect()
        try:
            with tenant_transaction(conn, self._tenant_id) as cur:
                yield cur
        finally:
            conn.close()

    # -- record shape -----------------------------------------------------

    #: The eight columns the queue's readers hand back, in the order every
    #: SELECT below projects them — named once so a reader and a projection
    #: cannot drift apart.
    _PENDING_COLS = "email, domain, company, person, source_url, location, dork, trade"

    @classmethod
    def _row_to_pending(cls, r) -> dict[str, Any]:
        """Row -> the record the SQLite queue returns (its 8-key shape)."""
        return {
            "email": r["email"], "domain": r["domain"], "company": r["company"], "person": r["person"],
            "source_url": r["source_url"], "location": r["location"], "dork": r["dork"], "trade": r["trade"],
        }

    @staticmethod
    def _hashes(emails: list[str]) -> list[str]:
        """Deduped email hashes, blanks dropped — the ``ANY`` argument for the
        per-email mutations, so a repeated email is not double-counted."""
        return [_email_hash(e) for e in dict.fromkeys(emails) if e]

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def get(self, email: str) -> dict | None:
        eh = _email_hash(email)
        with self._tx() as cur:
            cur.execute(
                f"SELECT {self._PENDING_COLS} FROM lead_hunter.pending_leads "
                "WHERE email_hash = %s",
                (eh,),
            )
            row = cur.fetchone()
        return self._row_to_pending(row) if row else None

    def count(self) -> int:
        """How many rows this connection may see: the public pool plus this
        tenant's own intake — never another tenant's rows."""
        with self._tx() as cur:
            cur.execute("SELECT COUNT(*) FROM lead_hunter.pending_leads")
            return cur.fetchone()["count"]

    def dead_emails(self) -> set[str]:
        with self._tx() as cur:
            cur.execute("SELECT email FROM lead_hunter.pending_leads WHERE dead = 1")
            rows = cur.fetchall()
        return {r["email"] for r in rows}

    def cooling_emails(self, cooldown_seconds: int = 0) -> set[str]:
        """Emails inside the re-enrichment cooldown window (the FRESH-discovery
        filter and the queue serve both read this)."""
        if not cooldown_seconds or cooldown_seconds <= 0:
            return set()
        with self._tx() as cur:
            cur.execute(
                "SELECT email FROM lead_hunter.pending_leads "
                "WHERE attempted_at IS NOT NULL "
                "AND attempted_at > now() - (%s::interval)",
                (f"{int(cooldown_seconds)} seconds",),
            )
            rows = cur.fetchall()
        return {r["email"] for r in rows}

    # ------------------------------------------------------------------
    # The queue
    # ------------------------------------------------------------------

    def add(self, leads: list[dict]) -> int:
        """Upsert a batch of lead dicts into the queue; return the count added.

        The same three gates the SQLite twin runs (free-mail, not-a-contact,
        not-our-client) so the two engines cannot disagree about what occupies
        a queue slot. A new row is public: tenant_id is left un-stamped, so the
        cache a tenant's run caches for the next run lands in the shared
        discovery pool this class's docstring spells out. The phone enricher's
        claim fills the private half of the mixed table; the discovery cache a
        run caches is a platform fact, and the SQLite twin wrote that cache to
        one global table, not one per company. On a conflict the existing row
        keeps its own state and only location advances.
        """
        from app.email.email_cleaner import is_acceptable_email, is_free_mail_domain
        from app.company_profile import get_profile

        added = 0
        with self._tx() as cur:
            for lead in leads:
                email = (lead.get("email") or "").strip()
                if "@" not in email:
                    continue
                if is_free_mail_domain(email):
                    continue
                if not is_acceptable_email(email):
                    continue
                if get_profile().lead_is_non_client(
                    company=lead.get("company", ""),
                    domain=lead.get("domain", ""),
                    source_url=lead.get("source_url", ""),
                ):
                    continue
                cur.execute(
                    "INSERT INTO lead_hunter.pending_leads "
                    "(email_hash, email, domain, company, person, "
                    " source_url, location, dork, trade) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (email_hash) DO UPDATE SET "
                    "location = excluded.location",
                    (_email_hash(email), email,
                     lead.get("domain", ""), lead.get("company", ""),
                     lead.get("person", ""), lead.get("source_url", ""),
                     lead.get("location", ""),
                     lead.get("dork", "") or lead.get("_discovery_dork", ""),
                     lead.get("trade", "")),
                )
                added += 1
        return added

    def take(
        self, count: int, location: str = "", *, cooldown_seconds: int = 0,
        trade: str = "",
    ) -> list[dict]:
        """Up to ``count`` pending leads (oldest first), the SQLite twin's same
        filters. The vertical gate is applied at serve time, and a rejected row
        is marked ``gated`` so the ``created_at`` window advances past it — a
        gated row must not hold the head of the queue forever (Galti #3).
        """
        from app.company_profile import get_profile

        sql = (
            f"SELECT {self._PENDING_COLS} FROM lead_hunter.pending_leads "
            "WHERE dead = 0 AND gated = 0"
        )
        args: list[Any] = []
        if location:
            sql += " AND location = %s"
            args.append(location)
        if trade:
            sql += " AND trade = %s"
            args.append(trade)
        if cooldown_seconds and cooldown_seconds > 0:
            sql += " AND (attempted_at IS NULL OR attempted_at <= now() - (%s::interval))"
            args.append(f"{int(cooldown_seconds)} seconds")
        sql += " ORDER BY created_at ASC LIMIT %s"
        args.append(count)

        with self._tx() as cur:
            cur.execute(sql, args)
            rows = cur.fetchall()

        gated_emails: list[str] = []
        served: list[dict] = []
        for r in rows:
            if get_profile().lead_is_non_client(
                company=r["company"], domain=r["domain"], source_url=r["source_url"]
            ):
                gated_emails.append(r["email"])
                continue
            served.append(self._row_to_pending(r))
        if gated_emails:
            # Persist the advance so the next take() window starts after these
            # rows instead of re-returning the same gated head forever.
            with self._tx() as cur:
                cur.execute(
                    "UPDATE lead_hunter.pending_leads SET gated = 1 "
                    "WHERE email = ANY(%s)",
                    (gated_emails,),
                )
        return served

    def mark_attempt(self, emails: list[str]) -> int:
        """Record a failed research attempt so :meth:`take` cools the leads
        down. Returns how many rows were recorded (0 when none was queued)."""
        hashes = self._hashes(emails)
        if not hashes:
            return 0
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.pending_leads SET attempted_at = now(), "
                "attempt_count = attempt_count + 1 WHERE email_hash = ANY(%s)",
                (hashes,),
            )
            return cur.rowcount

    def mark_dead(self, emails: list[str]) -> int:
        """Flag confirmed dead-domain emails so they are never served again.
        The row is kept (a future re-probe can clear it); ``take`` filters
        ``dead = 0``."""
        hashes = self._hashes(emails)
        if not hashes:
            return 0
        with self._tx() as cur:
            cur.execute(
                "UPDATE lead_hunter.pending_leads SET dead = 1 "
                "WHERE email_hash = ANY(%s)",
                (hashes,),
            )
            return cur.rowcount

    def remove(self, emails: list[str]) -> int:
        """Remove researched emails from the queue; return the count removed."""
        hashes = self._hashes(emails)
        if not hashes:
            return 0
        with self._tx() as cur:
            cur.execute(
                "DELETE FROM lead_hunter.pending_leads WHERE email_hash = ANY(%s)",
                (hashes,),
            )
            return cur.rowcount

    def sweep_known_dead(
        self,
        *,
        dossier_store: Any | None = None,
        domain_delivers: Any | None = None,
    ) -> dict[str, int]:
        """One-pass pre-screen of the queue — the same cheap gates the SQLite
        twin applies (see :meth:`PendingLeadsStore.sweep_known_dead` for the
        bucket semantics). Only the live-row read is SQL here; the two
        mutations reuse this store's own :meth:`remove` and :meth:`mark_dead`,
        so the engines cannot diverge on what a sweep does.
        """
        from app.email.email_cleaner import is_free_mail_domain
        from app.lead_research.company_research import domain_delivers_email

        if domain_delivers is None:
            domain_delivers = domain_delivers_email

        with self._tx() as cur:
            cur.execute(
                "SELECT email FROM lead_hunter.pending_leads WHERE dead = 0"
            )
            rows = cur.fetchall()

        stats = {"total": len(rows), "kept": 0, "free_mail": 0,
                 "dead_domain": 0, "already_researched": 0}
        to_flag: list[str] = []
        to_remove: list[str] = []
        for (email,) in rows:
            email_domain = (
                (email or "").rsplit("@", 1)[-1].strip().lower()
                if "@" in (email or "") else ""
            )
            if dossier_store is not None and dossier_store.get(email) is not None:
                to_remove.append(email)
                stats["already_researched"] += 1
            elif not email_domain or is_free_mail_domain(email_domain):
                to_flag.append(email)
                stats["free_mail"] += 1
            elif not domain_delivers(email_domain):
                to_flag.append(email)
                stats["dead_domain"] += 1
            else:
                stats["kept"] += 1
        if to_remove:
            self.remove(to_remove)
        if to_flag:
            self.mark_dead(to_flag)
        return stats


def _stamp(value: Any) -> str:
    """A timestamp as the ``YYYY-MM-DDTHH:MM:SS`` string SQLite returns.

    SQLite hands back text and PostgreSQL hands back ``datetime``; the callers
    slice the first 19 characters (`[:19]`) because that is what the frontend
    renders. Converting here keeps that slicing correct instead of silently
    producing a different format on one engine.
    """
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)

