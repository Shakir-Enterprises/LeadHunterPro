"""Actual send identity survives mutable campaigns/accounts; no transport calls."""
from types import SimpleNamespace
import sqlite3

import pytest

from app.api.v1 import campaigns as api
from app.api.v1 import email_accounts as accounts_api
from app.campaigns.store import CampaignStore
from fastapi import HTTPException


STAMP = "2026-11-13T12:00:00+00:00"


def campaign(store, owner="u1", account=59, email="lead@example.test"):
    return store.create(owner, account_id=account, name="Sender evidence", subject="subject",
                        body="body", emails=[email], start_at=STAMP)


@pytest.fixture
def store(tmp_path):
    return CampaignStore(str(tmp_path / "campaigns.db"))


def send_id(store, c, owner="u1"):
    return store.sends(c["id"], owner)[0]["id"]


def saved(store, table):
    with sqlite3.connect(store._db_path) as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute(f"SELECT * FROM {table}").fetchone())


def test_actual_sender_snapshot_survives_campaign_change_and_account_deletion(store):
    c = campaign(store)
    sid = send_id(store, c)
    store.mark_sent(sid, subject="accepted", sent_at=STAMP, account_id=38, body="accepted body",
                    sender_email="original@example.test", sender_name="Original", sender_provider="smtp")
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE campaigns SET account_id=62 WHERE id=?", (c["id"],))
    result = api._campaign_detail(store, c["id"], SimpleNamespace(id="u1"), {62: "new@example.test"})
    row = result["sends"][0]
    assert (row["account_id"], row["sender_email"], row["sender_source"], row["sender_deleted"]) == (
        38, "original@example.test", "send_snapshot", True)
    for table in ("campaign_sends", "sent_emails", "campaign_recipient_history"):
        identity = saved(store, table)
        assert identity["account_id"] == 38
        assert identity["sender_email"] == "original@example.test"
        assert identity["sender_name"] == "Original"
        assert identity["sender_provider"] == "smtp"


@pytest.mark.parametrize("original", [0, 38])
def test_legacy_missing_sender_never_becomes_current_campaign_account(store, original):
    c = campaign(store)
    sid = send_id(store, c)
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE campaign_sends SET state='sent', sent_at=?, account_id=? WHERE id=?",
                     (STAMP, original, sid))
    row = api._campaign_detail(store, c["id"], SimpleNamespace(id="u1"), {59: "current@example.test"})["sends"][0]
    assert row["account_id"] == original
    assert row["sender_email"] == ""
    assert row["sender_source"] == "unknown"
    assert row["sender_deleted"] is (original == 38)
    assert store.initial_sender(c["id"], "lead@example.test") == original


def test_replay_cannot_rewrite_send_archive_or_recipient_identity(store):
    c = campaign(store)
    sid = send_id(store, c)
    store.mark_sent(sid, subject="first", sent_at=STAMP, account_id=38, body="first body",
                    sender_email="first@example.test", sender_provider="smtp")
    before = {table: saved(store, table) for table in ("campaign_sends", "sent_emails", "campaign_recipient_history")}
    store.mark_failed(sid, error="later rejection")
    store.mark_sent(sid, subject="replacement", sent_at="2026-11-14T12:00:00+00:00", account_id=59,
                    body="replacement body", sender_email="replacement@example.test")
    for table in ("sent_emails", "campaign_recipient_history"):
        assert saved(store, table) == before[table]
    row = saved(store, "campaign_sends")
    for key in ("account_id", "sent_at", "subject", "sender_email", "sender_source"):
        assert row[key] == before["campaign_sends"][key]
    assert row["state"] == "failed"


def test_disconnect_metadata_is_exact_owned_and_weaker_than_snapshot(store):
    first = campaign(store)
    store.mark_sent(send_id(store, first), subject="old", sent_at=STAMP, account_id=38)
    other = campaign(store, owner="u2", email="other@example.test")
    store.mark_sent(send_id(store, other, "u2"), subject="other", sent_at=STAMP, account_id=38)
    snap = campaign(store, email="snapshot@example.test")
    store.mark_sent(send_id(store, snap), subject="snapshot", sent_at=STAMP, account_id=38,
                    sender_email="actual-before-change@example.test")
    store.preserve_sender_metadata("u1", 38, email="current-at-disconnect@example.test", name="Known", provider="google")
    row = store.sends(first["id"], "u1")[0]
    assert (row["sender_email"], row["sender_source"]) == ("current-at-disconnect@example.test", "account_metadata_at_disconnect")
    assert store.sends(other["id"], "u2")[0]["sender_email"] == ""
    assert store.sends(snap["id"], "u1")[0]["sender_email"] == "actual-before-change@example.test"
    api._resolve_sender(row, {})
    assert row["sender_deleted"] is True
    assert row["sender_source"] == "account_metadata_at_disconnect"


def test_current_exact_account_email_is_never_claimed_as_send_snapshot():
    row = {"account_id": 38}
    api._resolve_sender(row, {38: "changed@example.test", 59: "campaign@example.test"})
    assert row["sender_email"] == "changed@example.test"
    assert row["sender_source"] == "current_account_metadata"


def test_pending_sender_is_explicitly_planned(store):
    c = campaign(store)
    row = api._campaign_detail(store, c["id"], SimpleNamespace(id="u1"), {59: "planned@example.test"})["sends"][0]
    assert row["sender_email"] == "planned@example.test"
    assert row["sender_source"] == "planned_account"


def test_all_history_surfaces_keep_failed_after_accepted_send_identity(store):
    c = campaign(store)
    sid = send_id(store, c)
    store.mark_sent(sid, subject="accepted", sent_at=STAMP, account_id=38,
                    sender_email="accepted@example.test", sender_provider="smtp")
    store.mark_failed(sid, error="later delivery failure")
    activity = store.activity_for_user("u1")[0]
    page = store.explore_activity("u1", account_id=38)
    timeline = store.recipient_history(sid, "u1")["sends"][0]
    assert page["total"] == 1
    for row in (activity, page["rows"][0], timeline, page["by_account"][0]):
        assert (row["account_id"], row["sender_email"], row["sender_source"]) == (38, "accepted@example.test", "send_snapshot")
    assert store.explore_activity("u1", account_id=59)["total"] == 0
    assert store.recipient_history(sid, "u2") is None
    assert store.activity_for_user("u2") == []


def test_same_account_changed_address_has_truthful_distinct_history_totals(store):
    for index, address in enumerate(("before@example.test", "after@example.test")):
        c = campaign(store, email=f"lead{index}@example.test")
        store.mark_sent(send_id(store, c), subject="sent", sent_at=STAMP, account_id=38, sender_email=address)
    totals = store.explore_activity("u1")["by_account"]
    assert {row["sender_email"] for row in totals} == {"before@example.test", "after@example.test"}
    assert sum(row["count"] for row in totals) == 2


def test_disconnection_preserves_history_before_deleting_credentials(store, monkeypatch):
    c = campaign(store)
    store.mark_sent(send_id(store, c), subject="old", sent_at=STAMP, account_id=38)
    deleted = []

    def delete(aid, uid):
        assert store.sends(c["id"], uid)[0]["sender_source"] == "account_metadata_at_disconnect"
        deleted.append(aid)
        return True

    monkeypatch.setattr(accounts_api, "get_email_store", lambda: SimpleNamespace(
        get_credentials=lambda aid, uid: {"email": "known@example.test", "provider": "smtp"} if aid == 38 else None,
        delete=delete))
    monkeypatch.setattr(api, "_store_for", lambda tenant: store, raising=False)
    import app.campaigns.store as store_module
    monkeypatch.setattr(store_module, "get_campaign_store", lambda: store)
    monkeypatch.setattr(accounts_api, "get_activity", lambda: SimpleNamespace(record=lambda *args, **kwargs: None))
    user = SimpleNamespace(id="u1", username="test", tenant_id=None)
    assert accounts_api.disconnect(38, user)["deleted"]
    assert deleted == [38]
    with pytest.raises(HTTPException) as exc:
        accounts_api.disconnect(999, user)
    assert exc.value.status_code == 404
    assert deleted == [38]


def test_migration_is_additive_and_repeatable(store):
    c = campaign(store)
    store.mark_sent(send_id(store, c), subject="old", sent_at=STAMP, account_id=38)
    before = saved(store, "campaign_sends")
    CampaignStore(store._db_path)
    assert saved(store, "campaign_sends") == before


def test_legacy_schema_adds_empty_snapshot_columns_without_inventing_email(store):
    c = campaign(store)
    store.mark_sent(send_id(store, c), subject="legacy", sent_at=STAMP, account_id=38)
    with sqlite3.connect(store._db_path) as conn:
        for table in ("campaign_sends", "sent_emails", "campaign_recipient_history"):
            for column in ("sender_email", "sender_name", "sender_provider", "sender_source"):
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    migrated = CampaignStore(store._db_path)
    for table in ("campaign_sends", "sent_emails", "campaign_recipient_history"):
        row = saved(migrated, table)
        assert row["account_id"] == 38
        assert row["sender_email"] == row["sender_source"] == ""


@pytest.mark.parametrize("provider", ["google", "smtp"])
def test_scheduler_captures_actual_transport_from_address(tmp_path, monkeypatch, provider):
    from tests.campaigns.test_multiaccount_ai import _setup, _make_campaign
    from app.email_accounts import google, smtp
    ctx = _setup(tmp_path, monkeypatch, accounts=1)
    c = _make_campaign(ctx, emails=["lead@example.test"])
    transport = []

    def accepted(*args, **kwargs):
        transport.append(kwargs)
        return {"id": "fake-accepted"}

    if provider == "smtp":
        original = ctx["email_store"].get_credentials

        def credentials(aid, uid):
            creds = original(aid, uid)
            if creds:
                creds.update(provider="smtp", email="actual-smtp@example.test", display_name="Actual SMTP",
                             smtp_host="unused.example.test", smtp_port=465, smtp_security="ssl",
                             smtp_username="unused", smtp_password="fake-unused")
            return creds

        monkeypatch.setattr(ctx["email_store"], "get_credentials", credentials)
        monkeypatch.setattr(smtp, "send_smtp", accepted)
    else:
        monkeypatch.setattr(google, "send_gmail", accepted)
    result = ctx["sched"].run_once()
    assert result["sent"] == 1 and len(transport) == 1
    row = ctx["store"].sends(c["id"], ctx["user"].id)[0]
    assert row["sender_email"] == transport[0]["from_email"]
    assert row["sender_provider"] == provider
    assert row["sender_source"] == "send_snapshot"


def test_simulation_never_records_an_actual_sender_snapshot(tmp_path, monkeypatch):
    from tests.campaigns.test_multiaccount_ai import _setup, _make_campaign
    from app.email_accounts import google
    ctx = _setup(tmp_path, monkeypatch, accounts=1)
    c = _make_campaign(ctx, emails=["lead@example.test"])
    monkeypatch.setattr(google, "send_gmail", lambda *args, **kwargs: {"id": "dry-run", "dry_run": True})
    result = ctx["sched"].run_once()
    assert result["sent"] == 0 and result["simulated"] == 1
    row = ctx["store"].sends(c["id"], ctx["user"].id)[0]
    assert row["sent_at"] == row["sender_email"] == row["sender_source"] == ""




def test_reconnected_same_email_new_account_id_cannot_reattribute_original(store):
    c = campaign(store)
    store.mark_sent(send_id(store, c), subject="old", sent_at=STAMP, account_id=38,
                    sender_email="same@example.test")
    row = api._campaign_detail(store, c["id"], SimpleNamespace(id="u1"), {59: "same@example.test"})["sends"][0]
    assert row["account_id"] == 38 and row["sender_deleted"]
    assert row["sender_source"] == "send_snapshot"


def test_candidate_dormant_postgres_blocks_before_any_scheduler_side_effect():
    from app.campaigns.scheduler import CampaignScheduler
    class UnsupportedStore:
        def __getattr__(self, name):
            if name == "supports_sender_provenance":
                raise AttributeError(name)
            pytest.fail(f"Unsupported store touched: {name}")
    stats = CampaignScheduler(UnsupportedStore(), None, None).run_once()
    assert stats["sent"] == 0 and stats["blocked"] == stats["sender_provenance_unsupported"] == 1
