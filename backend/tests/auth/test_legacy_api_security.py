from types import SimpleNamespace
import re
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from app.api.v1.router import api_router
from app.api.v1 import company
from app.auth import dependencies
from app.auth.jwt import create_access_token
from app.auth.models import UserStore
from app.database.session import get_db

LEGACY_PREFIXES = ('/api/v1/companies','/api/v1/contacts','/api/v1/research','/api/v1/leadership',
                   '/api/v1/email/','/api/v1/discovery','/api/v1/source-intelligence','/api/v1/connectors','/api/v1/database')

def test_every_legacy_shared_data_route_requires_administrator(api):
    client,calls,_=api
    document=client.app.openapi()
    routes=[(path,method) for path,methods in document['paths'].items() if any(path.startswith(prefix) for prefix in LEGACY_PREFIXES) for method in methods if method in {'get','post','put','patch','delete'}]
    assert len(routes)>=12
    for path,method in routes:
        path=re.sub(r'\{[^}]+\}','1',path)
        assert client.request(method,path,json={}).status_code==401,(method,path)
    assert calls==[]

@pytest.fixture()
def api(tmp_path,monkeypatch):
    store=UserStore(str(tmp_path/'users.db'))
    member=store.create('member','member@example.test','Rainy mountains at sunrise!')
    admin=store.ensure_admin('administrator','Quiet forests after midnight!','admin@example.test')
    monkeypatch.setattr(dependencies,'_user_store',lambda:store)
    monkeypatch.setattr(dependencies.auth_settings,'get_settings',lambda:SimpleNamespace(auth_enabled=lambda:True))
    app=FastAPI();app.include_router(api_router)
    calls=[]
    def fake_db():
        calls.append('database');return object()
    app.dependency_overrides[get_db]=fake_db
    monkeypatch.setattr(company.service,'get_companies',lambda db:[])
    tokens={role:create_access_token(user.id,user.is_admin) for role,user in [('member',member),('admin',admin)]}
    return TestClient(app,raise_server_exceptions=False),calls,tokens

@pytest.mark.parametrize('method,path,payload',[
    ('get','/api/v1/companies/',None),('post','/api/v1/companies/',{}),
    ('get','/api/v1/contacts/',None),('post','/api/v1/contacts/',{}),
    ('post','/api/v1/research/',{}),('post','/api/v1/research/1/summary',None),
    ('get','/api/v1/database',None),('get','/api/v1/discovery/companies?industry=roofing&location=Texas',None),
])
def test_anonymous_legacy_request_stops_before_handler(api,method,path,payload):
    client,calls,_=api
    response=client.request(method,path,json=payload)
    assert response.status_code==401
    assert calls==[]

def test_regular_user_cannot_read_shared_legacy_records(api):
    client,calls,tokens=api
    assert client.get('/api/v1/companies/',headers={'Authorization':'Bearer '+tokens['member']}).status_code==403
    assert calls==[]

def test_admin_keeps_legacy_access(api):
    client,calls,tokens=api
    response=client.get('/api/v1/companies/',headers={'Authorization':'Bearer '+tokens['admin']})
    assert response.status_code==200
    assert response.json()==[]
    assert calls==['database']

def test_public_auth_health_remain_public(api):
    client,_,_=api
    assert client.get('/api/v1/health').status_code==200
    assert client.get('/api/v1/auth/mode').status_code==200
