"""Orkiestrator: scrape → process → zapis → wpis do `runs`.

Przykłady:
    python run_agent.py                 # pełny przebieg
    python run_agent.py --if-needed     # tylko jeśli od ostatniego terminu (domyślnie pon. 9:00) nie było przebiegu
    python run_agent.py --dry-run       # fixture'y z tests/fixtures/, bez internetu i API (baza demo)
    python run_agent.py --company Comarch
    python run_agent.py --niche Fintech
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import IO, Any

import config
from costs import UsageTracker
from database import Database
from dates import last_due_time, next_run_time, now_warsaw
from processor import ClaudeLLM, FixtureLLM, Processor
from scraper import FixtureFetcher, Scraper, build_sources
from web_discovery import DiscoveryResult, claude_searcher, discover_events, fixture_searcher

log = logging.getLogger("webinar_radar")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_LOCKED = 2


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="New Business Webinar Radar — przebieg agenta")
    p.add_argument("--dry-run", action="store_true", help="użyj fixture'ów zamiast internetu i API (baza demo)")
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--company", metavar="NAZWA", help="szukaj tylko dla jednej firmy (jej strony + agregatory)")
    scope.add_argument("--niche", metavar="NAZWA", help="szukaj tylko jednej niszy w agregatorach")
    p.add_argument("--if-needed", action="store_true",
                   help="uruchom tylko, jeśli od ostatniego terminu (domyślnie poniedziałek 9:00) "
                        "nie było udanego pełnego przebiegu")
    p.add_argument("--force", action="store_true", help="uruchom ręcznie niezależnie od --if-needed")
    p.add_argument("--db", metavar="ŚCIEŻKA", help="inna baza danych (domyślnie webinars.db / webinars_demo.db)")
    return p.parse_args(argv)


def setup_logging() -> None:
    """Log do logs/agent.log z rotacją + konsola (jeśli istnieje — pythonw.exe nie ma konsoli)."""
    root = logging.getLogger("webinar_radar")
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(config.LOG_FILE, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        root.addHandler(sh)


def load_env() -> None:
    """Klucz API wyłącznie ze zmiennej środowiskowej lub pliku .env obok aplikacji."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    load_dotenv(config.BASE_DIR / ".env", override=False)


# --- Blokada pliku ----------------------------------------------------------------------------


class AlreadyRunning(RuntimeError):
    pass


class RunLock:
    """Blokada systemowa na pliku run.lock — zwalniana automatycznie, gdy proces zginie."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or config.LOCK_PATH)
        self._fh: IO[str] | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+", encoding="utf-8")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fh.close()
            raise AlreadyRunning("Inny przebieg już trwa") from exc
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}\n")
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "RunLock":
        self.acquire()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.release()


# --- Logika --if-needed -----------------------------------------------------------------------


def should_run_now(db: Database, now: datetime | None = None) -> tuple[bool, str]:
    """Czy harmonogram ma teraz uruchomić przebieg: tylko gdy od ostatniego terminu (co tydzień / codziennie,
    godz. RUN_HOUR, Warsaw) nie było udanego pełnego przebiegu. Pominięty termin nadrabia się przy następnym
    wywołaniu (logowanie, odblokowanie), ale najwyżej raz na cykl."""
    now = now or now_warsaw()
    frequency = db.get_setting(config.SETTING_FREQUENCY) or config.FREQ_WEEKLY
    weekday = int(db.get_setting(config.SETTING_RUN_WEEKDAY) or 0)
    due = last_due_time(now, frequency, weekday)
    if db.has_successful_full_run_since(due):
        nxt = next_run_time(now, frequency, weekday)
        return False, f"przebieg z terminu {due:%d.%m %H:%M} już był; następny termin {nxt:%d.%m %H:%M}"
    return True, f"brak udanego przebiegu od terminu {due:%d.%m %H:%M}"


# --- Powiadomienia (opcjonalne) ---------------------------------------------------------------


def send_notification(title: str, message: str) -> None:
    """Powiadomienie systemowe; błędy są ignorowane (to tylko dodatek)."""
    try:
        if sys.platform == "win32":
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
                "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                "$x=$t.GetElementsByTagName('text');"
                f"$x.Item(0).AppendChild($t.CreateTextNode('{_ps_escape(title)}')) > $null;"
                f"$x.Item(1).AppendChild($t.CreateTextNode('{_ps_escape(message)}')) > $null;"
                "$app='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($t))"
            )
            subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                           timeout=20, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        elif sys.platform == "darwin":
            script = f'display notification "{_as_escape(message)}" with title "{_as_escape(title)}"'
            subprocess.run(["osascript", "-e", script], timeout=20, check=False)
        else:
            subprocess.run(["notify-send", title, message], timeout=20, check=False)
    except Exception as exc:  # brak notify-send itp.
        log.info("Nie udało się wysłać powiadomienia: %s", exc)


def _ps_escape(text: str) -> str:
    return text.replace("'", "''")


def _as_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


# --- Przebieg ---------------------------------------------------------------------------------


def execute(db: Database, run_id: int, dry_run: bool, company: str | None = None,
            niche: str | None = None) -> dict[str, Any]:
    """Właściwy przebieg. Zwraca podsumowanie; wyjątki obsługuje `main`."""
    settings = db.get_settings()
    clients = db.list_clients(active_only=True)
    niches = db.list_niches(active_only=not niche)  # zawężony przebieg działa też dla wyłączonej niszy
    sources = build_sources(clients, niches, settings, company=company, niche=niche)
    if company and not sources:
        raise ValueError(f"Nie znaleziono aktywnej firmy „{company}” (ze stroną WWW lub szukaniem w agregatorach)")
    if niche and not any(n["nazwa"].lower() == niche.lower() for n in niches):
        raise ValueError(f"Nie znaleziono niszy „{niche}”")

    scraper = Scraper(fetch=FixtureFetcher(), delay_s=0, sleep=lambda s: None) if dry_run else Scraper()
    tracker = UsageTracker()
    web_errors: list[str] = []
    web_found: DiscoveryResult | None = None
    if not company and settings.get(config.SETTING_WEB_SEARCH, True):
        web_niches = [n for n in niches if (n["nazwa"].lower() == niche.lower() if niche else n["aktywna"])]

        def web_progress(i: int, n: int, name: str) -> None:
            db.update_run_progress(run_id, f"Szukanie w internecie: {name} ({i + 1}/{n})", 0.02 + 0.28 * i / max(n, 1))

        only_webinars = bool(settings.get(config.SETTING_ONLY_WEBINARS, True))
        searchers = {"Internet": fixture_searcher() if dry_run else claude_searcher(only_webinars=only_webinars)}
        if settings.get(config.SETTING_LINKEDIN_SEARCH, True):
            searchers["LinkedIn"] = (fixture_searcher(section="linkedin") if dry_run
                                     else claude_searcher(only_webinars=only_webinars, linkedin=True))
        web_found = discover_events(web_niches, db.list_niches(), tracker, searchers, on_progress=web_progress)
        web_errors = web_found.errors
        for err in web_errors:
            db.record_source_status(run_id, "Wyszukiwarka internetowa", None, False, komunikat=err)
    if niche and not sources and web_found is None:
        raise ValueError(f"Brak źródeł dla niszy „{niche}” — włącz szukanie w internecie albo agregator Eventbrite")
    log.info("Przebieg #%d: %d źródeł%s", run_id, len(sources), " (dry-run)" if dry_run else "")

    def scrape_progress(i: int, n: int, name: str) -> None:
        db.update_run_progress(run_id, f"Pobieranie: {name} ({i + 1}/{n})", 0.3 + 0.25 * i / max(n, 1))

    pages = scraper.scrape(sources, db.get_page_hash, on_progress=scrape_progress)
    for p in pages:
        db.record_source_status(run_id, p.source.nazwa, p.url, p.ok, http_status=p.http_status,
                                komunikat=p.error, pominieto_hash=p.ok and not p.changed)

    llm = FixtureLLM(tracker) if dry_run else ClaudeLLM(tracker)
    proc = Processor(db, llm, tracker, run_id)

    def process_progress(i: int, n: int) -> None:
        db.update_run_progress(run_id, f"Analiza stron ({i + 1}/{n})", 0.55 + 0.3 * i / max(n, 1))

    web_saved = proc.add_web_events(web_found.events) if web_found else 0
    stats = proc.process_pages(pages, on_progress=process_progress)
    web_note = None
    if web_found is not None:
        by_src = ", ".join(f"{k}: {v}" for k, v in web_found.found_by_source.items())
        web_note = (f"Internet: {web_found.searched} wyszukiwań, {len(web_found.events)} wydarzeń znalezionych"
                    + (f" ({by_src})" if by_src else "") + f", {web_saved} zapisanych"
                    + (f", błędy wyszukiwarki: {len(web_errors)}" if web_errors else ""))
        log.info(web_note)
    db.update_run_progress(run_id, "Ocena New Business", 0.9)
    proc.score_pending()

    failed_sources = [p for p in pages if not p.ok]
    if pages and len(failed_sources) == len(pages):
        status = config.RUN_ERROR
    elif failed_sources or web_errors or stats.pages_failed or stats.budget_exceeded or stats.errors:
        status = config.RUN_PARTIAL
    else:
        status = config.RUN_OK
    return {
        "status": status, "stats": stats, "tracker": tracker,
        "failed_sources": [f"{p.source.nazwa}: {p.error}" for p in failed_sources] + web_errors,
        "pages": len(pages),
        "web_note": web_note,
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setup_logging()
    load_env()
    db_path = Path(args.db) if args.db else (config.DEMO_DB_PATH if args.dry_run else config.DB_PATH)
    db = Database(db_path)
    try:
        if args.if_needed and not args.force:
            ok, reason = should_run_now(db)
            if not ok:
                log.info("--if-needed: pomijam (%s)", reason)
                return EXIT_OK
        lock = RunLock()
        try:
            lock.acquire()
        except AlreadyRunning:
            log.warning("Inny przebieg już trwa — kończę")
            return EXIT_OK if args.if_needed else EXIT_LOCKED
        try:
            if args.if_needed and not args.force:
                ok, reason = should_run_now(db)  # ponownie, już pod blokadą
                if not ok:
                    log.info("--if-needed: pomijam (%s)", reason)
                    return EXIT_OK
            return _run_locked(db, args)
        finally:
            lock.release()
    finally:
        db.close()


def _run_locked(db: Database, args: argparse.Namespace) -> int:
    if args.dry_run:
        trigger = config.TRIGGER_DRY_RUN
    elif args.if_needed and not args.force:
        trigger = config.TRIGGER_SCHEDULE
    else:
        trigger = config.TRIGGER_MANUAL
    zakres = config.SCOPE_COMPANY if args.company else config.SCOPE_NICHE if args.niche else config.SCOPE_FULL
    run_id = db.start_run(trigger, zakres)
    if not args.dry_run and not os.environ.get("ANTHROPIC_API_KEY"):
        msg = "Brak ANTHROPIC_API_KEY (ustaw w pliku .env lub w zmiennych środowiskowych)"
        log.error(msg)
        db.finish_run(run_id, config.RUN_ERROR, komunikat=msg)
        return EXIT_ERROR
    try:
        result = execute(db, run_id, args.dry_run, args.company, args.niche)
    except Exception as exc:
        name = type(exc).__name__
        msg = "Nieprawidłowy klucz API (AuthenticationError)" if name == "AuthenticationError" else f"{name}: {exc}"
        log.exception("Przebieg #%d zakończony błędem: %s", run_id, msg)
        db.finish_run(run_id, config.RUN_ERROR, komunikat=msg[:1000])
        return EXIT_ERROR

    stats, tracker = result["stats"], result["tracker"]
    skipped = (f"Pominięte nowe wydarzenia: minione {stats.skipped_past}, nie-webinary {stats.skipped_format}, "
               f"bez daty z rokiem {stats.skipped_undated}")
    notes = (([result["web_note"]] if result.get("web_note") else []) + [skipped] + result["failed_sources"]
             + stats.errors)
    db.finish_run(
        run_id, result["status"], nowe=stats.nowe, zmienione=stats.zmienione, api_calls=tracker.calls,
        tokens_in=tracker.tokens_in, tokens_out=tracker.tokens_out, koszt_usd=round(tracker.cost, 6),
        komunikat="\n".join(notes)[:4000] or None,
    )
    target = int(db.get_setting(config.SETTING_MONTHLY_TARGET) or config.MONTHLY_TARGET)
    month_count = db.monthly_relevant_count()
    log.info(
        "Podsumowanie #%d [%s]: nowe=%d (trafne=%d), zmienione=%d, trafne w tym miesiącu=%d/%d, "
        "wywołania API=%d, koszt≈$%.4f, strony pominięte (bez zmian)=%d, niedostępne źródła=%d, "
        "pominięte wydarzenia: minione=%d, nie-webinary=%d, bez daty z rokiem=%d",
        run_id, result["status"], stats.nowe, stats.nowe_trafne, stats.zmienione, month_count, target,
        tracker.calls, tracker.cost, stats.pages_skipped_hash, len(result["failed_sources"]),
        stats.skipped_past, stats.skipped_format, stats.skipped_undated,
    )
    if not args.dry_run and db.get_setting(config.SETTING_NOTIFICATIONS):
        send_notification("Webinar Radar",
                          f"Nowe trafne webinary: {stats.nowe_trafne} · cel miesiąca {month_count}/{target}")
    return EXIT_OK if result["status"] != config.RUN_ERROR else EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
