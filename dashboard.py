"""Dashboard Streamlit — zastępuje codzienne e-maile.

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
from database import Database
from dates import now_warsaw, parse_iso, time_status
from scheduler.status import scheduler_status

DEMO = "--demo" in sys.argv
DB_PATH = str(config.DEMO_DB_PATH if DEMO else config.DB_PATH)
CACHE_TTL_S = 30
STALE_RUN_AFTER = timedelta(hours=2)
WEEKDAYS = ["pon.", "wt.", "śr.", "czw.", "pt.", "sob.", "niedz."]
SORT_SCORE = "Ocena NB (najwyższe najpierw)"
SORT_DATE = "Data (najbliższe najpierw)"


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
            "runs": db.list_runs(15),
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
            badges.append(f":gray-badge[{t}]")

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
    topics = sorted({t for e in events for t in (e.get("tematyka") or [])} | set(data["settings"][config.SETTING_TOPICS]))
    f = {
        "firmy": st.sidebar.multiselect("Firma", firms, key="f_firmy", placeholder="Wszystkie"),
        "tematyka": st.sidebar.multiselect("Tematyka", topics, key="f_tematyka", placeholder="Wszystkie"),
        "statusy": st.sidebar.multiselect("Status czasowy", config.TIME_STATUSES,
                                          format_func=lambda s: config.TIME_STATUS_LABELS[s], key="f_statusy",
                                          placeholder="Wszystkie"),
        "min_nb": st.sidebar.slider("Minimalna ocena NB", 0, 5,
                                    int(data["settings"].get(config.SETTING_MIN_NB) or 0), key="f_min_nb",
                                    help="0 = pokaż także nieocenione"),
        "szukaj": st.sidebar.text_input("Szukaj (tytuł, opis, prowadzący)", key="f_szukaj"),
        "nietrafne": st.sidebar.toggle("Pokaż też nietrafne", value=False, key="f_nietrafne"),
        "sort": st.sidebar.selectbox("Sortowanie", [SORT_SCORE, SORT_DATE], key="f_sort"),
    }
    return f


def apply_filters(events: list[dict[str, Any]], f: dict[str, Any]) -> list[dict[str, Any]]:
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


# --- Ustawienia --------------------------------------------------------------------------------


def settings_clients(data: dict[str, Any]) -> None:
    st.subheader("🎯 Klienci docelowi")
    st.caption("Dodawaj wiersze na dole tabeli, usuwaj zaznaczając wiersz i ikoną kosza. "
               "Strony WWW: najlepiej podstrona z wydarzeniami; kilka adresów oddziel przecinkiem. "
               "LinkedIn nie jest skanowany — to link do ręcznego sprawdzenia.")
    df = pd.DataFrame([{
        "id": c["id"], "nazwa": c["nazwa"], "branza": c["branza"] or "", "strony_www": ", ".join(c["strony_www"]),
        "linkedin_url": c["linkedin_url"] or "", "aktywny": c["aktywny"],
    } for c in data["clients"]], columns=["id", "nazwa", "branza", "strony_www", "linkedin_url", "aktywny"])
    edited = st.data_editor(
        df, key="clients_editor", num_rows="dynamic", hide_index=True, width="stretch",
        column_order=["aktywny", "nazwa", "branza", "strony_www", "linkedin_url"],
        column_config={
            "aktywny": st.column_config.CheckboxColumn("Aktywny", default=True),
            "nazwa": st.column_config.TextColumn("Nazwa", required=True),
            "branza": st.column_config.TextColumn("Branża"),
            "strony_www": st.column_config.TextColumn("Strony WWW", width="large"),
            "linkedin_url": st.column_config.LinkColumn("LinkedIn (ręcznie)"),
        },
    )
    if st.button("💾 Zapisz klientów", key="save_clients"):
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
                raise ValueError("Nazwa klienta nie może być pusta")
            db.update_client(rid, **fields)
            updated += 1
        removed = old_ids - kept
        for rid in removed:
            db.delete_client(rid)
        return f"Zapisano: dodano {added}, zaktualizowano {updated}, usunięto {len(removed)}. Obowiązuje od następnego przebiegu."
    except sqlite3.IntegrityError as exc:
        raise ValueError("Klient o tej nazwie już istnieje") from exc
    finally:
        db.close()


def settings_general(data: dict[str, Any]) -> None:
    s = data["settings"]
    st.subheader("🏷️ Branże i cele")
    current_topics = list(s[config.SETTING_TOPICS])
    options = list(dict.fromkeys(config.TOPICS + current_topics))
    with st.form("settings_form"):
        topics = st.multiselect("Monitorowane branże / tematyka (możesz wpisać własną)", options,
                                default=current_topics, accept_new_options=True)
        c1, c2 = st.columns(2)
        target = c1.number_input("Miesięczny cel trafnych webinarów", 1, 500,
                                 int(s.get(config.SETTING_MONTHLY_TARGET) or config.MONTHLY_TARGET))
        min_nb = c2.slider("Minimalna ocena NB (domyślny filtr)", 0, 5, int(s.get(config.SETTING_MIN_NB) or 0))
        aggs = st.multiselect("Aktywne agregatory", [a["nazwa"] for a in config.AGGREGATORS],
                              default=[a for a in s[config.SETTING_AGGREGATORS] if a in {x["nazwa"] for x in config.AGGREGATORS}])
        notify = st.toggle("Powiadomienie systemowe po przebiegu", value=bool(s.get(config.SETTING_NOTIFICATIONS)))
        if st.form_submit_button("💾 Zapisz ustawienia"):
            if not topics:
                st.error("Wybierz co najmniej jedną branżę.")
            else:
                db = open_db()
                try:
                    db.set_setting(config.SETTING_TOPICS, [t.strip() for t in topics if t.strip()])
                    db.set_setting(config.SETTING_MONTHLY_TARGET, int(target))
                    db.set_setting(config.SETTING_MIN_NB, int(min_nb))
                    db.set_setting(config.SETTING_AGGREGATORS, aggs)
                    db.set_setting(config.SETTING_NOTIFICATIONS, bool(notify))
                finally:
                    db.close()
                refresh("Zapisano ustawienia. Zmiany obowiązują od następnego przebiegu.")


def start_run_process() -> None:
    """Uruchamia `run_agent.py --force` w tle (niezależnie od dashboardu)."""
    cmd = [sys.executable, str(config.BASE_DIR / "run_agent.py"), "--force"]
    if DEMO:
        cmd.append("--dry-run")
    kwargs: dict[str, Any] = {"cwd": str(config.BASE_DIR), "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                              "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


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


LAUNCH_TIMEOUT = timedelta(seconds=90)


def settings_run_panel() -> None:
    st.subheader("▶️ Przebieg")
    latest = _latest_run_fresh()
    pending = st.session_state.get("pending_after_id")
    polling = _is_running(latest) or pending is not None

    @st.fragment(run_every=2 if polling else None)
    def panel() -> None:
        run = _latest_run_fresh()
        pending = st.session_state.get("pending_after_id")
        if pending is not None:
            started_new = run is not None and run["id"] > pending
            if started_new and not _is_running(run):  # nowy przebieg zakończony → pełne odświeżenie danych
                del st.session_state["pending_after_id"]
                refresh(f"Przebieg #{run['id']} zakończony: {run['status']}")
            if not started_new and now_warsaw() - st.session_state["launched_at"] > LAUNCH_TIMEOUT:
                del st.session_state["pending_after_id"]
                st.error("Przebieg nie wystartował — sprawdź logs/agent.log (może trwa inny przebieg).")
            elif started_new:
                st.progress(float(run["postep"] or 0), text=f"Przebieg #{run['id']} w toku: {run['etap']}")
                st.caption("Możesz zamknąć dashboard — przebieg działa w tle.")
                return
            else:
                st.progress(0.0, text="Uruchamianie przebiegu…")
                return
        elif _is_running(run):  # przebieg z harmonogramu
            st.progress(float(run["postep"] or 0), text=f"Przebieg #{run['id']} w toku: {run['etap']}")
            st.session_state["pending_after_id"] = run["id"] - 1
            st.session_state["launched_at"] = now_warsaw()
            return
        if run:
            icon = {config.RUN_OK: "✅", config.RUN_PARTIAL: "⚠️", config.RUN_ERROR: "❌"}.get(run["status"], "⏸️")
            st.markdown(f"{icon} Ostatni przebieg #{run['id']} ({run['trigger']}): **{run['status']}** · "
                        f"nowe {run['nowe']}, zmienione {run['zmienione']}, wywołania API {run['api_calls']}, "
                        f"koszt ≈ ${run['koszt_usd']:.4f}")
            if run["status"] == config.RUN_RUNNING:
                st.caption("Przebieg oznaczony jako trwający, ale bez postępu od ponad 2 godzin — prawdopodobnie został przerwany.")
            if run.get("komunikat"):
                with st.expander("Szczegóły / błędy"):
                    st.text(run["komunikat"])
        if st.button("Uruchom przebieg teraz" + (" (dry-run)" if DEMO else ""), type="primary", key="run_now"):
            st.session_state["pending_after_id"] = run["id"] if run else 0
            st.session_state["launched_at"] = now_warsaw()
            start_run_process()
            st.rerun()

    panel()


def settings_schedule(data: dict[str, Any]) -> None:
    st.subheader("⏰ Harmonogram")
    info = scheduler_status()
    reg = info.get("registered")
    label = {True: "✅ zarejestrowany", False: "❌ niezarejestrowany", None: "❔ nieznany"}[reg]
    last_ok = data["last_ok"]
    c1, c2, c3 = st.columns(3)
    c1.metric("Harmonogram systemowy", label)
    c2.metric("Ostatni udany przebieg", fmt_dt(last_ok["finished_at"]) if last_ok else "—")
    nxt = info.get("next_run")
    c3.metric("Następny przebieg", fmt_dt(nxt.isoformat()) if isinstance(nxt, datetime) else "—")
    st.caption(f"{info.get('details', '')}. Jeśli komputer był wyłączony o {config.RUN_HOUR}:00, przebieg "
               "uruchomi się po zalogowaniu/wybudzeniu (tryb --if-needed, najwyżej raz dziennie).")


def settings_costs(data: dict[str, Any]) -> None:
    st.subheader("💵 Koszty API")
    st.metric("Szacowany koszt w tym miesiącu", f"${data['monthly_cost']:.4f}")
    if data["runs"]:
        rows = [{
            "#": r["id"], "Start": fmt_dt(r["started_at"]), "Tryb": r["trigger"], "Status": r["status"],
            "Nowe": r["nowe"], "Zmienione": r["zmienione"], "Wywołania API": r["api_calls"],
            "Tokeny (we/wy)": f"{r['tokens_in']}/{r['tokens_out']}", "Koszt $": round(r["koszt_usd"] or 0, 4),
        } for r in data["runs"]]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"Limit: {config.MAX_API_CALLS_PER_RUN} wywołań na przebieg. Modele: ekstrakcja {config.MODEL_EXTRACT}, "
               f"ocena {config.MODEL_SCORE}.")


def tab_settings(data: dict[str, Any]) -> None:
    settings_clients(data)
    st.divider()
    settings_general(data)
    st.divider()
    settings_run_panel()
    st.divider()
    settings_schedule(data)
    st.divider()
    settings_costs(data)


# --- Główny widok ------------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Webinar Radar", page_icon="📡", layout="wide")
    try:
        data = load_data(DB_PATH)
    except sqlite3.Error as exc:
        st.error(f"Nie udało się odczytać bazy {DB_PATH}: {exc}")
        st.stop()
        return

    render_header(data)
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    f = sidebar_filters(data)
    if st.sidebar.button("🔄 Odśwież dane"):
        refresh()

    if not data["events"]:
        cmd = "python run_agent.py --dry-run" if DEMO else "python run_agent.py"
        st.info(f"Baza jest pusta. Uruchom `{cmd}` (albo przycisk „Uruchom przebieg teraz” w zakładce ⚙️ Ustawienia).")

    filtered = apply_filters(data["events"], f)
    visible_ids = {e["id"] for e in filtered}
    tabs = st.tabs(["🔥 Dzisiaj", "🆕 Nowe", "🔄 Zmiany", "📅 Najbliższe 7 dni", "🎤 Udział klientów jako prelegentów",
                    "❓ Zapowiedzi bez daty", "📚 Historia firmy", "⚙️ Ustawienia"])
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
        render_events([e for e in filtered if e[config.FLAG_KLIENT_PRELEGENTEM]],
                      "Brak wydarzeń, w których klienci docelowi występują jako prelegenci.")
    with tabs[5]:
        render_events([e for e in filtered if e["status"] == config.STATUS_BRAK_DATY],
                      "Brak zapowiedzi bez daty.")
    with tabs[6]:
        tab_history(data, filtered)
    with tabs[7]:
        tab_settings(data)


main()
