"""Dashboard Streamlit — zastępuje e-maile z wynikami.

Uruchomienie:  streamlit run dashboard.py            (baza webinars.db)
               streamlit run dashboard.py -- --demo  (baza demo z `run_agent.py --dry-run`)
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st

import config
from company_finder import CompanyPages, FinderError, demo_company_pages, find_company_pages
from database import Database, clean_keywords
from dates import last_due_time, next_run_time, now_warsaw, parse_iso, time_status
from scheduler.status import scheduler_status

try:  # klucz API z .env (potrzebny do szukania stron firm z poziomu dashboardu)
    from dotenv import load_dotenv

    load_dotenv(config.BASE_DIR / ".env", override=False)
except ImportError:  # pragma: no cover
    pass

DEMO = "--demo" in sys.argv
DB_PATH = str(config.DEMO_DB_PATH if DEMO else config.DB_PATH)
CACHE_TTL_S = 30
STALE_RUN_AFTER = timedelta(hours=2)
WEEKDAYS = ["pon.", "wt.", "śr.", "czw.", "pt.", "sob.", "niedz."]
SORT_SCORE = "Ocena NB (najwyższe najpierw)"
SORT_DATE = "Data (najbliższe najpierw)"
INDUSTRY_NAMES: set[str] = set()  # nazwy nisz-branż (inny kolor odznaki); ustawiane w main()


# --- Dane ---------------------------------------------------------------------------------------


def open_db() -> Database:
    return Database(DB_PATH)


@st.cache_data(ttl=CACHE_TTL_S, show_spinner=False)
def load_data(db_path: str) -> dict[str, Any]:
    """Jednorazowy odczyt wszystkiego, czego potrzebuje widok (cache z krótkim TTL)."""
    db = Database(db_path)
    try:
        last_ok = db.last_successful_run(include_dry_run=DEMO)
        now = now_warsaw()
        events = db.list_events()
        changes = db.list_changes(now=now)
        changed_ids = {c["event_id"] for c in changes}
        last_run_id = last_ok["id"] if last_ok else None
        for e in events:
            e["status"] = time_status(e["data_start"], now)
            e[config.FLAG_NOWE] = last_run_id is not None and e["first_seen_run_id"] == last_run_id
            e[config.FLAG_ZMIENIONE] = e["id"] in changed_ids
        return {
            "events": events,
            "changes": changes,
            "last_ok": last_ok,
            "failed_sources": db.failed_sources_last_run(),
            "monthly_count": db.monthly_relevant_count(now),
            "monthly_cost": db.monthly_cost(now),
            "settings": db.get_settings(),
            "clients": db.list_clients(),
            "niches": db.list_niches(),
            "runs": db.list_runs(15),
            "api_usage": db.list_api_usage(10),
        }
    finally:
        db.close()


def refresh(message: str | None = None) -> None:
    """Czyści cache i przeładowuje widok; komunikat pokaże się po przeładowaniu."""
    if message:
        st.session_state["flash"] = message
    st.cache_data.clear()
    st.rerun()


# --- Formatowanie ------------------------------------------------------------------------------


def fmt_dt(iso: str | None, with_time: bool = True) -> str:
    dt = parse_iso(iso)
    if dt is None:
        return "brak daty"
    s = f"{WEEKDAYS[dt.weekday()]} {dt.strftime('%d.%m.%Y')}"
    return f"{s} {dt.strftime('%H:%M')}" if with_time else s


def render_event(e: dict[str, Any]) -> None:
    """Karta wydarzenia."""
    with st.container(border=True):
        badges = []
        if e.get(config.FLAG_NOWE):
            badges.append(":green-badge[🆕 nowe]")
        if e.get(config.FLAG_ZMIENIONE):
            badges.append(":orange-badge[🔄 zmienione]")
        if e.get(config.FLAG_KLIENT_PRELEGENTEM):
            badges.append(f":violet-badge[🎤 klient: {e.get('klient_nazwa')}]")
        elif e.get("klient_nazwa"):
            badges.append(f":blue-badge[🎯 klient: {e.get('klient_nazwa')}]")
        if not e.get(config.FLAG_TRAFNE):
            badges.append(":gray-badge[nietrafne]")
        for t in e.get("tematyka") or []:
            badges.append(f":blue-badge[🏦 {t}]" if t in INDUSTRY_NAMES else f":gray-badge[{t}]")

        when = fmt_dt(e.get("data_start"), with_time=bool(e.get("godzina_znana")))
        if e.get("data_start") and not e.get("godzina_znana"):
            when += " (godzina nieznana)"
        if e.get("strefa_zalozona") and e.get("godzina_znana"):
            when += " · strefa założona: Warszawa"
        role = f" ({e['rola_firmy']})" if e.get("rola_firmy") else ""
        st.markdown(f"🕒 **{when}** · {e.get('firma') or 'organizator nieznany'}{role}")
        st.markdown(f"#### {e['tytul']}")
        if badges:
            st.markdown(" ".join(badges))
        if e.get("prowadzacy"):
            st.markdown("**Prowadzący:** " + ", ".join(e["prowadzacy"]))
        if e.get("opis"):
            opis = e["opis"]
            st.caption(opis if len(opis) <= 400 else opis[:400] + "…")
        if e.get("ocena_nb"):
            stars = "★" * int(e["ocena_nb"]) + "☆" * (5 - int(e["ocena_nb"]))
            st.markdown(f"**Ocena NB:** {stars} ({e['ocena_nb']}/5) — {e.get('uzasadnienie_nb') or ''}")
            if e.get("haczyk_rozmowy"):
                st.markdown(f"💬 **Haczyk rozmowy:** {e['haczyk_rozmowy']}")
        elif e.get(config.FLAG_TRAFNE):
            st.caption("Ocena NB w następnym przebiegu.")
        links = []
        if e.get("link_zapisy"):
            links.append(f"[📝 Zapisy]({e['link_zapisy']})")
        for i, src in enumerate(e.get("zrodla") or []):
            links.append(f"[🔗 Źródło {i + 1}]({src})")
        if links:
            st.markdown(" · ".join(links))


def render_events(events: list[dict[str, Any]], empty: str) -> None:
    if not events:
        st.info(empty)
        return
    st.caption(f"Wydarzeń: {len(events)}")
    for e in events:
        render_event(e)


# --- Filtry ------------------------------------------------------------------------------------


def sidebar_filters(data: dict[str, Any]) -> dict[str, Any]:
    events = data["events"]
    st.sidebar.header("Filtry")
    firms = sorted({e["firma"] for e in events if e.get("firma")}, key=str.lower)
    topics = sorted({t for e in events for t in (e.get("tematyka") or [])} | {n["nazwa"] for n in data["niches"]},
                    key=str.lower)
    f = {
        "firmy": st.sidebar.multiselect("Firma", firms, key="f_firmy", placeholder="Wszystkie"),
        "tematyka": st.sidebar.multiselect("Tematyka", topics, key="f_tematyka", placeholder="Wszystkie"),
        "statusy": st.sidebar.multiselect("Status czasowy", config.TIME_STATUSES,
                                          format_func=lambda s: config.TIME_STATUS_LABELS[s], key="f_statusy",
                                          placeholder="Wszystkie bez minionych",
                                          help="Minione są domyślnie ukryte — wybierz „Minione”, żeby je zobaczyć."),
        "min_nb": st.sidebar.slider("Minimalna ocena NB", 0, 5,
                                    int(data["settings"].get(config.SETTING_MIN_NB) or 0), key="f_min_nb",
                                    help="0 = pokaż także nieocenione"),
        "szukaj": st.sidebar.text_input("Szukaj (tytuł, opis, prowadzący)", key="f_szukaj"),
        "nietrafne": st.sidebar.toggle("Pokaż też nietrafne", value=False, key="f_nietrafne"),
        "sort": st.sidebar.selectbox("Sortowanie", [SORT_SCORE, SORT_DATE], key="f_sort"),
    }
    return f


def apply_filters(events: list[dict[str, Any]], f: dict[str, Any], include_past: bool = False) -> list[dict[str, Any]]:
    q = (f["szukaj"] or "").strip().lower()
    out = []
    for e in events:
        if not f["nietrafne"] and not e.get(config.FLAG_TRAFNE):
            continue
        if f["firmy"] and e.get("firma") not in f["firmy"]:
            continue
        if f["tematyka"] and not set(f["tematyka"]) & set(e.get("tematyka") or []):
            continue
        if f["statusy"] and e["status"] not in f["statusy"]:
            continue
        if not f["statusy"] and not include_past and e["status"] == config.STATUS_MINIONE:
            continue  # minione domyślnie ukryte (widoczne po wybraniu „Minione” w filtrze)
        if f["min_nb"] and (e.get("ocena_nb") or 0) < f["min_nb"]:
            continue
        if q:
            hay = " ".join([e.get("tytul") or "", e.get("opis") or "", e.get("firma") or "",
                            " ".join(e.get("prowadzacy") or [])]).lower()
            if q not in hay:
                continue
        out.append(e)
    date_key = lambda e: e.get("data_start") or "9999"  # noqa: E731
    if f["sort"] == SORT_SCORE:
        out.sort(key=lambda e: (-(e.get("ocena_nb") or 0), date_key(e)))
    else:
        out.sort(key=date_key)
    return out


# --- Nagłówek ----------------------------------------------------------------------------------


def render_header(data: dict[str, Any]) -> None:
    title = "📡 New Business Webinar Radar" + ("  ·  :orange-badge[DEMO (dry-run)]" if DEMO else "")
    st.title(title)
    c1, c2 = st.columns([1, 2])
    last_ok = data["last_ok"]
    with c1:
        if last_ok:
            st.metric("Ostatni udany przebieg", fmt_dt(last_ok["finished_at"] or last_ok["started_at"]),
                      help=f"Przebieg #{last_ok['id']} ({last_ok['trigger']}), status: {last_ok['status']}")
        else:
            st.metric("Ostatni udany przebieg", "jeszcze nie było")
    with c2:
        target = max(1, int(data["settings"].get(config.SETTING_MONTHLY_TARGET) or config.MONTHLY_TARGET))
        count = data["monthly_count"]
        st.markdown(f"**Trafne webinary w tym miesiącu: {count} / {target}**")
        st.progress(min(1.0, count / target), text=f"{min(100, round(100 * count / target))}% celu miesięcznego")
    with st.container(border=True):
        search_panel(data)
    if data["failed_sources"]:
        lines = "\n".join(f"- **{s['zrodlo']}** — {s['komunikat'] or 'błąd'} ({s['url']})" for s in data["failed_sources"])
        st.warning(f"Niedostępne źródła w ostatnim przebiegu ({len(data['failed_sources'])}):\n\n{lines}")


# --- Zakładki ----------------------------------------------------------------------------------


def tab_changes(data: dict[str, Any], visible_ids: set[int]) -> None:
    changes = [c for c in data["changes"] if c["event_id"] in visible_ids]
    if not changes:
        st.info(f"Brak zmian w ostatnich {config.CHANGES_WINDOW_DAYS} dniach.")
        return
    rows = [{
        "Kiedy": fmt_dt(c["changed_at"]),
        "Wydarzenie": c["tytul"],
        "Firma": c["firma"],
        "Pole": config.FIELD_LABELS.get(c["pole"], c["pole"]),
        "Stara wartość": _pretty(c["stara_wartosc"]),
        "Nowa wartość": _pretty(c["nowa_wartosc"]),
    } for c in changes]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("Zmiana: stara → nowa wartość. Karty zmienionych wydarzeń poniżej.")
    by_id = {e["id"]: e for e in data["events"]}
    for eid in dict.fromkeys(c["event_id"] for c in changes):
        if eid in by_id:
            render_event(by_id[eid])


def _pretty(value: str | None) -> str:
    if value is None:
        return "—"
    if value.startswith("["):
        try:
            import json

            return ", ".join(json.loads(value)) or "—"
        except ValueError:
            return value
    return value


def tab_history(data: dict[str, Any], filtered: list[dict[str, Any]]) -> None:
    names = sorted({c["nazwa"] for c in data["clients"]} | {e["firma"] for e in data["events"] if e.get("firma")},
                   key=str.lower)
    if not names:
        st.info("Brak firm w bazie.")
        return
    firm = st.selectbox("Firma", names, key="hist_firma")
    since = (now_warsaw() - timedelta(days=config.HISTORY_DAYS)).isoformat()
    needle = firm.lower()
    hist = [e for e in filtered
            if (needle == (e.get("firma") or "").lower() or needle in (e.get("klient_nazwa") or "").lower())
            and (e.get("data_start") is None or e["data_start"] >= since)]
    hist.sort(key=lambda e: e.get("data_start") or "9999", reverse=True)
    render_events(hist, f"Brak wydarzeń firmy {firm} z ostatnich {config.HISTORY_DAYS} dni (przy obecnych filtrach).")


# --- Szukanie na żądanie -----------------------------------------------------------------------

SCOPE_ALL = "Wszystko (pełny przebieg)"
LAUNCH_TIMEOUT = timedelta(seconds=90)


def start_run_process(extra_args: list[str] | None = None) -> None:
    """Uruchamia `run_agent.py --force` w tle (niezależnie od dashboardu)."""
    cmd = [sys.executable, str(config.BASE_DIR / "run_agent.py"), "--force", *(extra_args or [])]
    if DEMO:
        cmd.append("--dry-run")
    kwargs: dict[str, Any] = {"cwd": str(config.BASE_DIR), "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                              "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def launch_search(extra_args: list[str] | None = None) -> None:
    """Startuje przebieg na żądanie i włącza odpytywanie postępu w nagłówku."""
    run = _latest_run_fresh()
    st.session_state["pending_after_id"] = run["id"] if run else 0
    st.session_state["launched_at"] = now_warsaw()
    start_run_process(extra_args)
    st.rerun()


def _latest_run_fresh() -> dict[str, Any] | None:
    db = open_db()
    try:
        return db.latest_run()
    finally:
        db.close()


def _is_running(run: dict[str, Any] | None) -> bool:
    if not run or run["status"] != config.RUN_RUNNING:
        return False
    started = parse_iso(run["started_at"])
    return started is not None and now_warsaw() - started < STALE_RUN_AFTER


def scope_options(data: dict[str, Any]) -> dict[str, list[str]]:
    """Etykieta zakresu → argumenty run_agent.py."""
    opts: dict[str, list[str]] = {SCOPE_ALL: []}
    for c in data["clients"]:
        if c["aktywny"]:
            opts[f"Firma: {c['nazwa']}"] = ["--company", c["nazwa"]]
    for n in data["niches"]:
        opts[f"Nisza: {n['nazwa']}"] = ["--niche", n["nazwa"]]
    return opts


def search_panel(data: dict[str, Any]) -> None:
    """„🔍 Szukaj teraz” — przebieg na żądanie poza harmonogramem, z postępem odświeżanym co 2 s."""
    latest = _latest_run_fresh()
    polling = _is_running(latest) or st.session_state.get("pending_after_id") is not None

    @st.fragment(run_every=2 if polling else None)
    def panel() -> None:
        run = _latest_run_fresh()
        pending = st.session_state.get("pending_after_id")
        if pending is not None:
            started_new = run is not None and run["id"] > pending
            if started_new and not _is_running(run):  # nowy przebieg zakończony → pełne odświeżenie danych
                del st.session_state["pending_after_id"]
                refresh(f"Przebieg #{run['id']} zakończony: {run['status']} · nowe {run['nowe']}, zmienione {run['zmienione']}")
            if not started_new and now_warsaw() - st.session_state["launched_at"] > LAUNCH_TIMEOUT:
                del st.session_state["pending_after_id"]
                st.error("Przebieg nie wystartował — sprawdź logs/agent.log (może trwa inny przebieg).")
            elif started_new:
                st.progress(float(run["postep"] or 0), text=f"🔍 Szukam… #{run['id']} ({run['zakres']}): {run['etap']}")
                st.caption("Możesz zamknąć dashboard — szukanie działa w tle.")
                return
            else:
                st.progress(0.0, text="🔍 Uruchamianie szukania…")
                return
        elif _is_running(run):  # przebieg z harmonogramu
            st.progress(float(run["postep"] or 0), text=f"🔍 Przebieg #{run['id']} w toku: {run['etap']}")
            st.session_state["pending_after_id"] = run["id"] - 1
            st.session_state["launched_at"] = now_warsaw()
            return

        opts = scope_options(data)
        c1, c2, c3 = st.columns([3, 1.2, 4], vertical_alignment="bottom")
        scope = c1.selectbox("Zakres szukania", list(opts), key="search_scope",
                             help="Wszystko = strony firm, agregatory i wyszukiwanie w internecie dla wszystkich "
                                  "aktywnych firm i nisz. Nisza = internet + agregatory dla tej niszy.")
        if c2.button("🔍 Szukaj teraz", type="primary", key="search_now", width="stretch"):
            launch_search(opts[scope])
        if run:
            icon = {config.RUN_OK: "✅", config.RUN_PARTIAL: "⚠️", config.RUN_ERROR: "❌"}.get(run["status"], "⏸️")
            c3.caption(f"{icon} Ostatnio: #{run['id']} {fmt_dt(run['started_at'])} ({run['trigger']}, {run['zakres']}) — "
                       f"**{run['status']}**, nowe {run['nowe']}, koszt ≈ ${run['koszt_usd']:.4f}")
            if run["status"] == config.RUN_RUNNING:
                c3.caption("Przebieg bez postępu od ponad 2 godzin — prawdopodobnie został przerwany.")
            web_line = next((l for l in (run.get("komunikat") or "").splitlines() if l.startswith("Internet:")), None)
            if web_line:
                c3.caption(f"🌐 {web_line}")
            if run.get("komunikat"):
                with st.expander("Szczegóły ostatniego przebiegu / błędy"):
                    st.text(run["komunikat"])

    panel()


# --- Ustawienia: firmy ---------------------------------------------------------------------------


def run_finder(client_id: int, nazwa: str, branza: str) -> None:
    """Szuka strony wydarzeń firmy i zapamiętuje podpowiedź do zatwierdzenia."""
    try:
        if DEMO:
            pages = demo_company_pages(nazwa)
        else:
            db = open_db()
            try:
                with st.spinner(f"Szukam strony wydarzeń firmy {nazwa} (Claude + wyszukiwarka, ok. 20–60 s)…"):
                    pages = find_company_pages(nazwa, branza, db=db)
            finally:
                db.close()
        st.session_state["finder"] = {"id": client_id, "nazwa": nazwa, "pages": pages.model_dump()}
    except FinderError as exc:
        st.session_state["finder"] = {"id": client_id, "nazwa": nazwa, "error": str(exc)}


def finder_suggestion() -> None:
    """Podpowiedź adresów z wyszukiwarki: ✅ użyj / ✖ pomiń."""
    res = st.session_state.get("finder")
    if not res:
        return
    if res.get("error"):
        st.warning(f"Nie znaleziono strony firmy **{res['nazwa']}**: {res['error']}. "
                   "Firma i tak będzie szukana w agregatorach po nazwie; adres możesz wpisać w tabeli poniżej.")
        if st.button("OK", key="finder_dismiss_err"):
            del st.session_state["finder"]
            st.rerun()
        return
    pages = CompanyPages(**res["pages"])
    url = pages.strona_wydarzen or pages.strona_glowna
    with st.container(border=True):
        st.markdown(f"🔎 **Podpowiedź dla {res['nazwa']}**")
        if pages.strona_wydarzen:
            st.markdown(f"Strona wydarzeń: [{pages.strona_wydarzen}]({pages.strona_wydarzen})")
        if pages.strona_glowna:
            st.markdown(f"Strona główna: [{pages.strona_glowna}]({pages.strona_glowna})")
        if pages.linkedin:
            st.markdown(f"LinkedIn (do ręcznego sprawdzenia): [{pages.linkedin}]({pages.linkedin})")
        if pages.uwagi:
            st.caption(pages.uwagi)
        if not url:
            st.info("Nie znaleziono strony — firma będzie szukana tylko w agregatorach po nazwie.")
        c1, c2 = st.columns(2)
        if url and c1.button(f"✅ Użyj {url}", key="finder_accept", type="primary"):
            db = open_db()
            try:
                client = next((c for c in db.list_clients() if c["id"] == res["id"]), None)
                if client:
                    fields: dict[str, Any] = {"strony_www": list(dict.fromkeys(client["strony_www"] + [url]))}
                    if pages.linkedin and not client["linkedin_url"]:
                        fields["linkedin_url"] = pages.linkedin
                    db.update_client(res["id"], **fields)
            finally:
                db.close()
            del st.session_state["finder"]
            refresh(f"Zapisano stronę {url} dla {res['nazwa']}.")
        if c2.button("✖ Pomiń", key="finder_skip"):
            del st.session_state["finder"]
            st.rerun()


def add_company_form() -> None:
    with st.form("add_company", clear_on_submit=True):
        st.markdown("**➕ Dodaj firmę**")
        c1, c2 = st.columns(2)
        nazwa = c1.text_input("Nazwa firmy *", placeholder="np. PKO Bank Polski", key="ac_nazwa")
        branza = c2.text_input("Branża", placeholder="np. bankowość", key="ac_branza")
        www = c1.text_input("Strona z wydarzeniami (opcjonalnie)", placeholder="https://firma.pl/wydarzenia/", key="ac_www")
        linkedin = c2.text_input("LinkedIn (opcjonalnie)", placeholder="https://www.linkedin.com/company/…",
                                 key="ac_linkedin")
        find = st.checkbox("Brak strony? Znajdź ją automatycznie (Claude + wyszukiwarka, kilka centów)", value=True,
                           key="ac_find")
        submitted = st.form_submit_button("Dodaj firmę", type="primary")
    if not submitted:
        return
    if not nazwa.strip():
        st.error("Podaj nazwę firmy.")
        return
    db = open_db()
    try:
        client_id = db.add_client(nazwa, branza, www, linkedin)
    except (ValueError, sqlite3.IntegrityError):
        st.error(f"Firma „{nazwa.strip()}” już jest na liście.")
        return
    finally:
        db.close()
    st.session_state["just_added"] = ["--company", nazwa.strip()]
    if find and not www.strip():
        run_finder(client_id, nazwa.strip(), branza.strip())
    refresh(f"Dodano firmę {nazwa.strip()}. Będzie szukana w agregatorach po nazwie"
            + (" i na swojej stronie." if www.strip() else "."))


def settings_clients(data: dict[str, Any]) -> None:
    st.subheader("🎯 Firmy (klienci docelowi)")
    finder_suggestion()
    add_company_form()
    without_www = [c for c in data["clients"] if not c["strony_www"]]
    if without_www:
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        pick = c1.selectbox("Firmy bez strony WWW", [c["nazwa"] for c in without_www], key="finder_pick")
        if c2.button("🔎 Znajdź stronę", key="finder_run"):
            client = next(c for c in without_www if c["nazwa"] == pick)
            run_finder(client["id"], client["nazwa"], client["branza"] or "")
            st.rerun()
    st.caption("Edycja: kliknij komórkę. Usuwanie: zaznacz wiersz i ikonę kosza. Kilka adresów WWW oddziel przecinkiem. "
               "LinkedIn nie jest skanowany — to link do ręcznego sprawdzenia.")
    df = pd.DataFrame([{
        "id": c["id"], "nazwa": c["nazwa"], "branza": c["branza"] or "", "strony_www": ", ".join(c["strony_www"]),
        "linkedin_url": c["linkedin_url"] or "", "aktywny": c["aktywny"],
    } for c in data["clients"]], columns=["id", "nazwa", "branza", "strony_www", "linkedin_url", "aktywny"])
    edited = st.data_editor(
        df, key="clients_editor", num_rows="dynamic", hide_index=True, width="stretch",
        column_order=["aktywny", "nazwa", "branza", "strony_www", "linkedin_url"],
        column_config={
            "aktywny": st.column_config.CheckboxColumn("Aktywna", default=True),
            "nazwa": st.column_config.TextColumn("Nazwa", required=True),
            "branza": st.column_config.TextColumn("Branża"),
            "strony_www": st.column_config.TextColumn("Strony WWW", width="large"),
            "linkedin_url": st.column_config.LinkColumn("LinkedIn (ręcznie)"),
        },
    )
    if st.button("💾 Zapisz zmiany w firmach", key="save_clients"):
        try:
            refresh(save_clients(df, edited))
        except (ValueError, sqlite3.Error) as exc:
            st.error(f"Nie zapisano: {exc}")


def save_clients(before: pd.DataFrame, after: pd.DataFrame) -> str:
    """Porównuje tabelę przed/po edycji i zapisuje różnice w `target_clients`."""
    db = open_db()
    try:
        old_ids = {int(i) for i in before["id"].dropna()}
        kept: set[int] = set()
        added = updated = 0
        for row in after.to_dict("records"):
            nazwa = str(row.get("nazwa") or "").strip()
            fields = {
                "nazwa": nazwa, "branza": str(row.get("branza") or ""), "strony_www": str(row.get("strony_www") or ""),
                "linkedin_url": str(row.get("linkedin_url") or ""),
                "aktywny": bool(row.get("aktywny")) if row.get("aktywny") is not None else True,
            }
            rid = row.get("id")
            if rid is None or pd.isna(rid):
                if nazwa:
                    db.add_client(fields["nazwa"], fields["branza"], fields["strony_www"], fields["linkedin_url"],
                                  fields["aktywny"])
                    added += 1
                continue
            rid = int(rid)
            kept.add(rid)
            if not nazwa:
                raise ValueError("Nazwa firmy nie może być pusta")
            db.update_client(rid, **fields)
            updated += 1
        removed = old_ids - kept
        for rid in removed:
            db.delete_client(rid)
        return f"Zapisano: dodano {added}, zaktualizowano {updated}, usunięto {len(removed)}. Obowiązuje od następnego przebiegu."
    except sqlite3.IntegrityError as exc:
        raise ValueError("Firma o tej nazwie już istnieje") from exc
    finally:
        db.close()


# --- Ustawienia: nisze ---------------------------------------------------------------------------


NICHE_TYPE_HELP = {
    config.NICHE_TOPIC: "Temat (np. AI, Cloud) — wystarczy, żeby wydarzenie było trafne",
    config.NICHE_INDUSTRY: "Branża klientów (np. Bankowość) — trafne tylko wydarzenia technologiczne z tej branży",
}


def add_niche_form() -> None:
    with st.form("add_niche", clear_on_submit=True):
        st.markdown("**➕ Dodaj niszę**")
        c1, c2 = st.columns([1, 2])
        nazwa = c1.text_input("Nazwa niszy *", placeholder="np. Fintech", key="an_nazwa")
        slowa = c2.text_input("Słowa kluczowe (po przecinku, opcjonalnie)",
                              placeholder="np. płatności, BLIK, bankowość cyfrowa", key="an_slowa")
        typ = st.radio("Typ niszy", config.NICHE_TYPES, format_func=lambda t: NICHE_TYPE_HELP[t],
                       horizontal=True, key="an_typ")
        submitted = st.form_submit_button("Dodaj niszę", type="primary")
    if not submitted:
        return
    if not nazwa.strip():
        st.error("Podaj nazwę niszy.")
        return
    keywords = clean_keywords([nazwa.strip()] + clean_keywords(slowa)) if slowa.strip() else []
    db = open_db()
    try:
        db.add_niche(nazwa, keywords, typ=typ)
    except ValueError as exc:
        st.error(str(exc))
        return
    finally:
        db.close()
    st.session_state["just_added"] = ["--niche", nazwa.strip()]
    refresh(f"Dodano niszę {nazwa.strip()}. Radar będzie jej szukał w agregatorach i rozpoznawał w opisach wydarzeń.")


def settings_niches(data: dict[str, Any]) -> None:
    st.subheader("🏷️ Nisze (tematyka)")
    st.caption("Nazwa niszy jest zapytaniem w agregatorach. Słowa kluczowe pomagają rozpoznać temat wydarzenia "
               "(odmiana się liczy: „płatności” znajdzie też „płatnościach”). Puste słowa = szukaj po samej nazwie. "
               "**Temat** (AI, Cloud…) wystarczy, żeby wydarzenie było trafne. **Branża klientów** (Bankowość, "
               "Ubezpieczenia…) zawęża: trafne są tylko wydarzenia z tej branży, które dotyczą też technologii "
               "(np. „AI w likwidacji szkód”), a nie np. „Kredyty hipoteczne 2027”. Wydarzenie z Twoją firmą "
               "jest trafne zawsze.")
    add_niche_form()
    df = pd.DataFrame([{
        "id": n["id"], "aktywna": n["aktywna"], "nazwa": n["nazwa"],
        "typ": config.NICHE_TYPE_LABELS[n.get("typ") or config.NICHE_TOPIC],
        "slowa_kluczowe": ", ".join(n["slowa_kluczowe"]),
    } for n in data["niches"]], columns=["id", "aktywna", "nazwa", "typ", "slowa_kluczowe"])
    edited = st.data_editor(
        df, key="niches_editor", num_rows="dynamic", hide_index=True, width="stretch",
        column_order=["aktywna", "nazwa", "typ", "slowa_kluczowe"],
        column_config={
            "aktywna": st.column_config.CheckboxColumn("Aktywna", default=True),
            "nazwa": st.column_config.TextColumn("Nazwa", required=True),
            "typ": st.column_config.SelectboxColumn("Typ", options=list(config.NICHE_TYPE_LABELS.values()),
                                                    default=config.NICHE_TYPE_LABELS[config.NICHE_TOPIC],
                                                    required=True),
            "slowa_kluczowe": st.column_config.TextColumn("Słowa kluczowe (po przecinku)", width="large"),
        },
    )
    if st.button("💾 Zapisz zmiany w niszach", key="save_niches"):
        try:
            refresh(save_niches(df, edited))
        except (ValueError, sqlite3.Error) as exc:
            st.error(f"Nie zapisano: {exc}")


def save_niches(before: pd.DataFrame, after: pd.DataFrame) -> str:
    """Porównuje tabelę nisz przed/po edycji i zapisuje różnice w `niches`."""
    db = open_db()
    try:
        old_ids = {int(i) for i in before["id"].dropna()}
        kept: set[int] = set()
        added = updated = 0
        for row in after.to_dict("records"):
            nazwa = str(row.get("nazwa") or "").strip()
            slowa = str(row.get("slowa_kluczowe") or "")
            aktywna = bool(row.get("aktywna")) if row.get("aktywna") is not None else True
            typ = next((k for k, v in config.NICHE_TYPE_LABELS.items() if v == row.get("typ")), config.NICHE_TOPIC)
            rid = row.get("id")
            if rid is None or pd.isna(rid):
                if nazwa:
                    db.add_niche(nazwa, slowa, aktywna, typ=typ)
                    added += 1
                continue
            rid = int(rid)
            kept.add(rid)
            db.update_niche(rid, nazwa=nazwa, slowa_kluczowe=slowa, aktywna=aktywna, typ=typ)
            updated += 1
        removed = old_ids - kept
        for rid in removed:
            db.delete_niche(rid)
        return f"Zapisano nisze: dodano {added}, zaktualizowano {updated}, usunięto {len(removed)}."
    finally:
        db.close()


def just_added_search() -> None:
    """Po dodaniu firmy/niszy: przycisk „Szukaj teraz dla …”."""
    args = st.session_state.get("just_added")
    if not args:
        return
    kind = "firmy" if args[0] == "--company" else "niszy"
    c1, c2 = st.columns([3, 1], vertical_alignment="center")
    c1.info(f"Chcesz od razu poszukać wydarzeń dla {kind} **{args[1]}**?")
    if c2.button(f"🔍 Szukaj teraz: {args[1]}", key="search_just_added", type="primary"):
        del st.session_state["just_added"]
        launch_search(list(args))


# --- Ustawienia: ogólne, harmonogram, koszty -------------------------------------------------------


def settings_general(data: dict[str, Any]) -> None:
    s = data["settings"]
    st.subheader("🎯 Cele i źródła")
    with st.form("settings_form"):
        c1, c2 = st.columns(2)
        target = c1.number_input("Miesięczny cel trafnych webinarów", 1, 500,
                                 int(s.get(config.SETTING_MONTHLY_TARGET) or config.MONTHLY_TARGET))
        min_nb = c2.slider("Minimalna ocena NB (domyślny filtr)", 0, 5, int(s.get(config.SETTING_MIN_NB) or 0))
        aggs = st.multiselect("Aktywne agregatory", [a["nazwa"] for a in config.AGGREGATORS],
                              default=[a for a in s[config.SETTING_AGGREGATORS] if a in {x["nazwa"] for x in config.AGGREGATORS}])
        web_search = st.toggle("Szukaj webinarów w całym internecie (także LinkedIn/Facebook Events, Meetup)",
                               value=bool(s.get(config.SETTING_WEB_SEARCH, True)),
                               help="Dla każdej aktywnej niszy wyszukiwarka Claude zwraca nadchodzące wydarzenia "
                                    "(60 dni). Ok. $0.05–0.15 na niszę za przebieg.")
        only_webinars = st.toggle("Tylko webinary (bez konferencji, warsztatów, szkoleń, meetupów stacjonarnych)",
                                  value=bool(s.get(config.SETTING_ONLY_WEBINARS, True)))
        linkedin = st.toggle("Szukaj też na LinkedIn (publiczne LinkedIn Events / LinkedIn Live)",
                             value=bool(s.get(config.SETTING_LINKEDIN_SEARCH, True)),
                             help="Osobne zapytania wyszukiwarki tylko w linkedin.com, ok. +$0.03–0.06 na niszę. "
                                  "Radar nie loguje się do LinkedIna i go nie scrapuje — korzysta z wyników wyszukiwania.")
        search_companies = st.toggle("Szukaj firm w agregatorach po nazwie",
                                     value=bool(s.get(config.SETTING_SEARCH_COMPANIES, True)),
                                     help="Każda aktywna firma = dodatkowe zapytanie w Eventbrite/Meetup.")
        notify = st.toggle("Powiadomienie systemowe po przebiegu", value=bool(s.get(config.SETTING_NOTIFICATIONS)))
        if st.form_submit_button("💾 Zapisz ustawienia"):
            db = open_db()
            try:
                db.set_setting(config.SETTING_MONTHLY_TARGET, int(target))
                db.set_setting(config.SETTING_MIN_NB, int(min_nb))
                db.set_setting(config.SETTING_AGGREGATORS, aggs)
                db.set_setting(config.SETTING_SEARCH_COMPANIES, bool(search_companies))
                db.set_setting(config.SETTING_WEB_SEARCH, bool(web_search))
                db.set_setting(config.SETTING_ONLY_WEBINARS, bool(only_webinars))
                db.set_setting(config.SETTING_LINKEDIN_SEARCH, bool(linkedin))
                db.set_setting(config.SETTING_NOTIFICATIONS, bool(notify))
            finally:
                db.close()
            refresh("Zapisano ustawienia. Zmiany obowiązują od następnego przebiegu.")


def settings_schedule(data: dict[str, Any]) -> None:
    st.subheader("⏰ Automatyczne szukanie")
    s = data["settings"]
    freq = s.get(config.SETTING_FREQUENCY) or config.FREQ_WEEKLY
    weekday = int(s.get(config.SETTING_RUN_WEEKDAY) or 0)
    with st.form("schedule_form"):
        c1, c2 = st.columns(2)
        new_freq = c1.radio("Jak często", config.FREQUENCIES, index=config.FREQUENCIES.index(freq), horizontal=True)
        new_day = c2.selectbox("W który dzień (dla „co tydzień”)", range(7), index=weekday,
                               format_func=lambda d: config.WEEKDAY_NAMES[d])
        if st.form_submit_button("💾 Zapisz harmonogram"):
            db = open_db()
            try:
                db.set_setting(config.SETTING_FREQUENCY, new_freq)
                db.set_setting(config.SETTING_RUN_WEEKDAY, int(new_day))
            finally:
                db.close()
            refresh("Zapisano harmonogram — obowiązuje od razu, bez ponownej instalacji zadania.")
    info = scheduler_status()
    reg = info.get("registered")
    label = {True: "✅ zarejestrowany", False: "❌ niezarejestrowany", None: "❔ nieznany"}[reg]
    last_ok = data["last_ok"]
    now = now_warsaw()
    due, nxt = last_due_time(now, freq, weekday), next_run_time(now, freq, weekday)
    c1, c2, c3 = st.columns(3)
    c1.metric("Zadanie systemowe", label)
    c2.metric("Ostatni udany przebieg", fmt_dt(last_ok["finished_at"]) if last_ok else "—")
    c3.metric("Następny automatyczny", f"{WEEKDAYS[nxt.weekday()]} {nxt:%d.%m, %H:%M}")
    when = (f"co tydzień ({config.WEEKDAY_NAMES[weekday]}) o {config.RUN_HOUR}:00" if freq == config.FREQ_WEEKLY
            else f"codziennie o {config.RUN_HOUR}:00")
    st.caption(f"Automatyczne szukanie: {when}. Jeśli komputer był wtedy wyłączony, szukanie nadrobi się po "
               f"zalogowaniu/wybudzeniu (ostatni termin: {fmt_dt(due.isoformat())}). Poza harmonogramem użyj "
               f"„🔍 Szukaj teraz” na górze strony. {info.get('details', '')}")


def settings_costs(data: dict[str, Any]) -> None:
    st.subheader("💵 Koszty API")
    st.metric("Szacowany koszt w tym miesiącu", f"${data['monthly_cost']:.4f}")
    if data["runs"]:
        rows = [{
            "#": r["id"], "Start": fmt_dt(r["started_at"]), "Tryb": r["trigger"], "Zakres": r["zakres"],
            "Status": r["status"], "Nowe": r["nowe"], "Zmienione": r["zmienione"], "Wywołania API": r["api_calls"],
            "Tokeny (we/wy)": f"{r['tokens_in']}/{r['tokens_out']}", "Koszt $": round(r["koszt_usd"] or 0, 4),
        } for r in data["runs"]]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if data["api_usage"]:
        st.caption("Szukanie stron firm:")
        st.dataframe(pd.DataFrame([{"Kiedy": fmt_dt(u["czas"]), "Cel": u["cel"], "Koszt $": round(u["koszt_usd"], 4)}
                                   for u in data["api_usage"]]), hide_index=True, width="stretch")
    st.caption(f"Limit: {config.MAX_API_CALLS_PER_RUN} wywołań na przebieg. Modele: ekstrakcja {config.MODEL_EXTRACT}, "
               f"ocena {config.MODEL_SCORE}, wyszukiwarka internetowa i szukanie stron firm {config.MODEL_FINDER}.")


def settings_cleanup(data: dict[str, Any]) -> None:
    st.subheader("🧹 Wyczyść znalezione wydarzenia")
    st.caption(f"Usuwa wszystkie znalezione wydarzenia ({len(data['events'])}) i historię zmian. Firmy, nisze, ustawienia "
               "i koszty zostają. Przydatne po zmianie zasad szukania — kolejne „🔍 Szukaj teraz” zbierze wszystko od nowa.")
    confirm = st.checkbox("Rozumiem, że wydarzenia zostaną usunięte", key="cleanup_confirm")
    if st.button("🧹 Wyczyść wydarzenia", key="cleanup_run", disabled=not confirm):
        db = open_db()
        try:
            n = db.clear_events()
        finally:
            db.close()
        st.session_state.pop("cleanup_confirm", None)
        refresh(f"Usunięto {n} wydarzeń. Kliknij „🔍 Szukaj teraz”, żeby wyszukać od nowa.")


def tab_settings(data: dict[str, Any]) -> None:
    just_added_search()
    settings_clients(data)
    st.divider()
    settings_niches(data)
    st.divider()
    settings_schedule(data)
    st.divider()
    settings_general(data)
    st.divider()
    settings_costs(data)
    st.divider()
    settings_cleanup(data)


# --- Główny widok ------------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Webinar Radar", page_icon="📡", layout="wide")
    try:
        data = load_data(DB_PATH)
    except sqlite3.Error as exc:
        st.error(f"Nie udało się odczytać bazy {DB_PATH}: {exc}")
        st.stop()
        return

    INDUSTRY_NAMES.clear()
    INDUSTRY_NAMES.update(n["nazwa"] for n in data["niches"] if n.get("typ") == config.NICHE_INDUSTRY)
    render_header(data)
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    f = sidebar_filters(data)
    if st.sidebar.button("🔄 Odśwież dane"):
        refresh()

    if not data["events"]:
        cmd = "python run_agent.py --dry-run" if DEMO else "python run_agent.py"
        st.info(f"Baza jest pusta. Kliknij „🔍 Szukaj teraz” powyżej (albo uruchom `{cmd}`). "
                "Firmy i nisze dodasz w zakładce ⚙️ Ustawienia.")

    filtered = apply_filters(data["events"], f)
    visible_ids = {e["id"] for e in filtered}
    tabs = st.tabs(["🔥 Dzisiaj", "🆕 Nowe", "🔄 Zmiany", "📅 Najbliższe 7 dni", "🗓️ Wszystkie nadchodzące",
                    "🎤 Udział klientów jako prelegentów", "❓ Zapowiedzi bez daty", "📚 Historia firmy", "⚙️ Ustawienia"])
    with tabs[0]:
        render_events([e for e in filtered if e["status"] == config.STATUS_DZISIAJ],
                      "Brak wydarzeń na dziś (przy obecnych filtrach).")
    with tabs[1]:
        render_events([e for e in filtered if e[config.FLAG_NOWE]],
                      "Ostatni przebieg nie znalazł nowych wydarzeń (przy obecnych filtrach).")
    with tabs[2]:
        tab_changes(data, visible_ids)
    with tabs[3]:
        render_events([e for e in filtered if e["status"] == config.STATUS_NAJBLIZSZE],
                      "Brak wydarzeń w najbliższych 7 dniach (przy obecnych filtrach).")
    with tabs[4]:
        upcoming = [e for e in filtered if e["status"] in (config.STATUS_DZISIAJ, config.STATUS_NAJBLIZSZE,
                                                            config.STATUS_POZNIEJ)]
        if f["sort"] == SORT_DATE:
            upcoming.sort(key=lambda e: e.get("data_start") or "9999")
        render_events(upcoming, "Brak nadchodzących wydarzeń (przy obecnych filtrach).")
    with tabs[5]:
        render_events([e for e in filtered if e[config.FLAG_KLIENT_PRELEGENTEM]],
                      "Brak wydarzeń, w których klienci docelowi występują jako prelegenci.")
    with tabs[6]:
        render_events([e for e in filtered if e["status"] == config.STATUS_BRAK_DATY],
                      "Brak zapowiedzi bez daty.")
    with tabs[7]:
        tab_history(data, apply_filters(data["events"], f, include_past=True))
    with tabs[8]:
        tab_settings(data)


if __name__ == "__main__":  # streamlit uruchamia skrypt jako __main__; import w testach nie rysuje UI
    main()
