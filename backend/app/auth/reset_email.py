"""Dedicated transactional recovery mail; never uses campaign senders or quotas."""
from __future__ import annotations

import html
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from urllib.parse import urlencode, urlsplit

from app.core.config import settings
from app.email_accounts.crypto import decrypt_text, encrypt_text
from app.email_accounts import smtp


def valid_recovery_email(value: str) -> bool:
    if len(value) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", value):
        return False
    domain = value.rsplit("@", 1)[1].lower()
    return not domain.endswith((".local", ".localhost", ".invalid", ".test"))


def recovery_url(token: str) -> str:
    origin = settings.PUBLIC_BASE_URL.rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("A trusted HTTPS public origin is required for password recovery")
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Password recovery requires the public application origin")
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,128}", token):
        raise ValueError("Invalid recovery token")
    # Fragments are not sent in the HTTP request or Referer header.
    return origin + "/reset-password#" + urlencode({"token": token})


class AuthMailStore:
    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or os.path.join(os.path.dirname(__file__), "..", "..", "output", "users.db")
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        with self._conn() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS auth_reset_mail (
                id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
                sender TEXT NOT NULL, host TEXT NOT NULL, port INTEGER NOT NULL,
                security TEXT NOT NULL, username TEXT NOT NULL, password_encrypted TEXT NOT NULL,
                updated_at TEXT NOT NULL)""")

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def configure_smtp(self, *, sender: str, host: str, port: int, security: str,
                       username: str, password: str) -> None:
        sender = sender.strip().lower()
        username = username.strip()
        if not valid_recovery_email(sender) or username.lower() != sender:
            raise ValueError("Recovery SMTP login must belong to the configured sender")
        if security not in {"ssl", "starttls"} or port not in {465, 587} or not password or len(password) > 2048:
            raise ValueError("A secure authenticated recovery SMTP connection is required")
        # Verify TLS and credentials before storing anything. No message is sent.
        try:
            smtp.verify_connection(host=host.strip(), port=port, security=security, username=username, password=password)
        except Exception:
            raise ValueError("Recovery SMTP connection could not be verified") from None
        encrypted = encrypt_text(password)
        if not encrypted:
            raise ValueError("Recovery SMTP credentials could not be encrypted")
        with self._conn() as conn:
            conn.execute("""INSERT INTO auth_reset_mail VALUES(1,1,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET enabled=1,sender=excluded.sender,host=excluded.host,
                port=excluded.port,security=excluded.security,username=excluded.username,
                password_encrypted=excluded.password_encrypted,updated_at=excluded.updated_at""",
                (sender, host.strip(), port, security, username, encrypted, datetime.now(timezone.utc).isoformat()))

    def _credentials(self) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM auth_reset_mail WHERE id=1 AND enabled=1").fetchone()
        if row is None:
            return None
        config = dict(row)
        config["password"] = decrypt_text(config.pop("password_encrypted"))
        if not config["password"] or not valid_recovery_email(config["sender"]) or config["username"].lower() != config["sender"]:
            return None
        return config

    def available(self) -> bool:
        return self._credentials() is not None

    def public_status(self) -> dict:
        with self._conn() as conn:
            row = conn.execute("SELECT enabled,sender,host,port,security FROM auth_reset_mail WHERE id=1").fetchone()
        return {"configured": self.available(), **(dict(row) if row else {})}

    def send_reset(self, *, email: str, token: str) -> None:
        if not valid_recovery_email(email):
            raise ValueError("A deliverable recovery address is required")
        url = recovery_url(token)
        config = self._credentials()
        if config is None:
            raise RuntimeError("Password recovery email is unavailable")
        msg = EmailMessage()
        msg["From"] = f"LeadHunter Pro <{config['sender']}>"
        msg["To"] = email
        msg["Subject"] = "Reset your LeadHunter Pro password"
        msg["Date"] = format_datetime(datetime.now(timezone.utc))
        msg["Message-ID"] = make_msgid(domain=config["sender"].rsplit("@", 1)[1])
        msg.set_content("A password reset was requested for your LeadHunter Pro account.\n\n"
                        f"Choose a new password using this link:\n{url}\n\n"
                        "This link expires in 15 minutes and can be used only once.\n"
                        "If you did not request this, ignore this email. Your password has not changed.\n")
        escaped = html.escape(url, quote=True)
        msg.add_alternative("<!doctype html><html><body><h1>Reset your password</h1>"
                            "<p>A password reset was requested for your LeadHunter Pro account.</p>"
                            f'<p><a href="{escaped}">Choose a new password</a></p>'
                            "<p>This link expires in 15 minutes and can be used only once.</p>"
                            "<p>If you did not request this, ignore this email. Your password has not changed.</p>"
                            "</body></html>", subtype="html")
        # Transactional recovery is explicitly enabled by its own verified SMTP
        # configuration. Campaign DRY_RUN and sender holds stay independent.
        try:
            with smtp._session(host=config["host"], port=config["port"], security=config["security"],
                               username=config["username"], password=config["password"]) as client:
                refused = client.send_message(msg, from_addr=config["sender"], to_addrs=[email])
                if refused:
                    raise RuntimeError("Recovery recipient was refused")
        except Exception:
            raise RuntimeError("Password recovery email could not be delivered") from None


_mail_store: AuthMailStore | None = None


def get_mail_store() -> AuthMailStore:
    global _mail_store
    if _mail_store is None:
        _mail_store = AuthMailStore()
    return _mail_store


def reset_mail_available() -> bool:
    return get_mail_store().available()


def send_password_reset_email(*, email: str, token: str) -> None:
    get_mail_store().send_reset(email=email, token=token)
