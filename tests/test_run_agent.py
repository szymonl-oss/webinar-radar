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


# --- --if-needed (domyślnie co tydzień, poniedziałek 9:00) ------------------------------------
# 19.10.2026 = poniedziałek, 20.10 = wtorek

MON_0859 = datetime(2026, 10, 19, 8, 59, tzinfo=WARSAW)
MON_0900 = datetime(2026, 10, 19, 9, 0, tzinfo=WARSAW)
TUE_0800 = datetime(2026, 10, 20, 8, 0, tzinfo=WARSAW)


def _run_at(db, when, trigger=config.TRIGGER_SCHEDULE, status=config.RUN_OK, zakres=config.SCOPE_FULL):
    rid = db.start_run(trigger, zakres)
    db.conn.execute("UPDATE runs SET started_at=? WHERE id=?", (when.isoformat(), rid))
    db.conn.commit()
    db.finish_run(rid, status)
    return rid


def test_weekly_runs_at_due_time(db):
    _run_at(db, datetime(2026, 10, 12, 9, 5, tzinfo=WARSAW))  # przebieg z poprzedniego tygodnia
    assert not run_agent.should_run_now(db, MON_0859)[0]  # przed terminem
    assert run_agent.should_run_now(db, MON_0900)[0]  # termin


def test_weekly_catch_up_after_missed_monday(db):
    _run_at(db, datetime(2026, 10, 12, 9, 5, tzinfo=WARSAW))
    ok, reason = run_agent.should_run_now(db, TUE_0800)  # komputer był wyłączony w poniedziałek
    assert ok and "19.10" in reason


def test_weekly_no_second_run_in_same_week(db):
    _run_at(db, datetime(2026, 10, 20, 8, 10, tzinfo=WARSAW))  # nadrobiony we wtorek
    for when in (datetime(2026, 10, 21, 9, 0, tzinfo=WARSAW), datetime(2026, 10, 25, 22, 0, tzinfo=WARSAW)):
        ok, reason = run_agent.should_run_now(db, when)
        assert not ok and "26.10" in reason


def test_narrow_failed_and_dry_runs_do_not_count(db):
    _run_at(db, MON_0900, zakres=config.SCOPE_COMPANY)
    _run_at(db, MON_0900, trigger=config.TRIGGER_DRY_RUN)
    _run_at(db, MON_0900, status=config.RUN_ERROR)
    assert run_agent.should_run_now(db, TUE_0800)[0]
    _run_at(db, MON_0900, status=config.RUN_PARTIAL)
    assert not run_agent.should_run_now(db, TUE_0800)[0]


def test_daily_frequency_and_custom_weekday(db):
    db.set_setting(config.SETTING_FREQUENCY, config.FREQ_DAILY)
    _run_at(db, MON_0900)
    assert not run_agent.should_run_now(db, TUE_0800)[0]  # wtorek przed 9:00, poniedziałek zrobiony
    assert run_agent.should_run_now(db, datetime(2026, 10, 20, 9, 0, tzinfo=WARSAW))[0]
    db.set_setting(config.SETTING_FREQUENCY, config.FREQ_WEEKLY)
    db.set_setting(config.SETTING_RUN_WEEKDAY, 4)  # piątek
    assert not run_agent.should_run_now(db, TUE_0800)[0]  # ostatni termin: pt 16.10, a przebieg był 19.10


def test_main_if_needed_exits_zero_without_new_run(db_path, monkeypatch):
    db = Database(db_path)
    _run_at(db, run_agent.now_warsaw())
    db.close()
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
    failed = db.failed_sources_last_run()
    assert [f["zrodlo"] for f in failed] == ["Wyszukiwarka internetowa"] and "Cybersecurity" in failed[0]["komunikat"]
    # 9 aktywnych nisz × (internet + LinkedIn) = 18 wyszukiwań, 1 z błędem
    assert "Internet: 17 wyszukiwań" in first["komunikat"] and "LinkedIn: 2" in first["komunikat"]
    assert "minione 1, nie-webinary" in first["komunikat"] and "bez daty z rokiem 1" in first["komunikat"]
    by_title = {e["tytul"]: e for e in events}
    # wydarzenia z internetu i LinkedIna zapisane wprost z wyników wyszukiwania (bez pobierania stron)
    assert by_title["GenAI w praktyce — LinkedIn Live"]["link_zapisy"].startswith("https://www.linkedin.com/events/")
    assert "LinkedIn (AI)" not in by_title["GenAI w praktyce — LinkedIn Live"]["zrodla"]  # źródło = adres, nie etykieta
    assert by_title["PyData Online: LLM w produkcji — webinar"]["klient_prelegentem"] == 1
    assert by_title["Chmura w bankowości 2026 — webinar"]["trafne"] == 1
    assert by_title["Kredyty hipoteczne 2027 — webinar"]["trafne"] == 0
    # tylko nadchodzące webinary: bez archiwum 2016, bez daty bez roku, bez konferencji/warsztatów
    for skipped in ("Bankowość mobilna — webinar archiwalny", "Webinar: Architektura mikroserwisów",
                    "Big Data Summit 2026", "AI Tour Warszawa: Copilot w przedsiębiorstwie",
                    "Azure Cost Optimization Workshop", "Warsztaty ceramiki dla początkujących"):
        assert skipped not in by_title
    statuses = db.source_statuses(first["id"])
    assert not any(s["zrodlo"] in ("Meetup (nisza: AI)", "Crossweb") for s in statuses)  # wyłączone agregatory
    db.close()

    assert run_agent.main(["--dry-run", "--db", str(db_path)]) == 0
    db = Database(db_path)
    second = db.latest_run()
    active_niches = len(db.list_niches(active_only=True))
    # niezmienione strony → zero wywołań ekstrakcji/oceny; zostaje tylko wyszukiwanie (internet + LinkedIn na niszę)
    assert second["api_calls"] == 2 * active_niches and second["nowe"] == 0
    assert len(db.list_events()) == len(events)
    db.close()


def test_new_client_from_settings_is_scanned(db_path):
    db = Database(db_path)
    db.add_client("PyData Warsaw", "IT", ["https://www.meetup.com/find/?keywords=pydata"])
    db.set_setting(config.SETTING_ONLY_WEBINARS, False)  # strona fixture'a to meetup stacjonarny
    db.close()
    assert run_agent.main(["--dry-run", "--db", str(db_path), "--company", "pydata warsaw"]) == 0
    db = Database(db_path)
    run = db.latest_run()
    statuses = db.source_statuses(run["id"])
    assert run["zakres"] == config.SCOPE_COMPANY
    assert [s["zrodlo"] for s in statuses] == ["PyData Warsaw", "Eventbrite (firma: PyData Warsaw)"]  # bez internetu
    ev = db.list_events()[0]
    assert ev["trafne"] == 1 and "PyData Warsaw" in ev["klient_nazwa"]
    db.close()


def test_niche_run_only_queries_that_niche(db_path):
    db = Database(db_path)
    db.add_niche("Fintech", "płatności")
    db.close()
    assert run_agent.main(["--dry-run", "--db", str(db_path), "--niche", "Fintech"]) == 0
    db = Database(db_path)
    run = db.latest_run()
    names = [s["zrodlo"] for s in db.source_statuses(run["id"])]
    assert run["zakres"] == config.SCOPE_NICHE and names == ["Eventbrite (nisza: Fintech)"]
    db.close()


def test_niche_run_searches_internet_for_that_niche_only(db_path):
    assert run_agent.main(["--dry-run", "--db", str(db_path), "--niche", "AI"]) == 0
    db = Database(db_path)
    run = db.latest_run()
    names = [s["zrodlo"] for s in db.source_statuses(run["id"])]
    titles = {e["tytul"] for e in db.list_events()}
    db.close()
    assert names == ["Eventbrite (nisza: AI)"] and "(Internet: 1, LinkedIn: 1)" in run["komunikat"]
    assert "GenAI w praktyce — LinkedIn Live" in titles and "Chmura w bankowości 2026 — webinar" not in titles


def test_web_search_can_be_disabled(db_path):
    db = Database(db_path)
    db.set_setting(config.SETTING_WEB_SEARCH, False)
    db.close()
    assert run_agent.main(["--dry-run", "--db", str(db_path)]) == 0
    db = Database(db_path)
    run = db.latest_run()
    db.close()
    assert "Internet:" not in (run["komunikat"] or "")


def test_linkedin_search_can_be_disabled(db_path):
    db = Database(db_path)
    db.set_setting(config.SETTING_LINKEDIN_SEARCH, False)
    db.close()
    assert run_agent.main(["--dry-run", "--db", str(db_path), "--niche", "AI"]) == 0
    db = Database(db_path)
    run = db.latest_run()
    titles = {e["tytul"] for e in db.list_events()}
    db.close()
    assert "LinkedIn" not in run["komunikat"] and "GenAI w praktyce — LinkedIn Live" not in titles


def test_retired_aggregators_disabled_in_existing_db(db_path):
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE settings (klucz TEXT PRIMARY KEY, wartosc TEXT NOT NULL)")
    conn.execute("""INSERT INTO settings VALUES ('aktywne_agregatory', '["Crossweb", "Eventbrite", "Meetup", "Konferencje Bankowe"]')""")
    conn.commit()
    conn.close()
    db = Database(db_path)
    assert db.get_setting(config.SETTING_AGGREGATORS) == ["Eventbrite"]
    db.set_setting(config.SETTING_AGGREGATORS, ["Eventbrite", "Crossweb"])  # użytkownik może włączyć ponownie
    db.close()
    db = Database(db_path)
    assert db.get_setting(config.SETTING_AGGREGATORS) == ["Eventbrite", "Crossweb"]
    db.close()


def test_company_and_niche_are_exclusive(db_path):
    with pytest.raises(SystemExit):
        run_agent.parse_args(["--company", "A", "--niche", "B"])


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
