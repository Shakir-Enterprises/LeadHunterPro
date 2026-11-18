"""PostgreSQL twin of :class:`EmailAccountStore` (app/email_accounts/store.py).

This adapter implements the same surface methods the SQLite store exposes:
``connect``, ``update_tokens``, ``mark_status``, ``list_for_user``,
``get_credentials``, ``delete``, plus the nonce helpers. The schema is:

* ``email_accounts`` — tenant-private, one row per (tenant, user, provider, email).
  ``UNIQUE (tenant_id, user_id, provider, email)``.
* ``email_oauth_pending`` — tenant-private nonces for the OAuth callback round-trip.

All methods take an explicit ``tenant_id`` (the seam passes it per request);
a call without a tenant under multi-tenancy raises the seam's
``NoTenantContext`` rather than falling back.
"""

from __future__ import annotations

from contextlib import closing
from typing import Any
import hashlib
import time

from app.core.store_backend import BACKEND_POSTGRES, open_connection, store_backend
from app.core.tenant_transaction import tenant_transaction
from app.email_accounts.crypto import decrypt_text, encrypt_text


def _required_tenant(tenant_id: str | None) -> str:
    if not tenant_id or not tenant_id.strip():
        raise ValueError("tenant_id is required for PostgreSQL email accounts store")
    return tenant_id


class PostgresEmailAccountStore:
    """Runtime-role access to the email_accounts domain on PostgreSQL."""

    def _connect(self):
        if store_backend("email_accounts") != BACKEND_POSTGRES:
            raise RuntimeError("email_accounts PostgreSQL backend is not selected")
        conn = open_connection("email_accounts", "")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_user")
                role = cur.fetchone()["current_user"]
            conn.rollback()
            if role != "leadhunter_app":
                raise RuntimeError("Email accounts PostgreSQL store requires the leadhunter_app runtime role")
            return conn
        except BaseException:
            conn.close()
            raise

    # -- Nonce helpers (OAuth round-trip) --------------------------------------

    def reserve_oauth_nonce(
        self, user_id: str, tenant_id: str, nonce: str, expiry: int,
    ) -> None:
        """Persist a short-lived nonce so a callback can succeed only once."""
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute(
                    """
                    INSERT INTO lead_hunter.email_oauth_pending
                    (nonce_hash, user_id, tenant_id, expires_at)
                    VALUES (%s, %s, %s, to_timestamp(%s))
                    ON CONFLICT (tenant_id, nonce_hash) DO NOTHING
                    """,
                    (hashlib.sha256(nonce.encode()).hexdigest(), user_id, tenant_id, expiry),
                )
        finally:
            conn.close()

    def consume_oauth_nonce(
        self, user_id: str, tenant_id: str, nonce: str,
    ) -> bool:
        """Atomically remove a valid pending callback; a replay returns False."""
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                cur.execute("BEGIN")
                try:
                    cur.execute(
                        """
                        DELETE FROM lead_hunter.email_oauth_pending
                        WHERE nonce_hash = %s
                          AND user_id = %s
                          AND tenant_id = %s
                          AND expires_at >= now()
                        """,
                        (hashlib.sha256(nonce.encode()).hexdigest(), user_id, tenant_id),
                    )
                    return cur.rowcount == 1
                finally:
                    cur.execute("COMMIT")
        finally:
            conn.close()

    # -- Connect / refresh -----------------------------------------------------

    def connect(
        self,
        user_id: str,
        email: str,
        *,
        display_name: str = "",
        access_token: str = "",
        refresh_token: str = "",
        token_expires_at: str = "",
        scopes: str = "",
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """Upsert one connected account. Returns the stored row WITHOUT tokens."""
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
                    raise PermissionError("active email user is not in tenant")

                cur.execute(
                    """
                    INSERT INTO lead_hunter.email_accounts
                        (user_id, provider, email, display_name, access_token,
                         refresh_token, token_expires_at, status, scopes, tenant_id)
                    VALUES (%s, 'google', %s, %s, %s, %s,
                            NULLIF(%s, '')::timestamptz, 'connected', %s, %s)
                    ON CONFLICT (tenant_id, user_id, provider, email) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        access_token = EXCLUDED.access_token,
                        refresh_token = EXCLUDED.refresh_token,
                        token_expires_at = EXCLUDED.token_expires_at,
                        status = 'connected',
                        scopes = EXCLUDED.scopes,
                        updated_at = now()
                    """,
                    (
                        user_id,
                        email,
                        display_name or "",
                        encrypt_text(access_token),
                        encrypt_text(refresh_token),
                        token_expires_at,
                        scopes or "",
                        tenant_id,
                    ),
                )
                row = cur.execute(
                    "SELECT id FROM lead_hunter.email_accounts "
                    "WHERE user_id = %s AND email = %s AND tenant_id = %s",
                    (user_id, email, tenant_id),
                ).fetchone()
        finally:
            conn.close()
        return {
            "id": row["id"], "provider": "google",
            "email": email, "display_name": display_name,
            "status": "connected", "scopes": scopes or "",
            "created_at": "",
        }

    def update_tokens(self, account_id: int, user_id: str, *,
                      access_token: str, token_expires_at: str,
                      tenant_id: str | None = None) -> bool:
        """Refresh an account's access token."""
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                tenant_id = _required_tenant(tenant_id)
                cur.execute(
                    """
                    UPDATE lead_hunter.email_accounts
                    SET access_token = %s, token_expires_at = NULLIF(%s, '')::timestamptz,
                        status = 'connected', updated_at = now()
                    WHERE id = %s AND user_id = %s AND tenant_id = %s
                    """,
                    (encrypt_text(access_token), token_expires_at, account_id, user_id, tenant_id),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def mark_status(self, account_id: int, user_id: str, status: str,
                    tenant_id: str | None = None) -> bool:
        """connected | expired | revoked"""
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                tenant_id = _required_tenant(tenant_id)
                cur.execute(
                    """
                    UPDATE lead_hunter.email_accounts
                    SET status = %s, updated_at = now()
                    WHERE id = %s AND user_id = %s AND tenant_id = %s
                    """,
                    (status, account_id, user_id, tenant_id),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    # -- Read / delete ---------------------------------------------------------

    def list_for_user(self, user_id: str,
                      tenant_id: str | None = None) -> list[dict[str, Any]]:
        """The user's connected accounts — NO tokens ever leave the store."""
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                tenant_id = _required_tenant(tenant_id)
                cur.execute(
                    """
                    SELECT id, provider, email, display_name, status, scopes, created_at
                    FROM lead_hunter.email_accounts
                    WHERE user_id = %s AND tenant_id = %s
                    ORDER BY id ASC
                    """,
                    (user_id, tenant_id),
                )
                rows = cur.fetchall()
                return [
                    {"id": r["id"], "provider": r["provider"], "email": r["email"],
                     "display_name": r["display_name"] or "", "status": r["status"],
                     "scopes": r["scopes"] or "", "created_at": r["created_at"] or ""}
                    for r in rows
                ]
        finally:
            conn.close()

    def get_credentials(self, account_id: int, user_id: str,
                        tenant_id: str | None = None) -> dict[str, Any] | None:
        """DECRYPTED tokens for ONE account — the only door, used at send time."""
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                tenant_id = _required_tenant(tenant_id)
                cur.execute(
                    """
                    SELECT email, access_token, refresh_token, token_expires_at,
                           status, scopes
                    FROM lead_hunter.email_accounts
                    WHERE id = %s AND user_id = %s AND tenant_id = %s
                    """,
                    (account_id, user_id, tenant_id),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return {
                    "email": row["email"],
                    "access_token": decrypt_text(row["access_token"]),
                    "refresh_token": decrypt_text(row["refresh_token"]),
                    "token_expires_at": row["token_expires_at"] or "",
                    "status": row["status"],
                    "scopes": row["scopes"] or "",
                }
        finally:
            conn.close()

    def delete(self, account_id: int, user_id: str,
               tenant_id: str | None = None) -> bool:
        """Disconnect — the row (and its tokens) is removed entirely."""
        conn = self._connect()
        try:
            with tenant_transaction(conn, tenant_id) as cur:
                tenant_id = _required_tenant(tenant_id)
                cur.execute(
                    """
                    DELETE FROM lead_hunter.email_accounts
                    WHERE id = %s AND user_id = %s AND tenant_id = %s
                    """,
                    (account_id, user_id, tenant_id),
                )
                return cur.rowcount > 0
        finally:
            conn.close()