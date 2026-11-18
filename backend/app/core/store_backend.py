"""Which engine answers for a store, and how a connection to it is opened.

Every store under ``app/`` opens its own SQLite file: the module that owns the
store works out a path -- usually through
:func:`app.core.db_paths.operational_db_path` -- and hands that path to
``sqlite3.connect``. Forty-five call sites do this across ``app/``, of which
twenty-three go through ``operational_db_path``; the rest hardcode their file.

PostgreSQL has no path. So "which database answers here" cannot be a helper that
returns a path; it has to be answered one level up, where the connection is
made. This module is that level.

What this module is not
-----------------------
It does not translate SQL. A store whose statements are still written in
SQLite's dialect will not run on PostgreSQL because the selector points there --
it will fail loudly, which is the behaviour that is wanted. Porting a store's
statements is a separate, per-store step. The selector exists *first* so that
each port can be proved on both engines rather than only on the one it is
leaving. See ``docs/architecture/store_migration_design.md`` sections 4 (D1) and
6.1.

Selection
---------
``LEADHUNTER_STORE_BACKEND`` picks the engine:

* unset, or ``sqlite`` -- every store keeps its SQLite file. This is the
  default, and the only value any machine runs today.
* ``postgres`` -- every store goes to PostgreSQL.
* ``users:postgres,phone_leads:postgres`` -- per store, with anything not named
  staying on SQLite. That is what a migration in progress looks like: the ported
  domain moves, the rest stays where it is.

An unknown store name, or an unknown backend, raises rather than falling back. A
misspelled store name that quietly kept SQLite would be indistinguishable from a
port that had not happened yet, and that is precisely the failure this whole
exercise exists to prevent.

Credentials are separate on purpose
-----------------------------------
``LEADHUNTER_STORE_DSN`` is the *runtime* connection string, and it is
deliberately not ``DATABASE_URL``. ``DATABASE_URL`` is alembic's: it owns the
schema, so it is a superuser or the schema owner. The application must not
connect as either -- row level security does not bind a superuser, and it does
not bind a table's owner either. An app running as ``DATABASE_URL`` would have
every policy in the schema evaluate to "allow" while still looking correct in
review. ``DATABASE_URL`` is read as a fallback so a developer machine works with
one entry in ``.env``, but a real deployment sets ``LEADHUNTER_STORE_DSN`` to
the unprivileged runtime role (``leadhunter_app``); ``scripts/verify_rls.py``
proves that role is the one the boundary holds against.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from app.core.db_paths import operational_db_path

BACKEND_SQLITE = "sqlite"
BACKEND_POSTGRES = "postgres"

#: The engines this seam knows how to open.
BACKENDS = frozenset({BACKEND_SQLITE, BACKEND_POSTGRES})

#: Every store that owns a database today, named after its file. The set is
#: closed on purpose -- ``store_backend`` is asked about a name, and a name it
#: does not recognise is a typo, not a new store. Adding a store means adding it
#: here, which is a small price for making every misspelling fail loudly.
STORES = frozenset({
    "campaigns",
    "email_accounts",
    "email_outcomes",
    "harvester",
    "lead_research",
    "linkedin_leads",
    "phone_leads",
    "research_evidence",
    "search_cache",
    "source_scout",
    "users",
})

SELECTION_ENV = "LEADHUNTER_STORE_BACKEND"
DSN_ENV = "LEADHUNTER_STORE_DSN"

#: The key ``_selection()`` uses when one backend is named for every store.
_ALL = "*"


def _known(store: str) -> str:
    """Return ``store``, or raise. The one place the name set is enforced."""
    if store not in STORES:
        raise RuntimeError(
            f"unknown store {store!r}; known stores: {sorted(STORES)}"
        )
    return store


def _selection() -> dict[str, str]:
    """Parse ``LEADHUNTER_STORE_BACKEND`` into a ``{store or '*': backend}`` map.

    Read on every call rather than cached at import: a test, or an operator
    changing the value before a restart, must not have to defeat a module-level
    constant to be heard. The parse is a few string operations against a value
    that is almost always empty, so there is nothing worth caching.
    """
    raw = os.environ.get(SELECTION_ENV, "").strip()
    if not raw:
        return {}
    if raw.lower() in BACKENDS:
        return {_ALL: raw.lower()}

    chosen: dict[str, str] = {}
    for part in raw.split(","):
        entry = part.strip()
        if not entry:
            continue
        name, separator, backend = entry.partition(":")
        # The name is lowercased here, at the configuration boundary, and only
        # here. An operator writing `Users:postgres` in a .env has made no
        # mistake worth failing a boot over. The *argument* to store_backend()
        # is not treated this way: it comes from code, where a case mismatch is
        # a real bug and should raise.
        name, backend = name.strip().lower(), backend.strip().lower()
        if not separator or not name or not backend:
            raise RuntimeError(
                f"{SELECTION_ENV} entry {entry!r} is neither one of "
                f"{sorted(BACKENDS)} nor a 'store:backend' pair"
            )
        _known(name)
        if backend not in BACKENDS:
            raise RuntimeError(
                f"{SELECTION_ENV} gives {name!r} the unknown backend {backend!r}; "
                f"expected one of {sorted(BACKENDS)}"
            )
        chosen[name] = backend
    return chosen


def store_backend(store: str) -> str:
    """Which engine serves ``store`` -- SQLite unless the environment says otherwise."""
    chosen = _selection()
    return chosen.get(_known(store), chosen.get(_ALL, BACKEND_SQLITE))


def sqlite_path(store: str, legacy_path: str) -> str:
    """Where ``store`` lives on SQLite.

    Validates the store name, then defers to :func:`operational_db_path`, so a
    caller that goes through here keeps the unified-database behaviour it had
    when it called that helper directly.
    """
    _known(store)
    return operational_db_path(legacy_path)


def _without_driver(dsn: str) -> str:
    """Drop SQLAlchemy's ``+driver`` suffix from a URL scheme.

    ``DATABASE_URL`` is written for alembic, so it reads
    ``postgresql+psycopg2://``. psycopg2 does not understand the suffix, and
    stripping it here keeps that piece of trivia out of every caller.
    """
    scheme, separator, rest = dsn.partition("://")
    if not separator:
        return dsn
    return f"{scheme.split('+', 1)[0]}://{rest}"


def postgres_dsn() -> str:
    """The PostgreSQL connection string, in the form psycopg2 accepts.

    ``LEADHUNTER_STORE_DSN`` wins when set -- that is the deployment's runtime
    role. ``DATABASE_URL`` is the fallback so a developer machine needs only the
    entry it already has.
    """
    raw = os.environ.get(DSN_ENV, "").strip()
    if not raw:
        raw = os.environ.get("DATABASE_URL", "").strip()
    if not raw:
        # Imported here, not at module scope: this module is imported by store
        # code, and reading the settings object at import time would drag the
        # whole .env load into any import of a store.
        from app.core.config import settings

        raw = (settings.DATABASE_URL or "").strip()
    if not raw:
        raise RuntimeError(f"no PostgreSQL DSN: set {DSN_ENV} or DATABASE_URL")
    return _without_driver(raw)


def connection_backend(conn: Any) -> str:
    """Which engine ``conn`` speaks, by inspecting the connection itself.

    The counterpart of :func:`store_backend`, which answers from the environment.
    A helper that has to behave differently per engine -- ``tenant_transaction``
    is the first -- is handed a connection it did not open, and asking the
    environment again would be wrong the moment two stores on different engines
    are open at once, which is exactly what a migration in progress looks like.

    Anything that is neither a SQLite nor a psycopg2 connection raises. Guessing
    a default here would mean running PostgreSQL-specific statements against an
    engine that does not have them, or the reverse, and both fail somewhere far
    from the cause.
    """
    if isinstance(conn, sqlite3.Connection):
        return BACKEND_SQLITE
    if type(conn).__module__.split(".", 1)[0] == "psycopg2":
        return BACKEND_POSTGRES
    raise RuntimeError(
        f"unrecognised connection of type {type(conn).__module__}."
        f"{type(conn).__qualname__}; expected a sqlite3 or psycopg2 connection"
    )


def open_connection(store: str, legacy_path: str) -> Any:
    """Open a connection to whichever engine serves ``store``.

    The call site keeps the same shape on both engines, and that is the point of
    the whole module: porting a store becomes a change of selector value rather
    than a rewrite of how its connection is obtained. ``legacy_path`` is the
    path the caller used to hand to ``sqlite3.connect``; PostgreSQL ignores it.

    A PostgreSQL connection comes back with **no tenant context set**, so row
    level security answers it as a stranger and every tenant-private table reads
    as empty. That is deliberate, and it is the safe direction to fail in.
    Tenant context is transaction-local -- ``SET LOCAL``, or the parameterised
    ``set_config(..., true)`` that ``scripts/verify_rls.py`` uses -- and belongs
    to whatever opens the transaction, never to the connection. Setting it at
    the session level here would survive the commit and leak into the next
    borrower of a pooled connection.
    """
    backend = store_backend(store)
    if backend == BACKEND_SQLITE:
        return sqlite3.connect(sqlite_path(store, legacy_path))
    if backend == BACKEND_POSTGRES:
        import psycopg2
        import psycopg2.extras

        return psycopg2.connect(postgres_dsn(), cursor_factory=psycopg2.extras.RealDictCursor)
    # BACKENDS is closed and store_backend only ever returns a member of it, so
    # this is unreachable. It is here so that widening BACKENDS without widening
    # this function is an error at the first call rather than a silent no-op.
    raise RuntimeError(f"no connection implementation for backend {backend!r}")
