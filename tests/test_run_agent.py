from datetime import datetime

import pytest

import config
import run_agent
from database import Database
from dates import WARSAW


@pytest.fixture
def db(db_path):
    d = Database(db_path)
    yield d
    d.close()


def _successful_run(db, trigger=config.TRIGGER_SCHEDULE, status=config.RUN_OK):
    rid = db.start_run(trigger)
    db.finish_run(rid, status)
    return rid


# --- --if-needed -----------------------------------------------------------------------------


def test_if_needed_before_run_hour(db):
    ok, reason = run_agent.should_run_today(db, datetime(2026, 10, 20, 8, 59, tzinfo=WARSAW))
    assert not ok and "przed" in reason


def test_if_needed_after_run_hour_without_run(db):
    ok, _ = run_agent.should_run_today(db, datetime(2026, 10, 20, 9, 0, tzinfo=WARSAW))
    assert ok


def test_if_needed_already_ran_today(db, monkeypatch):
    _successful_run(db, status=config.RUN_PARTIAL)
    today = run_agent.now_warsaw()
    ok, reason = run_agent.should_run_today(db, today.replace(hour=max(today.hour, config.RUN_HOUR)))
    assert not ok and "dziś" in reason


def test_if_needed_ignores_failed_and_dry_runs(db):
    rid = db.start_run(config.TRIGGER_SCHEDULE)
    db.finish_run(rid, config.RUN_ERROR)
    _successful_run(db, trigger=config.TRIGGER_DRY_RUN)
    now = run_agent.now_warsaw()
    ok, _ = run_agent.should_run_today(db, now.replace(hour=max(now.hour, config.RUN_HOUR)))
    assert ok


def test_main_if_needed_exits_zero_without_new_run(db_path, monkeypatch):
    db = Database(db_path)
    _successful_run(db)
    db.close()
    monkeypatch.setattr(run_agent, "now_warsaw", lambda: datetime.now(WARSAW).replace(hour=10))
    assert run_agent.main(["--if-needed", "--db", str(db_path)]) == 0
    db = Database(db_path)
    assert len(db.list_runs()) == 1
    db.close()


# --- blokada ---------------------------------------------------------------------------------


def test_lock_prevents_second_run(tmp_path):
    a = run_agent.RunLock(tmp_path / "x.lock")
    a.acquire()
    b = run_agent.RunLock(tmp_path / "x.lock")
    with pytest.raises(run_agent.AlreadyRunning):
        b.acquire()
    a.release()
    b.acquire()
    b.release()


def test_main_returns_locked_code(db_path, monkeypatch, tmp_path):
    lock_path = tmp_path / "busy.lock"
    monkeypatch.setattr(config, "LOCK_PATH", lock_path)
    holder = run_agent.RunLock()
    holder.acquire()
    try:
        assert run_agent.main(["--dry-run", "--db", str(db_path)]) == run_agent.EXIT_LOCKED
        assert run_agent.main(["--if-needed", "--force", "--dry-run", "--db", str(db_path)]) == 0
    finally:
        holder.release()


# --- przebiegi end-to-end --------------------------------------------------------------------


def test_dry_run_end_to_end_and_hash_skip(db_path):
    assert run_agent.main(["--dry-run", "--db", str(db_path)]) == 0
    db = Database(db_path)
    first = db.latest_run()
    events = db.list_events()
    assert first["trigger"] == config.TRIGGER_DRY_RUN and first["nowe"] >= 10 and first["api_calls"] > 0
    assert first["status"] == config.RUN_PARTIAL  # fixture symuluje jedno niedostępne źródło
    assert any(e["trafne"] == 0 for e in events) and any(e["klient_prelegentem"] for e in events)
    assert any(e["data_start"] is None for e in events)
    assert all(e["ocena_nb"] for e in events if e["trafne"])
    assert [f["zrodlo"] for f in db.failed_sources_last_run()] == ["Konferencje Bankowe"]
    db.close()

    assert run_agent.main(["--dry-run", "--db", str(db_path)]) == 0
    db = Database(db_path)
    second = db.latest_run()
    assert second["api_calls"] == 0 and second["nowe"] == 0  # niezmienione strony → zero wywołań modelu
    assert len(db.list_events()) == len(events)
    db.close()


def test_new_client_from_settings_is_scanned(db_path):
    db = Database(db_path)
    db.add_client("PyData Warsaw", "IT", ["https://www.meetup.com/find/?keywords=pydata"])
    db.close()
    assert run_agent.main(["--dry-run", "--db", str(db_path), "--company", "pydata warsaw"]) == 0
    db = Database(db_path)
    statuses = db.source_statuses(db.latest_run()["id"])
    assert [s["zrodlo"] for s in statuses] == ["PyData Warsaw"]
    ev = db.list_events()[0]
    assert ev["trafne"] == 1 and "PyData Warsaw" in ev["klient_nazwa"]
    db.close()


def test_unknown_company_is_error(db_path):
    assert run_agent.main(["--dry-run", "--db", str(db_path), "--company", "Nie Ma Takiej"]) == 1
    db = Database(db_path)
    assert db.latest_run()["status"] == config.RUN_ERROR
    db.close()


def test_missing_api_key_recorded_as_error(db_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(run_agent, "load_env", lambda: None)
    assert run_agent.main(["--force", "--db", str(db_path)]) == 1
    db = Database(db_path)
    run = db.latest_run()
    assert run["status"] == config.RUN_ERROR and "ANTHROPIC_API_KEY" in run["komunikat"]
    db.close()
