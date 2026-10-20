from datetime import datetime, timedelta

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
    db.set_setting(config.SETTING_FREQUENCY, config.FREQ_DAILY)
    db.set_setting(config.SETTING_MONTHLY_TARGET, 12)
    s = db.get_settings()
    assert s[config.SETTING_FREQUENCY] == config.FREQ_DAILY and s[config.SETTING_MONTHLY_TARGET] == 12
    assert s[config.SETTING_RUN_WEEKDAY] == 0 and s[config.SETTING_SEARCH_COMPANIES] is True


def test_default_niches_seeded_with_keywords(db):
    niches = {n["nazwa"]: n for n in db.list_niches()}
    assert set(niches) == set(config.TOPICS) | set(config.DEFAULT_INDUSTRY_NICHES)
    assert all(n["aktywna"] for n in niches.values())
    assert "sztuczna inteligencja" in niches["AI"]["slowa_kluczowe"] and niches["AI"]["typ"] == config.NICHE_TOPIC
    assert niches["Bankowość"]["typ"] == niches["Ubezpieczenia"]["typ"] == config.NICHE_INDUSTRY


def test_deleted_industry_niche_does_not_come_back(db_path):
    db = Database(db_path)
    bank = next(n for n in db.list_niches() if n["nazwa"] == "Bankowość")
    db.delete_niche(bank["id"])
    db.close()
    db = Database(db_path)
    assert "Bankowość" not in {n["nazwa"] for n in db.list_niches()}
    with pytest.raises(ValueError):
        db.add_niche("Leasing", typ="coś")
    nid = db.add_niche("Leasing", "leasing", typ=config.NICHE_INDUSTRY)
    db.update_niche(nid, typ=config.NICHE_TOPIC)
    assert next(n for n in db.list_niches() if n["id"] == nid)["typ"] == config.NICHE_TOPIC
    db.close()


def test_niches_crud(db):
    nid = db.add_niche("Fintech", "fintech, płatności; BLIK\nfintech")
    n = next(x for x in db.list_niches() if x["id"] == nid)
    assert n["slowa_kluczowe"] == ["fintech", "płatności", "BLIK"]
    with pytest.raises(ValueError):
        db.add_niche("fintech")  # bez względu na wielkość liter
    with pytest.raises(ValueError):
        db.add_niche("  ")
    db.update_niche(nid, aktywna=False, slowa_kluczowe=["płatności"])
    assert nid not in [x["id"] for x in db.list_niches(active_only=True)]
    with pytest.raises(ValueError):
        db.update_niche(nid, nazwa="AI")
    db.delete_niche(nid)
    assert nid not in [x["id"] for x in db.list_niches()]


def test_migration_from_legacy_topics_and_old_runs_table(db_path):
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE settings (klucz TEXT PRIMARY KEY, wartosc TEXT NOT NULL);
        INSERT INTO settings VALUES ('branze', '["AI", "Fintech"]');
        CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT,
            status TEXT NOT NULL, trigger TEXT, nowe INTEGER NOT NULL DEFAULT 0, zmienione INTEGER NOT NULL DEFAULT 0,
            api_calls INTEGER NOT NULL DEFAULT 0, tokens_in INTEGER NOT NULL DEFAULT 0,
            tokens_out INTEGER NOT NULL DEFAULT 0, koszt_usd REAL NOT NULL DEFAULT 0, etap TEXT,
            postep REAL NOT NULL DEFAULT 0, komunikat TEXT);
        INSERT INTO runs(started_at, status, trigger) VALUES ('2026-10-19T09:00:00+02:00', 'ok', 'harmonogram');
    """)
    conn.commit()
    conn.close()
    db = Database(db_path)
    niches = {n["nazwa"]: n["aktywna"] for n in db.list_niches()}
    assert niches["AI"] and niches["Fintech"] and not niches["HR"]  # wyłączone branże zostają wyłączone
    assert niches["Bankowość"]  # gotowe nisze-branże dochodzą też do starej bazy
    assert db.list_runs()[0]["zakres"] == config.SCOPE_FULL
    db.close()
    db = Database(db_path)  # migracja tylko raz
    assert len(db.list_niches()) == len(niches)
    db.close()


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
    hour_ago = datetime.now(WARSAW) - timedelta(hours=1)
    assert not db.has_successful_full_run_since(hour_ago)
    db.finish_run(rid, config.RUN_PARTIAL, nowe=2, api_calls=3, koszt_usd=0.01)
    assert db.has_successful_full_run_since(hour_ago)
    assert not db.has_successful_full_run_since(datetime.now(WARSAW) + timedelta(minutes=5))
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


def test_monthly_cost_includes_api_usage(db):
    rid = db.start_run(config.TRIGGER_MANUAL)
    db.finish_run(rid, config.RUN_OK, koszt_usd=0.10)
    db.record_api_usage("strona firmy: ACME", "claude-sonnet-5-5", 1000, 200, 0.03)
    assert db.monthly_cost() == pytest.approx(0.13)
    assert db.list_api_usage()[0]["cel"] == "strona firmy: ACME"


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
