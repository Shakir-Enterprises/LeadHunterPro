"""Admin read projections for the phone vertical (PostgreSQL twin).

These functions mirror the SQLite paths in admin.py but bound to a tenant's
PostgreSQL phone store. The admin panel's phone routes call through here when
LEADHUNTER_STORE_BACKEND includes phone_leads:postgres.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.phones.postgres_claims import PostgresPhoneClaims
from app.auth.models import User
from app.auth.dependencies import _user_store


def pg_admin_phone_claims_report(tenant_id: str) -> dict[str, Any]:
    """Admin report — per user: held claims, visible vs hidden.

    Mirrors the SQLite path in admin.py phone_claims_report but reads from
    the tenant's PostgreSQL store via PostgresPhoneClaims.
    """
    phone_store = PostgresPhoneClaims()
    rows = phone_store.claim_visibility_by_user(tenant_id=tenant_id)

    umap: dict[str, str] = {}
    try:
        for u in _user_store().list_all():
            umap[u.id] = u.username
    except Exception:  # pragma: no cover — usernames are best-effort
        pass

    out_rows = [
        {
            "user_id": r["user_id"],
            "username": umap.get(r["user_id"], ""),
            "total": r["total"],
            "visible": r["visible"],
            "hidden": r["hidden"],
            "first_claimed": r["first_claimed"],
            "last_claimed": r["last_claimed"],
        }
        for r in rows
    ]
    return {
        "total_claims": sum(r["total"] for r in rows),
        "total_hidden": sum(r["hidden"] for r in rows),
        "by_user": out_rows,
    }


def pg_admin_wrong_archive(tenant_id: str) -> list[dict[str, Any]]:
    """Admin view of suppressed wrong numbers for a tenant."""
    phone_store = PostgresPhoneClaims()
    return phone_store.list_wrong_archive(tenant_id=tenant_id)


def pg_admin_recover_wrong_number(archive_id: int, tenant_id: str) -> bool:
    """Admin-only: restore archived wrong number to the shared pool."""
    phone_store = PostgresPhoneClaims()
    return phone_store.recover_wrong_number(archive_id, tenant_id=tenant_id)


def pg_admin_user_phone_limit(user_id: str, tenant_id: str) -> tuple[int, int]:
    """Get a user's phone daily limit and usage for admin display."""
    phone_store = PostgresPhoneClaims()
    return (
        phone_store.daily_limit(user_id, tenant_id),
        phone_store.daily_usage(user_id, tenant_id),
    )


def pg_admin_set_user_phone_limit(user_id: str, limit: int, tenant_id: str) -> tuple[int, int]:
    """Admin override of a user's daily phone-claim allowance."""
    phone_store = PostgresPhoneClaims()
    phone_store.set_daily_limit(user_id, limit, tenant_id)
    return (
        phone_store.daily_limit(user_id, tenant_id),
        phone_store.daily_usage(user_id, tenant_id),
    )