import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import config
import run_agent
from database import Database

APP = str(Path(__file__).resolve().parent.parent / "dashboard.py")
TAB_LABELS = ["🔥 Dzisiaj", "🆕 Nowe", "🔄 Zmiany", "📅 Najbliższe 7 dni", "🗓️ Wszystkie nadchodzące",
              "🎤 Udział klientów jako prelegentów",
              "❓ Zapowiedzi bez daty", "📚 Historia firmy", "⚙️ Ustawienia"]


@pytest.fixture
def app(db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "DEMO_DB_PATH", db_path)

    def make(demo: bool = False):
        monkeypatch.setattr(sys, "argv", ["dashboard.py"] + (["--demo"] if demo else []))
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        return at

    return make


@pytest.fixture
def popen_calls(monkeypatch):
    calls = []
    real_popen = subprocess.Popen

    def fake_popen(cmd, *args, **kw):
        if any("run_agent.py" in str(c) for c in cmd):  # przebieg w tle — tylko zapisujemy argumenty
            calls.append([str(c) for c in cmd])
            return None
        return real_popen(cmd, *args, **kw)  # np. status harmonogramu

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    return calls


def _submit(at, label):
    next(b for b in at.button if b.label == label).click().run()


def _all_text(at) -> str:
    parts = [m.value for m in at.markdown] + [i.value for i in at.info] + [w.value for w in at.warning]
    parts += [c.value for c in at.caption]
    return "\n".join(str(p) for p in parts)


def test_empty_database(app):
    at = app()
    assert not at.exception
    assert [t.label for t in at.tabs] == TAB_LABELS
    assert any("Baza jest pusta" in i.value for i in at.info)
    assert at.button(key="search_now") is not None  # „Szukaj teraz” w nagłówku
    assert "Trafne webinary w tym miesiącu: 0 / 10" in _all_text(at)


def test_filters_work_on_empty_database(app):
    at = app()
    at.text_input(key="f_szukaj").input("ai").run()
    at.toggle(key="f_nietrafne").set_value(True).run()
    at.slider(key="f_min_nb").set_value(3).run()
    assert not at.exception


def test_populated_dashboard(app, db_path):
    assert run_agent.main(["--dry-run", "--db", str(db_path)]) == 0
    at = app()
    assert not at.exception
    text = _all_text(at)
    db = Database(db_path)
    count = db.monthly_relevant_count()
    db.close()
    assert f"Trafne webinary w tym miesiącu: {count} / 10" in text
    assert "Wyszukiwarka internetowa" in text  # błąd źródła widoczny w nagłówku
    assert "PyData Online: LLM w produkcji" in text  # wydarzenie z wyników wyszukiwania internetowego
    assert "GenAI w praktyce" in text  # za 8 dni (LinkedIn) — widoczne w „Wszystkie nadchodzące”
    assert "ERP w chmurze" in text  # wydarzenie dzisiejsze
    assert "Social media dla e-commerce" not in text  # nietrafne ukryte domyślnie

    at.toggle(key="f_nietrafne").set_value(True).run()
    assert "Social media dla e-commerce" in _all_text(at)

    at.text_input(key="f_szukaj").input("pydata").run()
    assert not at.exception
    text = _all_text(at)
    assert "PyData Online: LLM w produkcji" in text and "ERP w chmurze" not in text

    for key in ("f_firmy", "f_tematyka", "f_statusy"):
        assert at.multiselect(key=key) is not None


def test_save_clients_diff(db_path, monkeypatch):
    import importlib
    import sys

    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(sys, "argv", ["dashboard.py"])
    db = Database(db_path)
    clients = db.list_clients()
    db.close()
    sys.modules.pop("dashboard", None)
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()  # sanity: moduł działa
    dash = importlib.import_module("dashboard")
    before = pd.DataFrame([{"id": c["id"], "nazwa": c["nazwa"], "branza": c["branza"], "strony_www": ", ".join(c["strony_www"]),
                            "linkedin_url": c["linkedin_url"], "aktywny": True} for c in clients])
    after = before.iloc[1:].copy()
    after.loc[after.index[0], "aktywny"] = False
    after = pd.concat([after, pd.DataFrame([{"id": None, "nazwa": "Nowy Klient", "branza": "IT",
                                             "strony_www": "https://nowy.pl/webinary", "linkedin_url": "", "aktywny": True}])])
    msg = dash.save_clients(before, after)
    assert "dodano 1" in msg and "usunięto 1" in msg
    db = Database(db_path)
    names = {c["nazwa"]: c for c in db.list_clients()}
    db.close()
    assert clients[0]["nazwa"] not in names and names["Nowy Klient"]["strony_www"] == ["https://nowy.pl/webinary"]
    assert names[clients[1]["nazwa"]]["aktywny"] is False


def test_add_niche_from_dashboard(app, db_path, popen_calls):
    at = app()
    at.text_input(key="an_nazwa").input("Fintech")
    at.text_input(key="an_slowa").input("płatności, BLIK")
    _submit(at, "Dodaj niszę")
    assert not at.exception
    db = Database(db_path)
    niche = next(n for n in db.list_niches() if n["nazwa"] == "Fintech")
    db.close()
    assert niche["slowa_kluczowe"] == ["Fintech", "płatności", "BLIK"] and niche["aktywna"]
    assert any("Dodano niszę Fintech" in s.value for s in at.success)
    at.button(key="search_just_added").click().run()  # „Szukaj teraz: Fintech”
    assert popen_calls and popen_calls[-1][-2:] == ["--niche", "Fintech"]


def test_add_company_with_demo_finder_and_accept(app, db_path):
    at = app(demo=True)
    at.text_input(key="ac_nazwa").input("Bank Nowy")
    at.text_input(key="ac_branza").input("bankowość")
    _submit(at, "Dodaj firmę")
    assert not at.exception
    assert any("Podpowiedź dla Bank Nowy" in m.value for m in at.markdown)
    at.button(key="finder_accept").click().run()
    db = Database(db_path)
    client = next(c for c in db.list_clients() if c["nazwa"] == "Bank Nowy")
    db.close()
    assert client["strony_www"] == ["https://www.bank-nowy.pl/wydarzenia/"]
    assert client["linkedin_url"] == "https://www.linkedin.com/company/bank-nowy/"


def test_add_company_duplicate_is_rejected(app):
    at = app()
    at.text_input(key="ac_nazwa").input("Comarch")
    at.checkbox(key="ac_find").uncheck()
    _submit(at, "Dodaj firmę")
    assert any("już jest na liście" in e.value for e in at.error)


def test_search_now_with_scope(app, popen_calls):
    at = app()
    at.selectbox(key="search_scope").select("Nisza: AI").run()
    at.button(key="search_now").click().run()
    assert not at.exception
    assert popen_calls[-1][-3:] == ["--force", "--niche", "AI"]
    at2 = app()
    at2.button(key="search_now").click().run()
    assert popen_calls[-1][-1] == "--force"  # pełny przebieg


def test_schedule_settings_saved(app, db_path):
    at = app()
    at.radio[0].set_value(config.FREQ_WEEKLY)
    next(sb for sb in at.selectbox if sb.label.startswith("W który dzień")).select_index(4)  # piątek
    _submit(at, "💾 Zapisz harmonogram")
    db = Database(db_path)
    assert db.get_setting(config.SETTING_RUN_WEEKDAY) == 4 and db.get_setting(config.SETTING_FREQUENCY) == config.FREQ_WEEKLY
    db.close()
    assert any("piątek" in c.value for c in at.caption)


def test_add_industry_niche_from_dashboard(app, db_path):
    at = app()
    at.text_input(key="an_nazwa").input("Leasing")
    at.text_input(key="an_slowa").input("leasing, flota")
    at.radio(key="an_typ").set_value(config.NICHE_INDUSTRY)
    _submit(at, "Dodaj niszę")
    assert not at.exception
    db = Database(db_path)
    niche = next(n for n in db.list_niches() if n["nazwa"] == "Leasing")
    db.close()
    assert niche["typ"] == config.NICHE_INDUSTRY


def test_save_niches_keeps_types(db_path, monkeypatch):
    import importlib

    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(sys, "argv", ["dashboard.py"])
    sys.modules.pop("dashboard", None)
    dash = importlib.import_module("dashboard")
    db = Database(db_path)
    niches = db.list_niches()
    db.close()
    before = pd.DataFrame([{"id": n["id"], "aktywna": n["aktywna"], "nazwa": n["nazwa"],
                            "typ": config.NICHE_TYPE_LABELS[n["typ"]], "slowa_kluczowe": ", ".join(n["slowa_kluczowe"])}
                           for n in niches])
    after = before.copy()
    ai = after.index[after["nazwa"] == "AI"][0]
    after.loc[ai, "typ"] = config.NICHE_TYPE_LABELS[config.NICHE_INDUSTRY]
    dash.save_niches(before, after)
    db = Database(db_path)
    types = {n["nazwa"]: n["typ"] for n in db.list_niches()}
    db.close()
    assert types["AI"] == config.NICHE_INDUSTRY and types["Bankowość"] == config.NICHE_INDUSTRY
    assert types["Cloud"] == config.NICHE_TOPIC


def test_past_events_hidden_by_default_and_cleanup(app, db_path):
    db = Database(db_path)
    db.insert_event({"dedup_key": "old", "firma": "X", "tytul": "Stary webinar 2016", "first_seen": "2026-10-01T09:00:00+02:00",
                     "last_seen": "2026-10-01T09:00:00+02:00", "data_start": "2016-05-12T10:00:00+02:00", "trafne": 1,
                     "klient_prelegentem": 1, "klient_nazwa": "Comarch", "tematyka": ["AI"]})
    db.close()
    at = app()
    assert "Stary webinar 2016" not in _all_text(at)  # minione ukryte, także w „Udział klientów”
    at.multiselect(key="f_statusy").select(config.STATUS_MINIONE).run()
    assert "Stary webinar 2016" in _all_text(at)
    at.checkbox(key="cleanup_confirm").check().run()
    at.button(key="cleanup_run").click().run()
    assert not at.exception
    db = Database(db_path)
    assert db.list_events() == [] and db.list_clients()
    db.close()


def test_new_toggles_saved(app, db_path):
    at = app()
    toggles = {t.label: t for t in at.toggle}
    next(t for l, t in toggles.items() if l.startswith("Tylko webinary")).set_value(False)
    next(t for l, t in toggles.items() if l.startswith("Szukaj też na LinkedIn")).set_value(False)
    _submit(at, "💾 Zapisz ustawienia")
    db = Database(db_path)
    assert db.get_setting(config.SETTING_ONLY_WEBINARS) is False and db.get_setting(config.SETTING_LINKEDIN_SEARCH) is False
    db.close()
