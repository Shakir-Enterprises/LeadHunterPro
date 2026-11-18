import pytest
from app.core.config import Settings
from app.auth.models import UserStore

def configured(**changes):
    return Settings(_env_file=None,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_STORE_BACKEND='sqlite',LEADHUNTER_MULTI_TENANT_ENABLED=False,**changes)

@pytest.mark.parametrize('backend',['postgres','users:postgres','phone_leads:postgres','misspelled'])
def test_unsupported_storage_fails_before_workers_start(backend):
    with pytest.raises(ValueError,match='SQLite stores only'):
        Settings(_env_file=None,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_STORE_BACKEND=backend)

def test_tenant_flag_cannot_silently_use_shared_sqlite():
    with pytest.raises(ValueError,match='Multi-tenant mode is unavailable'):
        Settings(_env_file=None,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_STORE_BACKEND='sqlite',LEADHUNTER_MULTI_TENANT_ENABLED=True)

@pytest.mark.parametrize('backend',['','sqlite',' SQLite '])
def test_sqlite_selection_remains_compatible(backend):
    result=Settings(_env_file=None,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_STORE_BACKEND=backend)
    assert result.LEADHUNTER_MULTI_TENANT_ENABLED is False

@pytest.mark.parametrize('secret',['short-fixture-secret','leadhunter-dev-secret-change-in-production','replace-with-a-random-secret-at-least-32-characters'])
def test_live_mode_rejects_unconfigured_secret_without_disclosing_it(secret):
    with pytest.raises(ValueError,match='configured AUTH_SECRET_KEY') as error:
        Settings(_env_file=None,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_ENV='live',AUTH_SECRET_KEY=secret)
    assert secret not in str(error.value)

def test_live_mode_accepts_configured_secret_and_masks_it():
    secret='fixture-value-for-secret-validation-9b27104caf635e82'
    result=Settings(_env_file=None,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_ENV='live',AUTH_SECRET_KEY=secret)
    assert result.AUTH_SECRET_KEY==secret
    assert secret not in repr(result)

def test_offline_mode_retains_short_fake_credentials():
    result=Settings(_env_file=None,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_ENV='test',AUTH_SECRET_KEY='fake')
    assert result.AUTH_SECRET_KEY=='fake'

def test_first_admin_reads_bootstrap_from_env_file(tmp_path,monkeypatch,capsys):
    from app.core import config
    password='Seaside storms after summer!'
    env_file=tmp_path/'bootstrap.env'
    env_file.write_text('LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD='+password+'\n',encoding='utf-8')
    monkeypatch.delenv('LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD',raising=False)
    configured=Settings(_env_file=env_file,DATABASE_URL='sqlite:///:memory:',LEADHUNTER_ENV='test')
    monkeypatch.setattr(config,'settings',configured)
    users=UserStore(str(tmp_path/'users.db'))
    admin=users.ensure_admin()
    assert admin.is_admin
    assert users.verify_password(admin.username,password) is not None
    assert password not in repr(configured)
    output=capsys.readouterr()
    assert password not in output.out+output.err

def test_existing_admin_password_stays_unchanged_when_bootstrap_changes(tmp_path,monkeypatch):
    from app.core import config
    users=UserStore(str(tmp_path/'users.db'))
    admin=users.ensure_admin(password='Seaside storms after summer!')
    before=admin.password_hash
    monkeypatch.setenv('LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD','short')
    monkeypatch.setattr(config.settings,'LEADHUNTER_ADMIN_BOOTSTRAP_PASSWORD','also short')
    assert users.ensure_admin().password_hash==before
