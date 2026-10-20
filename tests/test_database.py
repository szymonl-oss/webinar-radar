from datetime import datetime

import pytest

import config
from database import Database
from dates import WARSAW, now_iso


@pytest.fixture
def db(db_path):
    d = Database(db_path)
    yield d
    d.close()


def _event(key="k1", **kw):
    base = dict(dedup_key=key, firma="ACME", tytul="Webinar AI", first_seen=now_iso(), last_seen=now_iso(),
                prowadzacy=["Jan Kowalski"], tematyka=["AI"], zrodla=["https://a.pl"], trafne=True)
    base.update(kw)
    return base


def test_schema_and_wal(db):
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"events", "event_changes", "runs", "source_status", "target_clients", "settings", "page_hashes"} <= tables
    assert db.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    idx = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_events_dedup", "idx_events_data_start"} <= idx


def test_seed_defaults_once(db_path):
    db = Database(db_path)
    assert len(db.list_clients()) == len(config.COMPANIES)
    assert db.get_setting(config.SETTING_MONTHLY_TARGET) == 10
    for c in db.list_clients():
        db.delete_client(c["id"])
    db.close()
    db2 = Database(db_path)  # ponowne otwarcie nie przywraca usuniętych klientów
    assert db2.list_clients() == []
    db2.close()


def test_settings_roundtrip(db):
    db.set_setting(config.SETTING_TOPICS, ["AI", "Fintech"])
    db.set_setting(config.SETTING_MONTHLY_TARGET, 12)
    s = db.get_settings()
    assert s[config.SETTING_TOPICS] == ["AI", "Fintech"] and s[config.SETTING_MONTHLY_TARGET] == 12


def test_clients_crud(db):
    cid = db.add_client("Nowy Bank", "Finanse", "https://bank.pl/wydarzenia, https://bank.pl/webinary", None)
    c = next(x for x in db.list_clients() if x["id"] == cid)
    assert c["strony_www"] == ["https://bank.pl/wydarzenia", "https://bank.pl/webinary"] and c["aktywny"]
    db.update_client(cid, aktywny=False, branza="Bankowość")
    assert cid not in [x["id"] for x in db.list_clients(active_only=True)]
    with pytest.raises(ValueError):
        db.update_client(cid, hack="x")
    with pytest.raises(ValueError):
        db.add_client("  ")
    db.delete_client(cid)
    assert cid not in [x["id"] for x in db.list_clients()]


def test_events_json_and_changes(db):
    eid = db.insert_event(_event())
    ev = db.get_event_by_key("k1")
    assert ev["prowadzacy"] == ["Jan Kowalski"] and ev["trafne"] == 1
    db.update_event(eid, {"prowadzacy": ["Anna Nowak"]})
    db.add_change(eid, "prowadzacy", ["Jan Kowalski"], ["Anna Nowak"], None)
    ch = db.list_changes()
    assert ch[0]["tytul"] == "Webinar AI" and "Anna" in ch[0]["nowa_wartosc"]


def test_runs_and_if_needed_helpers(db):
    rid = db.start_run(config.TRIGGER_SCHEDULE)
    assert db.latest_run()["status"] == config.RUN_RUNNING
    today = now_iso()[:10]
    assert not db.has_successful_run_on(today)
    db.finish_run(rid, config.RUN_PARTIAL, nowe=2, api_calls=3, koszt_usd=0.01)
    assert db.has_successful_run_on(today)
    assert db.last_successful_run()["id"] == rid
    dry = db.start_run(config.TRIGGER_DRY_RUN)
    db.finish_run(dry, config.RUN_OK)
    assert db.last_successful_run(include_dry_run=False)["id"] == rid


def test_failed_sources_last_run(db):
    rid = db.start_run(config.TRIGGER_MANUAL)
    db.record_source_status(rid, "A", "https://a", True)
    db.record_source_status(rid, "B", "https://b", False, http_status=503, komunikat="Service Unavailable")
    db.finish_run(rid, config.RUN_PARTIAL)
    failed = db.failed_sources_last_run()
    assert [f["zrodlo"] for f in failed] == ["B"]


def test_monthly_relevant_count(db):
    now = datetime(2026, 10, 20, 12, tzinfo=WARSAW)
    db.insert_event(_event("a", first_seen="2026-10-02T09:00:00+02:00"))
    db.insert_event(_event("b", first_seen="2026-10-03T09:00:00+02:00", trafne=False))
    db.insert_event(_event("c", first_seen="2026-09-30T23:00:00+02:00"))
    assert db.monthly_relevant_count(now) == 1


def test_page_hash(db):
    assert db.get_page_hash("x") is None
    db.set_page_hash("x", "abc")
    db.set_page_hash("x", "def")
    assert db.get_page_hash("x") == "def"


def test_scoring_queue(db):
    eid = db.insert_event(_event(needs_scoring=1))
    db.insert_event(_event("nietrafne", trafne=False, needs_scoring=1))
    assert [e["id"] for e in db.events_to_score(10)] == [eid]
    db.save_score(eid, 4, "bo tak", "zapytaj o X")
    assert db.events_to_score(10) == [] and db.get_event(eid)["ocena_nb"] == 4
