"""Full production ASGI auth/Admin contracts; no live lifespan or network."""
from types import SimpleNamespace
from pathlib import Path
import importlib
import sys

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.v1 import admin, auth
from app.auth import activity, dependencies
from app.auth.activity import ActivityStore
from app.auth.jwt import create_access_token
from app.auth.models import UserStore
from app.core.config import settings

PASSWORD = "Rainy mountains at sunrise!"
NEW_PASSWORD = "Quiet forests after midnight!"
HEADERS = {"Origin": "https://leadhuntarpro.online", "X-LeadHunter-Request": "1", "X-LeadHunter-Session": "cookie"}


@pytest.fixture
def real_app(tmp_path, monkeypatch):
    store = UserStore(str(tmp_path / "users.db"))
    monkeypatch.setattr(auth, "_store", store)
    monkeypatch.setattr(dependencies, "_user_store", lambda: store)
    monkeypatch.setattr(dependencies.auth_settings, "get_settings", lambda: SimpleNamespace(auth_enabled=lambda: True))
    monkeypatch.setattr(activity, "_activity_store", ActivityStore(str(tmp_path / "users.db")))
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://leadhuntarpro.online")
    deliveries = []
    monkeypatch.setitem(sys.modules, "app.auth.reset_email", SimpleNamespace(reset_mail_available=lambda: True,
                         send_password_reset_email=lambda **kwargs: deliveries.append(kwargs)))
    # API-key configuration is unrelated to the credentials being exercised.
    # Actual cookie/Bearer auth and Admin role dependencies still run.
    app.dependency_overrides[admin.require_api_key] = lambda: None
    client = TestClient(app, base_url="https://leadhuntarpro.online")
    yield client, store, deliveries
    app.dependency_overrides.clear()


def test_all_pinned_overlay_imports_and_public_openapi():
    import app as app_package
    stage = Path(app_package.__file__).resolve().parents[1]
    for name in ["app.api.v1.auth", "app.api.v1.admin", "app.api.v1.email_accounts",
                 "app.auth.models", "app.auth.jwt", "app.auth.dependencies",
                 "app.auth.security", "app.auth.browser_session", "app.auth.reset_email"]:
        module = importlib.import_module(name)
        assert Path(module.__file__).resolve().is_relative_to(stage)
    schema = app.openapi()
    assert all(route in schema["paths"] for route in ["/api/v1/auth/login", "/api/v1/auth/forgot-password",
               "/api/v1/auth/reset-password", "/api/v1/auth/session", "/api/v1/email-accounts/google/authorize"])
    client = TestClient(app, base_url="https://leadhuntarpro.online")
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/api/v1/auth/mode").json()["browser_session"] == "cookie"


def test_full_app_cookie_login_reset_reuse_and_account_isolation(real_app):
    client, store, deliveries = real_app
    first = store.create("alice", "alice@example.com", PASSWORD)
    second = store.create("bob", "bob@example.com", PASSWORD)
    other_bearer = create_access_token(second.id)
    response = client.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}, headers=HEADERS)
    assert response.status_code == 200 and response.json()["token"] == ""
    assert client.get("/api/v1/auth/me").json()["user_id"] == first.id
    old_cookie = client.cookies.get("__Host-leadhunter-session")
    assert client.post("/api/v1/auth/forgot-password", json={"email": "alice@example.com"}).status_code == 202
    token = deliveries[0]["token"]
    body = {"token": token, "new_password": NEW_PASSWORD}
    assert client.post("/api/v1/auth/reset-password", json=body).status_code == 200
    assert client.post("/api/v1/auth/reset-password", json=body).status_code == 400
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_cookie}"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {other_bearer}"}).json()["user_id"] == second.id


def test_full_app_admin_password_policy_revocation_and_validation_redaction(real_app):
    client, store, _ = real_app
    owner = store.ensure_admin(password=PASSWORD)
    user = store.create("alice", "alice@example.com", PASSWORD)
    session = create_access_token(user.id)
    client.headers["Authorization"] = f"Bearer {create_access_token(owner.id)}"
    route = f"/api/v1/admin/users/{user.id}/password"
    assert client.post(route, json={"new_password": "short"}).status_code == 422
    oversized_secret = "private submitted secret" * 20
    response = client.post(route, json={"new_password": oversized_secret})
    assert response.status_code == 422 and oversized_secret not in response.text
    assert client.post(route, json={"new_password": NEW_PASSWORD}).status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session}"}).status_code == 401
    assert client.get("/api/v1/auth/me").json()["user_id"] == owner.id
    assert store.verify_password("alice", NEW_PASSWORD)
    create_body = {"username": "newuser", "email": "new@example.com", "password": "short"}
    assert client.post("/api/v1/admin/users", json=create_body).status_code == 422
    create_body["password"] = oversized_secret
    response = client.post("/api/v1/admin/users", json=create_body)
    assert response.status_code == 422 and oversized_secret not in response.text


def test_full_app_cookie_admin_write_requires_origin_and_header(real_app):
    client, store, _ = real_app
    store.ensure_admin(password=PASSWORD)
    user = store.create("alice", "alice@example.com", PASSWORD)
    assert client.post("/api/v1/auth/login", json={"username": "admin4269", "password": PASSWORD}, headers=HEADERS).status_code == 200
    route = f"/api/v1/admin/users/{user.id}/password"
    body = {"new_password": NEW_PASSWORD}
    assert client.post(route, json=body).status_code == 403
    assert client.post(route, json=body, headers={**HEADERS, "Origin": "https://attacker.example"}).status_code == 403
    assert client.post(route, json=body, headers=HEADERS).status_code == 200
