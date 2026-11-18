from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from app.api.v1 import auth
from app.auth.models import UserStore
from app.auth.activity import ActivityStore
from app.auth.security import validate_password
from typing import get_type_hints
from app.connectors.texas_procurement import TexasProcurementConnector
from app.engines.verification.acceptance_gate import AcceptanceResult

PASSWORD = "Quiet forests after midnight!"

@pytest.fixture()
def client(tmp_path,monkeypatch):
    store=UserStore(str(tmp_path/'users.db'))
    monkeypatch.setattr(auth,'_store',store)
    monkeypatch.setattr(auth,'get_activity',lambda:ActivityStore(str(tmp_path/'activity.db')))
    app=FastAPI();app.include_router(auth.router,prefix='/api/v1')
    return TestClient(app),store

@pytest.mark.parametrize('username',['   ','  a  ','shared',' Shared '])
def test_signup_rejects_unusable_identity_without_creating_account(client,username):
    api,store=client
    response=api.post('/api/v1/auth/signup',json={'username':username,'email':'new@example.test','password':PASSWORD})
    assert response.status_code==422
    assert store.get_by_email('new@example.test') is None
    assert PASSWORD not in response.text

def test_signup_normalizes_username_before_password_policy(client):
    api,store=client
    response=api.post('/api/v1/auth/signup',json={'username':'  forest  ','email':'new@example.test','password':PASSWORD})
    assert response.status_code==422
    assert store.get_by_email('new@example.test') is None

def test_signup_trims_valid_username_and_login_accepts_it(client):
    api,store=client
    response=api.post('/api/v1/auth/signup',json={'username':'  river  ','email':'new@example.test','password':PASSWORD})
    assert response.status_code==201
    assert response.json()['username']=='river'
    assert api.post('/api/v1/auth/login',json={'username':'river','password':PASSWORD}).status_code==200

def test_connector_return_type_resolves_for_tooling():
    assert get_type_hints(TexasProcurementConnector._verify_company)['return'] is AcceptanceResult

@pytest.mark.parametrize('email',['not-an-email','name@','@example.test','name with spaces@example.test'])
def test_signup_rejects_invalid_email_without_creating_account(client,email):
    api,store=client
    response=api.post('/api/v1/auth/signup',json={'username':'river','email':email,'password':PASSWORD})
    assert response.status_code==422
    assert store.get_by_username('river') is None
    assert PASSWORD not in response.text

def test_signup_normalizes_mixed_case_email_at_request_boundary(client):
    api,store=client
    response=api.post('/api/v1/auth/signup',json={'username':'river','email':'  Person@Example.Test  ','password':PASSWORD})
    assert response.status_code==201
    assert store.get_by_username('river').email=='person@example.test'

def test_password_policy_uses_normalized_email_identity(client):
    api,store=client
    response=api.post('/api/v1/auth/signup',json={'username':'river','email':'  Forest@Example.Test  ','password':PASSWORD})
    assert response.status_code==422
    assert store.get_by_username('river') is None
