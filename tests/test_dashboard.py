from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import config
import run_agent
from database import Database

APP = str(Path(__file__).resolve().parent.parent / "dashboard.py")
TAB_LABELS = ["🔥 Dzisiaj", "🆕 Nowe", "🔄 Zmiany", "📅 Najbliższe 7 dni", "🎤 Udział klientów jako prelegentów",
              "❓ Zapowiedzi bez daty", "📚 Historia firmy", "⚙️ Ustawienia"]


@pytest.fixture
def app(db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", db_path)

    def make():
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        return at

    return make


def _all_text(at) -> str:
    parts = [m.value for m in at.markdown] + [i.value for i in at.info] + [w.value for w in at.warning]
    parts += [c.value for c in at.caption]
    return "\n".join(str(p) for p in parts)


def test_empty_database(app):
    at = app()
    assert not at.exception
    assert [t.label for t in at.tabs] == TAB_LABELS
    assert any("Baza jest pusta" in i.value for i in at.info)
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
    assert "Konferencje Bankowe" in text  # niedostępne źródło widoczne w nagłówku
    assert "ERP w chmurze" in text  # wydarzenie dzisiejsze
    assert "Social media dla e-commerce" not in text  # nietrafne ukryte domyślnie

    at.toggle(key="f_nietrafne").set_value(True).run()
    assert "Social media dla e-commerce" in _all_text(at)

    at.text_input(key="f_szukaj").input("pydata").run()
    assert not at.exception
    text = _all_text(at)
    assert "PyData Warsaw: LLM w produkcji" in text and "ERP w chmurze" not in text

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
