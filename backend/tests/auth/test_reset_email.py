import sqlite3
from contextlib import contextmanager

import pytest

from app.auth import reset_email as mail


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setattr(mail.smtp, "verify_connection", lambda **kwargs: None)
    store = mail.AuthMailStore(str(tmp_path / "users.db"))
    store.configure_smtp(sender="noreply@login.company.com", host="smtp.hostinger.com", port=587,
                         security="starttls", username="noreply@login.company.com", password="fixture-secret-only")
    return store


def test_credentials_are_encrypted_and_never_in_public_status(configured):
    with sqlite3.connect(configured.db_path) as conn:
        encrypted = conn.execute("SELECT password_encrypted FROM auth_reset_mail").fetchone()[0]
    assert encrypted != "fixture-secret-only" and "fixture-secret-only" not in encrypted
    assert configured.available()
    assert "password" not in str(configured.public_status())


def test_unconfigured_and_unreadable_credentials_fail_closed(tmp_path, configured, monkeypatch):
    assert not mail.AuthMailStore(str(tmp_path / "empty.db")).available()
    monkeypatch.setattr(mail, "decrypt_text", lambda value: "")
    assert not configured.available()
    with pytest.raises(RuntimeError, match="unavailable"):
        configured.send_reset(email="owner@company.com", token="a" * 43)


def test_verification_failure_stores_nothing(tmp_path, monkeypatch):
    def reject(**kwargs):
        raise RuntimeError("upstream secret should not escape")
    monkeypatch.setattr(mail.smtp, "verify_connection", reject)
    store = mail.AuthMailStore(str(tmp_path / "users.db"))
    with pytest.raises(ValueError, match="could not be verified") as error:
        store.configure_smtp(sender="noreply@login.company.com", host="smtp.hostinger.com", port=587,
                             security="starttls", username="noreply@login.company.com", password="fixture")
    assert "upstream secret" not in str(error.value)
    assert not store.available()


@pytest.mark.parametrize("email", ["admin@leadhunter.local", "owner\r\nBcc:other@company.com", "Owner <owner@company.com>", "invalid", "owner@company.invalid"])
def test_recovery_address_rejects_header_injection_and_undeliverable_local_domains(email):
    assert not mail.valid_recovery_email(email)


@pytest.mark.parametrize("origin", ["http://leadhuntarpro.online", "https://user:secret@leadhuntarpro.online", "https://leadhuntarpro.online/attacker", "https://localhost", "https://leadhuntarpro.online?redirect=evil"])
def test_link_origin_cannot_come_from_a_host_header_or_redirect(monkeypatch, origin):
    monkeypatch.setattr(mail.settings, "PUBLIC_BASE_URL", origin)
    with pytest.raises(ValueError):
        mail.recovery_url("a" * 43)


def test_transactional_delivery_uses_its_own_sender_without_campaign_dry_run(configured, monkeypatch):
    messages = []
    class Client:
        def send_message(self, message, **kwargs):
            messages.append((message, kwargs))
            return {}
    @contextmanager
    def session(**kwargs):
        yield Client()
    monkeypatch.setattr(mail.smtp, "_session", session)
    monkeypatch.setattr(mail.settings, "DRY_RUN", True)
    configured.send_reset(email="owner@company.com", token="a" * 43)
    message, envelope = messages[0]
    assert envelope == {"from_addr": "noreply@login.company.com", "to_addrs": ["owner@company.com"]}
    assert "/reset-password#token=" in message.get_body(preferencelist=("plain",)).get_content()
    assert "15 minutes" in str(message) and "tracking" not in str(message)
    assert "fixture-secret-only" not in str(message)


def test_refused_recipient_is_not_success(configured, monkeypatch):
    class Client:
        def send_message(self, message, **kwargs):
            return {"owner@company.com": (550, b"refused")}
    @contextmanager
    def session(**kwargs):
        yield Client()
    monkeypatch.setattr(mail.smtp, "_session", session)
    with pytest.raises(RuntimeError, match="could not be delivered"):
        configured.send_reset(email="owner@company.com", token="a" * 43)
