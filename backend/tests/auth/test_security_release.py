"""Recovery, browser sessions and abuse controls use private users.db fixtures."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import sqlite3
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import auth
from app.auth import dependencies
from app.auth.browser_session import SESSION_COOKIE_NAME
from app.auth.activity import ActivityStore
from app.auth.jwt import create_access_token, decode_access_token
from app.auth.models import UserStore
from app.auth.security import (AuthSecurityStore, INVALID_RESET_MESSAGE, RESET_MESSAGE,
                               ThrottleRule, get_security_store, validate_password)

PASSWORD = "Rainy mountains at sunrise!"
NEW_PASSWORD = "Quiet forests after midnight!"
BROWSER_HEADERS = {"Origin": "https://leadhuntarpro.online", "X-LeadHunter-Session": "cookie", "X-LeadHunter-Request": "1"}


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    store = UserStore(str(tmp_path / "users.db"))
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/v1")
    monkeypatch.setattr(auth, "_store", store)
    monkeypatch.setattr(dependencies, "_user_store", lambda: store)
    monkeypatch.setattr(dependencies.auth_settings, "get_settings", lambda: SimpleNamespace(auth_enabled=lambda: True))
    import app.auth.activity as activity
    monkeypatch.setattr(activity, "_activity_store", ActivityStore(str(tmp_path / "users.db")))
    deliveries = []
    monkeypatch.setitem(sys.modules, "app.auth.reset_email", SimpleNamespace(
        send_password_reset_email=lambda **kwargs: deliveries.append(kwargs), reset_mail_available=lambda: True))
    client = TestClient(app, base_url="https://leadhuntarpro.online")
    return client, store, deliveries


def make_user(store, username="alice"):
    return store.create(username, f"{username}@example.com", PASSWORD)


def forgot(client, email="alice@example.com"):
    return client.post("/api/v1/auth/forgot-password", json={"email": email})


def reset(client, token, password=NEW_PASSWORD):
    return client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": password})


def test_legacy_username_reset_cannot_change_a_password(setup):
    client, store, _ = setup
    make_user(store)
    before = store.get_by_username("alice").password_hash
    result = client.post("/api/v1/auth/reset-password", json={"username": "alice", "new_password": NEW_PASSWORD})
    assert result.status_code == 422
    assert store.get_by_username("alice").password_hash == before


def test_known_unknown_email_get_same_neutral_response(setup):
    client, store, deliveries = setup
    make_user(store)
    known = forgot(client)
    unknown = forgot(client, "nobody@example.com")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json() == {"success": True, "message": RESET_MESSAGE}
    assert len(deliveries) == 1
    assert "token" not in known.text


def test_reset_token_is_hashed_and_single_use(setup):
    client, store, deliveries = setup
    make_user(store)
    forgot(client)
    token = deliveries[0]["token"]
    with sqlite3.connect(store._db_path) as conn:
        row = conn.execute("SELECT token_hash,expires_at-issued_at FROM auth_password_resets").fetchone()
    assert row[0] != token and len(row[0]) == 64
    assert row[1] == 900
    assert reset(client, token).status_code == 200
    assert store.verify_password("alice", NEW_PASSWORD)
    assert store.verify_password("alice", PASSWORD) is None
    assert reset(client, token).status_code == 400


def test_expired_and_replaced_tokens_are_rejected(setup):
    _, store, _ = setup
    user = make_user(store)
    security = get_security_store(store)
    old = security.issue_reset(user.id, user.password_hash, now=1000)
    assert security.consume_reset(old, NEW_PASSWORD, now=1900) is None
    first = security.issue_reset(user.id, user.password_hash, now=2000)
    second = security.issue_reset(user.id, user.password_hash, now=2001)
    assert security.consume_reset(first, NEW_PASSWORD, now=2002) is None
    assert security.consume_reset(second, NEW_PASSWORD, now=2002) == user.id


def test_reset_race_has_exactly_one_winner(setup):
    _, store, _ = setup
    user = make_user(store)
    security = get_security_store(store)
    token = security.issue_reset(user.id, user.password_hash)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: security.consume_reset(token, NEW_PASSWORD), range(2)))
    assert results.count(user.id) == 1
    assert results.count(None) == 1
    assert security.credential_epoch(user.id) == 1


def test_delivery_failure_invalidates_proof_without_disclosing_account(setup, monkeypatch):
    client, store, _ = setup
    make_user(store)
    def fail(**kwargs):
        raise RuntimeError("private transport error")
    monkeypatch.setitem(sys.modules, "app.auth.reset_email", SimpleNamespace(send_password_reset_email=fail, reset_mail_available=lambda: True))
    result = forgot(client)
    assert result.status_code == 202 and result.json()["message"] == RESET_MESSAGE
    with sqlite3.connect(store._db_path) as conn:
        assert conn.execute("SELECT count(*) FROM auth_password_resets").fetchone()[0] == 0


def test_delivery_acceptance_logs_no_recovery_secret_or_recipient(setup, caplog):
    client, store, deliveries = setup
    make_user(store)
    caplog.set_level("INFO", logger=auth.__name__)
    assert forgot(client).status_code == 202
    assert "Password reset email accepted by transport" in caplog.text
    assert deliveries[0]["token"] not in caplog.text and "alice@example.com" not in caplog.text


def test_forgot_email_limit_and_invalid_email(setup):
    client, store, deliveries = setup
    make_user(store)
    for _ in range(3):
        assert forgot(client).status_code == 202
    limited = forgot(client)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    assert len(deliveries) == 3
    assert forgot(client, "bad-address").status_code == 422


def test_unknown_user_and_wrong_password_have_same_failure_and_pair_limit(setup):
    client, store, _ = setup
    make_user(store)
    wrong = client.post("/api/v1/auth/login", json={"username": "alice", "password": "wrong"})
    missing = client.post("/api/v1/auth/login", json={"username": "unknown", "password": "wrong"})
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json() == missing.json()
    for _ in range(4):
        assert client.post("/api/v1/auth/login", json={"username": "alice", "password": "wrong"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}).status_code == 429


def test_throttle_fixed_window_does_not_extend_on_rejected_requests(setup):
    _, store, _ = setup
    security = get_security_store(store)
    rule = [ThrottleRule("test", "identity", 1, 100)]
    assert security.reserve(rule, now=1000) == 0
    assert security.reserve(rule, now=1010) == 90
    assert security.reserve(rule, now=1099) == 1
    assert security.reserve(rule, now=1100) == 0


@pytest.mark.parametrize("password", ["short", "password1234", "aaaaaaaaaaaa", "alice is my password", "🍀" * 19])
def test_reset_password_policy_rejects_weak_or_oversize_secret(setup, password):
    client, store, deliveries = setup
    make_user(store)
    forgot(client)
    assert reset(client, deliveries[0]["token"], password).status_code == 422
    assert store.verify_password("alice", PASSWORD)


def test_long_login_password_is_generic_failure_not_bcrypt_error(setup):
    client, store, _ = setup
    make_user(store)
    result = client.post("/api/v1/auth/login", json={"username": "alice", "password": "x" * 73})
    assert result.status_code == 401


def test_existing_short_password_can_still_log_in(setup):
    client, store, _ = setup
    store.create("legacy", "legacy@example.com", "oldpw")
    assert client.post("/api/v1/auth/login", json={"username": "legacy", "password": "oldpw"}).status_code == 200


def test_existing_bcrypt_truncated_long_password_can_still_log_in(setup):
    client, store, _ = setup
    store.create("legacy-long", "long@example.com", "v" * 72)
    assert client.post("/api/v1/auth/login", json={"username": "legacy-long", "password": "v" * 90}).status_code == 200


def test_cookie_login_is_httponly_secure_and_not_in_json(setup):
    client, store, _ = setup
    make_user(store)
    result = client.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}, headers=BROWSER_HEADERS)
    assert result.status_code == 200 and result.json()["token"] == ""
    cookie = result.headers["set-cookie"]
    assert "__Host-leadhunter-session=" in cookie
    assert all(flag in cookie for flag in ["HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=28800"])
    assert client.get("/api/v1/auth/me").json()["username"] == "alice"


def test_cookie_login_and_writes_require_trusted_origin_and_header(setup):
    client, store, _ = setup
    make_user(store)
    body = {"username": "alice", "password": PASSWORD}
    assert client.post("/api/v1/auth/login", json=body, headers={"X-LeadHunter-Session": "cookie"}).status_code == 403
    assert client.post("/api/v1/auth/login", json=body, headers={**BROWSER_HEADERS, "Origin": "https://attacker.example"}).status_code == 403
    client.post("/api/v1/auth/login", json=body, headers=BROWSER_HEADERS)
    assert client.post("/api/v1/auth/logout").status_code == 403
    assert client.post("/api/v1/auth/logout", headers=BROWSER_HEADERS).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_logout_revokes_only_current_identified_bearer_session(setup):
    client, store, _ = setup
    make_user(store)
    body = {"username": "alice", "password": PASSWORD}
    first = client.post("/api/v1/auth/login", json=body).json()["token"]
    second = client.post("/api/v1/auth/login", json=body).json()["token"]
    assert client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {first}"}).status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {first}"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {second}"}).status_code == 200


def test_password_reset_revokes_all_prior_tokens_and_admin_changes_do_too(setup):
    client, store, deliveries = setup
    user = make_user(store)
    old = create_access_token(user.id)
    forgot(client)
    assert reset(client, deliveries[0]["token"]).status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    fresh = client.post("/api/v1/auth/login", json={"username": "alice", "password": NEW_PASSWORD}).json()["token"]
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {fresh}"}).status_code == 200
    assert store.reset_password("alice", PASSWORD)
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {fresh}"}).status_code == 401


def test_cookie_session_migration_requires_valid_existing_bearer(setup):
    client, store, _ = setup
    user = make_user(store)
    token = create_access_token(user.id)
    migrated = client.post("/api/v1/auth/session", headers={**BROWSER_HEADERS, "Authorization": f"Bearer {token}"})
    assert migrated.status_code == 200 and migrated.json()["token"] == ""
    assert client.get("/api/v1/auth/me").json()["username"] == "alice"
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.post("/api/v1/auth/session", headers={**BROWSER_HEADERS, "Authorization": f"Bearer {token}"}).status_code == 401
    assert client.post("/api/v1/auth/session", headers=BROWSER_HEADERS).status_code == 401
    assert client.post("/api/v1/auth/session", headers={**BROWSER_HEADERS, "Authorization": "Bearer wrong"}).status_code == 401


def test_invalid_supplied_bearer_never_falls_back_to_open_shared_identity(setup, monkeypatch):
    client, _, _ = setup
    monkeypatch.setattr(dependencies.auth_settings, "get_settings", lambda: SimpleNamespace(auth_enabled=lambda: False))
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_login_and_migration_cannot_mint_after_verified_password_changes(setup):
    _, store, _ = setup
    old = make_user(store)
    security = get_security_store(store)
    assert security.verified_credential_epoch(old.id, old.password_hash) == 0
    store.reset_password("alice", NEW_PASSWORD)
    assert security.verified_credential_epoch(old.id, old.password_hash) is None


def test_shared_and_inactive_accounts_cannot_login_or_reset(setup):
    client, store, deliveries = setup
    user = make_user(store)
    with sqlite3.connect(store._db_path) as conn:
        if not any(row[1] == "status" for row in conn.execute("PRAGMA table_info(users)")):
            conn.execute("ALTER TABLE users ADD COLUMN status TEXT DEFAULT 'active'")
        conn.execute("UPDATE users SET status='disabled' WHERE id=?", (user.id,))
    assert client.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}).status_code == 401
    assert forgot(client).status_code == 202 and not deliveries


def test_password_boundary_and_jwt_required_claims():
    validate_password("aB3!" * 18)
    assert decode_access_token(create_access_token("id"))["sv"] == 0
    assert decode_access_token("invalid") is None


def test_unconfigured_recovery_is_same_service_error_before_account_lookup(setup, monkeypatch):
    client, store, deliveries = setup
    make_user(store)
    monkeypatch.setitem(sys.modules, "app.auth.reset_email", SimpleNamespace(reset_mail_available=lambda: False))
    def forbidden_lookup(_):
        raise AssertionError("unavailable recovery must not resolve an account")
    monkeypatch.setattr(store, "get_by_email", forbidden_lookup)
    known = forgot(client)
    unknown = forgot(client, "missing@example.com")
    assert known.status_code == unknown.status_code == 503
    assert known.json() == unknown.json() and not deliveries


def test_validation_errors_never_echo_passwords_or_reset_proofs(setup):
    client, _, _ = setup
    secret = "submitted private password"
    cases = [
        ("login", {"username": "alice", "password": {"secret": secret}}),
        ("signup", {"username": "alice", "email": "alice@example.com", "password": secret * 10}),
        ("reset-password", {"token": "private-reset-proof", "new_password": secret * 10}),
    ]
    for route, body in cases:
        response = client.post(f"/api/v1/auth/{route}", json=body)
        assert response.status_code == 422
        assert secret not in response.text and "private-reset-proof" not in response.text
        assert all("input" not in error and "ctx" not in error for error in response.json()["detail"])


def test_login_account_throttle_blocks_attempts_from_different_ips(setup, monkeypatch):
    client, store, _ = setup
    make_user(store)
    for index in range(10):
        monkeypatch.setattr(auth, "_client_ip", lambda _, index=index: f"192.0.2.{index}")
        username = "ALICE" if index % 2 else " alice "
        assert client.post("/api/v1/auth/login", json={"username": username, "password": "incorrect"}).status_code == 401
    monkeypatch.setattr(auth, "_client_ip", lambda _: "192.0.2.200")
    assert client.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}).status_code == 429


def test_email_change_wrong_purpose_and_stale_issuance_cannot_reset(setup):
    _, store, _ = setup
    user = make_user(store)
    security = get_security_store(store)
    token = security.issue_reset(user.id, user.password_hash)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE users SET email=? WHERE id=?", ("new@example.com", user.id))
    assert security.consume_reset(token, NEW_PASSWORD) is None
    assert security.issue_reset(user.id, user.password_hash, email=user.email) is None
    fresh = security.issue_reset(user.id, user.password_hash, email="new@example.com")
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE auth_password_resets SET purpose='email-verification'")
    assert security.consume_reset(fresh, NEW_PASSWORD) is None
    security.invalidate_resets(user.id)
    with sqlite3.connect(store._db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM auth_password_resets").fetchone()[0] == 0
    store.reset_password("alice", NEW_PASSWORD)
    assert security.issue_reset(user.id, user.password_hash) is None


@pytest.mark.parametrize("identified", [False, True])
def test_concurrent_bearer_migration_has_one_winner_and_revokes_copies(setup, identified):
    _, store, _ = setup
    user = make_user(store)
    security = get_security_store(store)
    payload = decode_access_token(create_access_token(user.id))
    if not identified:
        payload.pop("jti")
        payload.pop("sv")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: security.migrate_session(user.id, payload, user.password_hash), range(2)))
    epoch = 0 if identified else 1
    assert results.count(epoch) == 1 and results.count(None) == 1
    assert not security.session_is_current(user.id, payload)
    assert security.session_is_current(user.id, decode_access_token(create_access_token(user.id, credential_epoch=epoch)))


def test_legacy_bearer_migration_mints_cookie_at_new_epoch(setup):
    import jwt
    from app.core.config import settings
    client, store, _ = setup
    user = make_user(store)
    legacy_payload = decode_access_token(create_access_token(user.id))
    legacy_payload.pop("jti")
    legacy_payload.pop("sv")
    token = jwt.encode(legacy_payload, settings.AUTH_SECRET_KEY, algorithm="HS256")
    result = client.post("/api/v1/auth/session", headers={**BROWSER_HEADERS, "Authorization": f"Bearer {token}"})
    assert result.status_code == 200
    assert decode_access_token(client.cookies.get(SESSION_COOKIE_NAME))["sv"] == 1
    assert client.get("/api/v1/auth/me").status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_migration_cannot_upgrade_bearer_after_password_rotation(setup):
    _, store, _ = setup
    user = make_user(store)
    payload = decode_access_token(create_access_token(user.id))
    security = get_security_store(store)
    store.reset_password("alice", NEW_PASSWORD)
    assert security.migrate_session(user.id, payload, store.get_by_id(user.id).password_hash) is None
    assert security.migrate_session(user.id, payload, user.password_hash) is None


def test_old_schema_proofs_fail_closed_after_security_migration(tmp_path):
    store = UserStore(str(tmp_path / "users.db"))
    user = make_user(store)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("CREATE TABLE auth_password_resets(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,"
                     "password_snapshot TEXT NOT NULL,issued_at REAL NOT NULL,expires_at REAL NOT NULL,used_at REAL)")
        conn.execute("INSERT INTO auth_password_resets VALUES(?,?,?,?,?,NULL)",
                     (AuthSecurityStore._key("old-reset-proof"), user.id, user.password_hash, 1000, 9999999999))
    security = get_security_store(store)
    assert security.consume_reset("old-reset-proof", NEW_PASSWORD) is None


def test_admin_bootstrap_has_no_public_default_password_and_preserves_existing(setup, monkeypatch):
    _, store, _ = setup
    monkeypatch.delenv("LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="BOOTSTRAP_PASSWORD"):
        store.ensure_admin()
    assert store.get_by_username("admin4269") is None
    with pytest.raises(ValueError):
        store.ensure_admin(password="223344")
    monkeypatch.setenv("LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD", PASSWORD)
    admin = store.ensure_admin()
    monkeypatch.setenv("LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD", NEW_PASSWORD)
    assert store.ensure_admin().password_hash == admin.password_hash
    assert store.verify_password("admin4269", PASSWORD)
