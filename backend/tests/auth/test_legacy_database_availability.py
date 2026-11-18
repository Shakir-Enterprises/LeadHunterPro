"""Legacy ORM APIs report uninitialized storage without creating a schema."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.database import session as db_module
from app.database.base import Base
from app.main import app
from app.models.company import Company
from app.models.contact import Contact


@pytest.fixture
def legacy_database(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "legacy.db"),
                           connect_args={"check_same_thread": False})
    monkeypatch.setattr(db_module, "SessionLocal", sessionmaker(bind=engine))
    admin = User(id="fixture-admin", username="fixture-admin", email="admin@fixture.invalid",
                 password_hash="unused", is_admin=True, created_at="2026-01-01T00:00:00")
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        yield engine
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        engine.dispose()


@pytest.mark.parametrize("route", ["/api/v1/companies/", "/api/v1/contacts/"])
def test_uninitialized_legacy_store_reports_service_unavailable(legacy_database, route):
    response = TestClient(app).get(route)
    assert response.status_code == 503
    assert response.json() == {"detail": "Legacy database storage is not initialized."}
    assert inspect(legacy_database).get_table_names() == []


@pytest.mark.parametrize("route", ["/api/v1/companies/", "/api/v1/contacts/"])
def test_initialized_legacy_store_still_lists_records(legacy_database, route):
    Base.metadata.create_all(legacy_database)
    response = TestClient(app).get(route)
    assert response.status_code == 200
    assert response.json() == []
