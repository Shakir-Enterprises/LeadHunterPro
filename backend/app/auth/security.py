"""Durable auth throttles, one-use recovery tokens and credential revocation.

Recovery secrets are never persisted in plaintext. These tables live beside
the users they protect so token consumption and the password change share a
single transaction, including when two reset submissions race.
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

import bcrypt

RESET_TTL_SECONDS = 15 * 60
RESET_MESSAGE = "If an account exists for that email, a password reset link will be sent."
INVALID_RESET_MESSAGE = "Reset link is invalid or expired. Request a new link."
_COMMON_PASSWORDS = frozenset({
    "password1234", "password12345", "password123456", "changeme12345",
    "123456789012", "123456789012345", "qwertyuiop12", "admin1234567",
    "letmein123456", "welcome12345", "abcdefghijkl", "000000000000",
})
# A missing account performs the same expensive password operation as an
# existing account. The dummy password is generated only in memory.
_DUMMY_HASH = bcrypt.hashpw(secrets.token_bytes(32), bcrypt.gensalt())


def validate_password(password: str, *, username: str = "", email: str = "") -> None:
    if len(password) < 12:
        raise ValueError("Use at least 12 characters for your password.")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 UTF-8 bytes.")
    normalized = password.strip().casefold()
    if normalized in _COMMON_PASSWORDS or len(set(normalized)) < 4:
        raise ValueError("Choose a less predictable password or passphrase.")
    identities = [username.strip().casefold(), email.partition("@")[0].strip().casefold()]
    if any(len(identity) >= 3 and identity in normalized for identity in identities):
        raise ValueError("Your password must not contain your username or email name.")


def dummy_password_check(password: str) -> None:
    # bcrypt's byte ceiling applies to login too, including old clients.
    bcrypt.checkpw(password.encode("utf-8")[:72], _DUMMY_HASH)


@dataclass(frozen=True)
class ThrottleRule:
    scope: str
    identity: str
    limit: int
    window_seconds: int


class AuthSecurityStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS auth_password_resets (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    password_snapshot TEXT NOT NULL,
                    email_snapshot TEXT NOT NULL,
                    purpose TEXT NOT NULL DEFAULT 'password-reset',
                    issued_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    used_at REAL
                );
                CREATE INDEX IF NOT EXISTS auth_password_resets_user
                    ON auth_password_resets(user_id);
                CREATE TABLE IF NOT EXISTS auth_credential_epochs (
                    user_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL CHECK(version >= 0)
                );
                CREATE TABLE IF NOT EXISTS auth_rate_limits (
                    scope TEXT NOT NULL,
                    key_hash TEXT NOT NULL,
                    window_start REAL NOT NULL,
                    attempts INTEGER NOT NULL,
                    PRIMARY KEY(scope, key_hash)
                );
                CREATE TABLE IF NOT EXISTS auth_revoked_sessions (
                    jti TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
            """)
            # A pre-release database may already contain the earlier reset
            # schema. Its proofs lack the email binding and must fail closed.
            conn.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(auth_password_resets)")}
            if "email_snapshot" not in columns:
                conn.execute("ALTER TABLE auth_password_resets ADD COLUMN email_snapshot TEXT NOT NULL DEFAULT ''")
            if "purpose" not in columns:
                conn.execute("ALTER TABLE auth_password_resets ADD COLUMN purpose TEXT NOT NULL DEFAULT 'password-reset'")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _key(identity: str) -> str:
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    def reserve(self, rules: list[ThrottleRule], *, now: float | None = None) -> int:
        """Count an admitted attempt atomically, or return seconds to retry.

        Blocked traffic cannot extend a lock forever. Every window has a
        fixed end, and no rule is counted unless all rules permit admission.
        """
        now = time.time() if now is None else now
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            waits = []
            states = []
            for rule in rules:
                key = self._key(rule.identity)
                row = conn.execute(
                    "SELECT window_start, attempts FROM auth_rate_limits WHERE scope=? AND key_hash=?",
                    (rule.scope, key),
                ).fetchone()
                start, attempts = row if row and now < row[0] + rule.window_seconds else (now, 0)
                if attempts >= rule.limit:
                    waits.append(max(1, int(start + rule.window_seconds - now + 0.999)))
                states.append((rule.scope, key, start, attempts + 1))
            if waits:
                return max(waits)
            for state in states:
                conn.execute(
                    "INSERT INTO auth_rate_limits(scope,key_hash,window_start,attempts) VALUES(?,?,?,?) "
                    "ON CONFLICT(scope,key_hash) DO UPDATE SET window_start=excluded.window_start, attempts=excluded.attempts",
                    state,
                )
            # Expired IP/name entries do not grow this table indefinitely.
            conn.execute("DELETE FROM auth_rate_limits WHERE window_start < ?", (now - 86400,))
        return 0

    def clear_throttle(self, scope: str, identity: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM auth_rate_limits WHERE scope=? AND key_hash=?", (scope, self._key(identity)))

    def credential_epoch(self, user_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT version FROM auth_credential_epochs WHERE user_id=?", (user_id,)).fetchone()
        return row[0] if row else 0

    def verified_credential_epoch(self, user_id: str, password_snapshot: str) -> int | None:
        """Bind issuance to the credential that was actually verified.

        A reset racing a login/session exchange must not upgrade an already
        checked old password or bearer to the new credential epoch.
        """
        with self._connect() as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT COALESCE(e.version,0) FROM users u LEFT JOIN auth_credential_epochs e ON e.user_id=u.id "
                "WHERE u.id=? AND u.password_hash=?", (user_id, password_snapshot),
            ).fetchone()
            return row[0] if row and self._account_active(conn, user_id) else None

    @staticmethod
    def _account_active(conn: sqlite3.Connection, user_id: str) -> bool:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        if "status" not in cols:
            return conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is not None
        return conn.execute("SELECT 1 FROM users WHERE id=? AND status='active'", (user_id,)).fetchone() is not None

    def _session_epoch(self, conn: sqlite3.Connection, user_id: str, payload: dict) -> int | None:
        version = payload.get("sv", 0)
        jti = payload.get("jti")
        if type(version) is not int or (jti is None and version != 0):
            return None
        if jti is not None and (not isinstance(jti, str) or not 16 <= len(jti) <= 128):
            return None
        row = conn.execute(
            "SELECT COALESCE(e.version,0) FROM users u "
            "LEFT JOIN auth_credential_epochs e ON e.user_id=u.id "
            "WHERE u.id=? AND NOT EXISTS (SELECT 1 FROM auth_revoked_sessions r WHERE r.jti=?)",
            (user_id, jti),
        ).fetchone()
        return version if row and row[0] == version and self._account_active(conn, user_id) else None

    def session_is_current(self, user_id: str, payload: dict) -> bool:
        with self._connect() as conn:
            # The account state, epoch and per-session revocation all belong
            # to one database snapshot, even when a reset runs concurrently.
            conn.execute("BEGIN")
            return self._session_epoch(conn, user_id, payload) is not None

    def migrate_session(self, user_id: str, payload: dict, password_snapshot: str) -> int | None:
        """Consume the supplied bearer once and return its cookie epoch."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            epoch = self._session_epoch(conn, user_id, payload)
            credential = conn.execute("SELECT 1 FROM users WHERE id=? AND password_hash=?",
                                      (user_id, password_snapshot)).fetchone()
            if epoch is None or credential is None:
                return None
            jti = payload.get("jti")
            if jti is None:
                # Legacy JWTs cannot be revoked individually. Atomically
                # move the account epoch so copies cannot be exchanged again.
                conn.execute(
                    "INSERT INTO auth_credential_epochs(user_id,version) VALUES(?,1) "
                    "ON CONFLICT(user_id) DO UPDATE SET version=version+1", (user_id,),
                )
                return epoch + 1
            conn.execute("INSERT INTO auth_revoked_sessions VALUES(?,?,?)",
                         (jti, user_id, float(payload["exp"])))
            conn.execute("DELETE FROM auth_revoked_sessions WHERE expires_at<?", (time.time(),))
            return epoch

    def revoke_session(self, user_id: str, payload: dict) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            jti = payload.get("jti")
            if isinstance(jti, str):
                conn.execute("INSERT OR IGNORE INTO auth_revoked_sessions VALUES(?,?,?)",
                             (jti, user_id, float(payload["exp"])))
                conn.execute("DELETE FROM auth_revoked_sessions WHERE expires_at<?", (time.time(),))
            else:
                # Legacy tokens have no individual id. Revoke their account
                # epoch so discarding one cannot leave a reusable bearer.
                self._revoke(conn, user_id)

    def account_active(self, user_id: str) -> bool:
        with self._connect() as conn:
            return self._account_active(conn, user_id)

    def issue_reset(self, user_id: str, password_hash: str, *, email: str | None = None,
                    now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        token = secrets.token_urlsafe(32)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT email FROM users WHERE id=? AND password_hash=?",
                               (user_id, password_hash)).fetchone()
            if row is None or not self._account_active(conn, user_id):
                return None
            email_snapshot = row[0].strip().lower()
            if not email_snapshot or (email is not None and email_snapshot != email.strip().lower()):
                return None
            conn.execute("DELETE FROM auth_password_resets WHERE user_id=? OR expires_at<?", (user_id, now))
            conn.execute(
                "INSERT INTO auth_password_resets(token_hash,user_id,password_snapshot,email_snapshot,issued_at,expires_at) "
                "VALUES(?,?,?,?,?,?)",
                (self._key(token), user_id, password_hash, email_snapshot, now, now + RESET_TTL_SECONDS),
            )
        return token

    def invalidate_reset(self, token: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM auth_password_resets WHERE token_hash=?", (self._key(token),))

    def invalidate_resets(self, user_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM auth_password_resets WHERE user_id=?", (user_id,))

    @staticmethod
    def _revoke(conn: sqlite3.Connection, user_id: str) -> None:
        conn.execute(
            "INSERT INTO auth_credential_epochs(user_id,version) VALUES(?,1) "
            "ON CONFLICT(user_id) DO UPDATE SET version=version+1", (user_id,),
        )
        conn.execute("DELETE FROM auth_password_resets WHERE user_id=?", (user_id,))

    def consume_reset(self, token: str, new_password: str, *, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        # Hash before the write transaction so a costly bcrypt operation does
        # not block unrelated auth requests. Token ownership is checked again
        # inside the transaction; an invalid link cannot change a password.
        validate_password(new_password)
        password_hash = bcrypt.hashpw(new_password.encode("utf-8"), bcrypt.gensalt()).decode()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT r.user_id,u.username,u.email FROM auth_password_resets r JOIN users u ON u.id=r.user_id "
                "WHERE r.token_hash=? AND r.used_at IS NULL AND r.expires_at>? AND r.password_snapshot=u.password_hash "
                "AND r.email_snapshot=lower(trim(u.email)) AND r.purpose='password-reset'",
                (self._key(token), now),
            ).fetchone()
            if row is None:
                return None
            user_id, username, email = row
            if not self._account_active(conn, user_id):
                return None
            validate_password(new_password, username=username, email=email)
            conn.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash, user_id))
            self._revoke(conn, user_id)
        return user_id

    def change_password(self, user_id: str, new_password: str) -> bool:
        """Password changes by a trusted admin also invalidate all sessions."""
        validate_password(new_password)
        password_hash = bcrypt.hashpw(new_password.encode("utf-8"), bcrypt.gensalt()).decode()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            user = conn.execute("SELECT username,email FROM users WHERE id=?", (user_id,)).fetchone()
            if user is None:
                return False
            validate_password(new_password, username=user[0], email=user[1])
            changed = conn.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash, user_id)).rowcount == 1
            if changed:
                self._revoke(conn, user_id)
        return changed


def get_security_store(user_store) -> AuthSecurityStore:
    store = getattr(user_store, "_auth_security", None)
    if store is None:
        store = AuthSecurityStore(user_store._db_path)
        user_store._auth_security = store
    return store
