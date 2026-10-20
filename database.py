"""Warstwa SQLite (`webinars.db`). Nic nie usuwamy — poza klientami docelowymi na życzenie użytkownika."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import config
from dates import month_bounds, now_iso, now_warsaw, to_warsaw

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key TEXT NOT NULL UNIQUE,
    title_key TEXT,
    firma TEXT,
    tytul TEXT NOT NULL,
    opis TEXT,
    data_raw TEXT,
    godzina_raw TEXT,
    strefa_raw TEXT,
    strefa_zalozona INTEGER NOT NULL DEFAULT 0,
    data_start TEXT,
    godzina_znana INTEGER NOT NULL DEFAULT 0,
    prowadzacy TEXT NOT NULL DEFAULT '[]',
    rola_firmy TEXT,
    tematyka TEXT NOT NULL DEFAULT '[]',
    link_zapisy TEXT,
    link_zrodlo TEXT,
    zrodla TEXT NOT NULL DEFAULT '[]',
    first_seen TEXT NOT NULL,
    first_seen_run_id INTEGER,
    last_seen TEXT NOT NULL,
    last_seen_run_id INTEGER,
    last_changed TEXT,
    trafne INTEGER NOT NULL DEFAULT 0,
    klient_prelegentem INTEGER NOT NULL DEFAULT 0,
    klient_nazwa TEXT,
    ocena_nb INTEGER,
    uzasadnienie_nb TEXT,
    haczyk_rozmowy TEXT,
    scored_at TEXT,
    needs_scoring INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_dedup ON events(dedup_key);
CREATE INDEX IF NOT EXISTS idx_events_data_start ON events(data_start);
CREATE INDEX IF NOT EXISTS idx_events_first_seen ON events(first_seen);
CREATE INDEX IF NOT EXISTS idx_events_title_key ON events(title_key);

CREATE TABLE IF NOT EXISTS event_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events(id),
    pole TEXT NOT NULL,
    stara_wartosc TEXT,
    nowa_wartosc TEXT,
    changed_at TEXT NOT NULL,
    run_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_changes_event ON event_changes(event_id);
CREATE INDEX IF NOT EXISTS idx_changes_at ON event_changes(changed_at);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    trigger TEXT,
    nowe INTEGER NOT NULL DEFAULT 0,
    zmienione INTEGER NOT NULL DEFAULT 0,
    api_calls INTEGER NOT NULL DEFAULT 0,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    koszt_usd REAL NOT NULL DEFAULT 0,
    etap TEXT,
    postep REAL NOT NULL DEFAULT 0,
    komunikat TEXT,
    zakres TEXT NOT NULL DEFAULT 'pełny'
);

CREATE TABLE IF NOT EXISTS source_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    zrodlo TEXT NOT NULL,
    url TEXT,
    ok INTEGER NOT NULL,
    http_status INTEGER,
    komunikat TEXT,
    pominieto_hash INTEGER NOT NULL DEFAULT 0,
    czas TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_status_run ON source_status(run_id);

CREATE TABLE IF NOT EXISTS target_clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL UNIQUE,
    branza TEXT,
    strony_www TEXT NOT NULL DEFAULT '[]',
    linkedin_url TEXT,
    aktywny INTEGER NOT NULL DEFAULT 1,
    dodany TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    klucz TEXT PRIMARY KEY,
    wartosc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS niches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL UNIQUE COLLATE NOCASE,
    slowa_kluczowe TEXT NOT NULL DEFAULT '[]',
    aktywna INTEGER NOT NULL DEFAULT 1,
    dodana TEXT NOT NULL,
    typ TEXT NOT NULL DEFAULT 'temat'
);

CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    czas TEXT NOT NULL,
    cel TEXT NOT NULL,
    model TEXT,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    koszt_usd REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS page_hashes (
    zrodlo TEXT PRIMARY KEY,
    hash TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

JSON_EVENT_FIELDS = ("prowadzacy", "tematyka", "zrodla")
_SEEDED_KEY = "_seeded_clients"
_NICHES_MIGRATED_KEY = "_niches_migrated"
# Kolumny dodane po pierwszym wydaniu — ALTER TABLE dla istniejących baz.
_INDUSTRY_NICHES_KEY = "_niches_industry_v2"  # v2: + Energetyka
_RETIRED_AGGREGATORS_KEY = "_aggregators_retired_v1"
_ADDED_COLUMNS = {
    "runs": {"zakres": "TEXT NOT NULL DEFAULT 'pełny'"},
    "events": {"title_key": "TEXT"},
    "niches": {"typ": "TEXT NOT NULL DEFAULT 'temat'"},
}


def dumps(value: Any) -> str:
    """JSON z polskimi znakami (bez escapowania)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=isinstance(value, dict))


def _decode_event(row: sqlite3.Row) -> dict[str, Any]:
    ev = dict(row)
    for f in JSON_EVENT_FIELDS:
        try:
            ev[f] = json.loads(ev.get(f) or "[]")
        except (TypeError, json.JSONDecodeError):
            ev[f] = []
    return ev


class Database:
    """Dostęp do bazy. Tworzy schemat i dane startowe przy pierwszym połączeniu."""

    def __init__(self, path: Path | str | None = None, seed: bool = True) -> None:
        self.path = Path(path or config.DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._add_missing_columns()
        self.conn.executescript(SCHEMA)
        self._migrate_niches()
        if seed:
            self.seed_defaults()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Transakcja: commit przy sukcesie, rollback przy wyjątku."""
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # --- migracje ---------------------------------------------------------------------------

    def _add_missing_columns(self) -> None:
        """Dodaje kolumny z nowszych wersji do istniejących tabel (przed CREATE INDEX w SCHEMA)."""
        for table, cols in _ADDED_COLUMNS.items():
            existing = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if not existing:
                continue  # tabela powstanie z pełnym schematem
            for col, ddl in cols.items():
                if col not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        self.conn.commit()

    def _migrate_niches(self) -> None:
        """Jednorazowo: nisze z dawnej listy branż (settings „branze”) albo z config.TOPICS."""
        with self.tx() as c:
            already = c.execute("SELECT 1 FROM settings WHERE klucz=?", (_NICHES_MIGRATED_KEY,)).fetchone()
        if already:
            self._add_industry_niches()
            return
        with self.tx() as c:
            row = c.execute("SELECT wartosc FROM settings WHERE klucz=?", (config.LEGACY_SETTING_TOPICS,)).fetchone()
            selected = json.loads(row["wartosc"]) if row else list(config.TOPICS)
            names = list(dict.fromkeys(list(config.TOPICS) + list(selected)))
            for name in names:
                c.execute(
                    "INSERT OR IGNORE INTO niches(nazwa, slowa_kluczowe, aktywna, dodana) VALUES (?, ?, ?, ?)",
                    (name, dumps(config.DEFAULT_NICHE_KEYWORDS.get(name, [])), int(name in selected), now_iso()),
                )
            c.execute("INSERT INTO settings(klucz, wartosc) VALUES (?, 'true')", (_NICHES_MIGRATED_KEY,))
        self._add_industry_niches()

    def _add_industry_niches(self) -> None:
        """Jednorazowo: gotowe nisze-branże (Ubezpieczenia, Bankowość). Usunięte przez użytkownika nie wracają."""
        with self.tx() as c:
            if c.execute("SELECT 1 FROM settings WHERE klucz=?", (_INDUSTRY_NICHES_KEY,)).fetchone():
                return
            for name, keywords in config.DEFAULT_INDUSTRY_NICHES.items():
                c.execute(
                    "INSERT OR IGNORE INTO niches(nazwa, slowa_kluczowe, aktywna, dodana, typ) VALUES (?, ?, 1, ?, ?)",
                    (name, dumps(keywords), now_iso(), config.NICHE_INDUSTRY),
                )
            c.execute("INSERT INTO settings(klucz, wartosc) VALUES (?, 'true')", (_INDUSTRY_NICHES_KEY,))

    # --- dane startowe -----------------------------------------------------------------------

    def seed_defaults(self) -> None:
        """Uzupełnia brakujące ustawienia; klientów z config.COMPANIES dodaje tylko raz."""
        with self.tx() as c:
            for key, value in config.DEFAULT_SETTINGS.items():
                c.execute("INSERT OR IGNORE INTO settings(klucz, wartosc) VALUES (?, ?)", (key, dumps(value)))
            if not c.execute("SELECT 1 FROM settings WHERE klucz=?", (_RETIRED_AGGREGATORS_KEY,)).fetchone():
                # jednorazowo: wyłącz agregatory, które blokują automaty albo nie istnieją
                row = c.execute("SELECT wartosc FROM settings WHERE klucz=?", (config.SETTING_AGGREGATORS,)).fetchone()
                active = [a for a in json.loads(row["wartosc"]) if a not in config.RETIRED_AGGREGATORS] if row else []
                c.execute("UPDATE settings SET wartosc=? WHERE klucz=?", (dumps(active), config.SETTING_AGGREGATORS))
                c.execute("INSERT INTO settings(klucz, wartosc) VALUES (?, 'true')", (_RETIRED_AGGREGATORS_KEY,))
            seeded = c.execute("SELECT 1 FROM settings WHERE klucz=?", (_SEEDED_KEY,)).fetchone()
            if not seeded:
                for comp in config.COMPANIES:
                    c.execute(
                        "INSERT OR IGNORE INTO target_clients(nazwa, branza, strony_www, linkedin_url, aktywny, dodany)"
                        " VALUES (?, ?, ?, ?, 1, ?)",
                        (comp["nazwa"], ", ".join(comp.get("kategorie", [])), dumps(comp.get("strony_www", [])),
                         comp.get("linkedin_url"), now_iso()),
                    )
                c.execute("INSERT INTO settings(klucz, wartosc) VALUES (?, 'true')", (_SEEDED_KEY,))

    # --- ustawienia --------------------------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT wartosc FROM settings WHERE klucz=?", (key,)).fetchone()
        if row is None:
            return config.DEFAULT_SETTINGS.get(key, default)
        try:
            return json.loads(row["wartosc"])
        except json.JSONDecodeError:
            return default

    def set_setting(self, key: str, value: Any) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO settings(klucz, wartosc) VALUES (?, ?) ON CONFLICT(klucz) DO UPDATE SET wartosc=excluded.wartosc",
                (key, dumps(value)),
            )

    def get_settings(self) -> dict[str, Any]:
        """Wszystkie ustawienia użytkowe (z wartościami domyślnymi dla brakujących)."""
        return {k: self.get_setting(k) for k in config.DEFAULT_SETTINGS}

    # --- klienci docelowi --------------------------------------------------------------------

    def list_clients(self, active_only: bool = False) -> list[dict[str, Any]]:
        q = "SELECT * FROM target_clients" + (" WHERE aktywny=1" if active_only else "") + " ORDER BY nazwa COLLATE NOCASE"
        out = []
        for row in self.conn.execute(q):
            d = dict(row)
            d["strony_www"] = json.loads(d["strony_www"] or "[]")
            d["aktywny"] = bool(d["aktywny"])
            out.append(d)
        return out

    def add_client(self, nazwa: str, branza: str = "", strony_www: list[str] | None = None,
                   linkedin_url: str | None = None, aktywny: bool = True) -> int:
        nazwa = nazwa.strip()
        if not nazwa:
            raise ValueError("Nazwa klienta nie może być pusta")
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO target_clients(nazwa, branza, strony_www, linkedin_url, aktywny, dodany) VALUES (?, ?, ?, ?, ?, ?)",
                (nazwa, branza.strip(), dumps(_clean_urls(strony_www)), (linkedin_url or "").strip() or None,
                 int(aktywny), now_iso()),
            )
            return int(cur.lastrowid)

    def update_client(self, client_id: int, **fields: Any) -> None:
        allowed = {"nazwa", "branza", "strony_www", "linkedin_url", "aktywny"}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(f"Nieznane pole klienta: {k}")
            if k == "strony_www":
                v = dumps(_clean_urls(v))
            elif k == "aktywny":
                v = int(bool(v))
            elif isinstance(v, str):
                v = v.strip()
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return
        with self.tx() as c:
            c.execute(f"UPDATE target_clients SET {', '.join(sets)} WHERE id=?", (*vals, client_id))

    def delete_client(self, client_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM target_clients WHERE id=?", (client_id,))

    # --- nisze -------------------------------------------------------------------------------

    def list_niches(self, active_only: bool = False) -> list[dict[str, Any]]:
        q = "SELECT * FROM niches" + (" WHERE aktywna=1" if active_only else "") + " ORDER BY nazwa COLLATE NOCASE"
        out = []
        for row in self.conn.execute(q):
            d = dict(row)
            d["slowa_kluczowe"] = json.loads(d["slowa_kluczowe"] or "[]")
            d["aktywna"] = bool(d["aktywna"])
            out.append(d)
        return out

    def add_niche(self, nazwa: str, slowa_kluczowe: list[str] | str | None = None, aktywna: bool = True,
                  typ: str = config.NICHE_TOPIC) -> int:
        nazwa = nazwa.strip()
        if not nazwa:
            raise ValueError("Nazwa niszy nie może być pusta")
        if typ not in config.NICHE_TYPES:
            raise ValueError(f"Nieznany typ niszy: {typ}")
        try:
            with self.tx() as c:
                cur = c.execute(
                    "INSERT INTO niches(nazwa, slowa_kluczowe, aktywna, dodana, typ) VALUES (?, ?, ?, ?, ?)",
                    (nazwa, dumps(clean_keywords(slowa_kluczowe)), int(aktywna), now_iso(), typ),
                )
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Nisza „{nazwa}” już istnieje") from exc

    def update_niche(self, niche_id: int, **fields: Any) -> None:
        allowed = {"nazwa", "slowa_kluczowe", "aktywna", "typ"}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(f"Nieznane pole niszy: {k}")
            if k == "typ" and v not in config.NICHE_TYPES:
                raise ValueError(f"Nieznany typ niszy: {v}")
            if k == "slowa_kluczowe":
                v = dumps(clean_keywords(v))
            elif k == "aktywna":
                v = int(bool(v))
            elif k == "nazwa":
                v = str(v).strip()
                if not v:
                    raise ValueError("Nazwa niszy nie może być pusta")
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return
        try:
            with self.tx() as c:
                c.execute(f"UPDATE niches SET {', '.join(sets)} WHERE id=?", (*vals, niche_id))
        except sqlite3.IntegrityError as exc:
            raise ValueError("Nisza o tej nazwie już istnieje") from exc

    def delete_niche(self, niche_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM niches WHERE id=?", (niche_id,))

    # --- koszty spoza przebiegów -------------------------------------------------------------

    def record_api_usage(self, cel: str, model: str | None, tokens_in: int, tokens_out: int, koszt_usd: float) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO api_usage(czas, cel, model, tokens_in, tokens_out, koszt_usd) VALUES (?, ?, ?, ?, ?, ?)",
                (now_iso(), cel, model, tokens_in, tokens_out, koszt_usd),
            )

    def list_api_usage(self, limit: int = 20) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM api_usage ORDER BY id DESC LIMIT ?", (limit,))]

    # --- przebiegi ---------------------------------------------------------------------------

    def start_run(self, trigger: str, zakres: str = config.SCOPE_FULL) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO runs(started_at, status, trigger, etap, zakres) VALUES (?, ?, ?, 'start', ?)",
                (now_iso(), config.RUN_RUNNING, trigger, zakres),
            )
            return int(cur.lastrowid)

    def update_run_progress(self, run_id: int, etap: str, postep: float) -> None:
        with self.tx() as c:
            c.execute("UPDATE runs SET etap=?, postep=? WHERE id=?", (etap, max(0.0, min(1.0, postep)), run_id))

    def finish_run(self, run_id: int, status: str, *, nowe: int = 0, zmienione: int = 0, api_calls: int = 0,
                   tokens_in: int = 0, tokens_out: int = 0, koszt_usd: float = 0.0, komunikat: str | None = None) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE runs SET finished_at=?, status=?, nowe=?, zmienione=?, api_calls=?, tokens_in=?, tokens_out=?,"
                " koszt_usd=?, etap='koniec', postep=1, komunikat=? WHERE id=?",
                (now_iso(), status, nowe, zmienione, api_calls, tokens_in, tokens_out, koszt_usd, komunikat, run_id),
            )

    def get_run(self, run_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def latest_run(self) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def last_successful_run(self, include_dry_run: bool = True) -> dict[str, Any] | None:
        q = "SELECT * FROM runs WHERE status IN (?, ?) AND finished_at IS NOT NULL"
        if not include_dry_run:
            q += f" AND COALESCE(trigger, '') != '{config.TRIGGER_DRY_RUN}'"
        row = self.conn.execute(q + " ORDER BY id DESC LIMIT 1", config.RUN_SUCCESS_STATUSES).fetchone()
        return dict(row) if row else None

    def has_successful_full_run_since(self, since: datetime) -> bool:
        """Czy od `since` był udany pełny przebieg (bez dry-run i bez przebiegów zawężonych do firmy/niszy)."""
        since_utc = since.astimezone(timezone.utc)
        for r in self.conn.execute(
            "SELECT started_at FROM runs WHERE status IN (?, ?) AND COALESCE(zakres, ?)=? AND COALESCE(trigger, '') != ?",
            (*config.RUN_SUCCESS_STATUSES, config.SCOPE_FULL, config.SCOPE_FULL, config.TRIGGER_DRY_RUN),
        ):
            started = datetime.fromisoformat(r["started_at"])
            if started.astimezone(timezone.utc) >= since_utc:
                return True
        return False

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))]

    def monthly_cost(self, now: datetime | None = None) -> float:
        """Koszt API w bieżącym miesiącu: przebiegi + szukanie stron firm."""
        start, end = month_bounds(now)
        total = 0.0
        for table, col in (("runs", "started_at"), ("api_usage", "czas")):
            row = self.conn.execute(
                f"SELECT COALESCE(SUM(koszt_usd), 0) AS s FROM {table} WHERE {col} >= ? AND {col} < ?",
                (start.isoformat(), end.isoformat()),
            ).fetchone()
            total += float(row["s"])
        return total

    # --- statusy źródeł ----------------------------------------------------------------------

    def record_source_status(self, run_id: int, zrodlo: str, url: str | None, ok: bool, *,
                             http_status: int | None = None, komunikat: str | None = None,
                             pominieto_hash: bool = False) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO source_status(run_id, zrodlo, url, ok, http_status, komunikat, pominieto_hash, czas)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, zrodlo, url, int(ok), http_status, komunikat, int(pominieto_hash), now_iso()),
            )

    def source_statuses(self, run_id: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM source_status WHERE run_id=? ORDER BY id", (run_id,))]

    def failed_sources_last_run(self) -> list[dict[str, Any]]:
        """Niedostępne źródła z ostatniego zakończonego przebiegu."""
        row = self.conn.execute("SELECT id FROM runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return []
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM source_status WHERE run_id=? AND ok=0 ORDER BY id", (row["id"],))]

    # --- hashe stron -------------------------------------------------------------------------

    def get_page_hash(self, zrodlo: str) -> str | None:
        row = self.conn.execute("SELECT hash FROM page_hashes WHERE zrodlo=?", (zrodlo,)).fetchone()
        return row["hash"] if row else None

    def set_page_hash(self, zrodlo: str, value: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO page_hashes(zrodlo, hash, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(zrodlo) DO UPDATE SET hash=excluded.hash, updated_at=excluded.updated_at",
                (zrodlo, value, now_iso()),
            )

    # --- wydarzenia --------------------------------------------------------------------------

    def get_event_by_key(self, dedup_key: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM events WHERE dedup_key=?", (dedup_key,)).fetchone()
        return _decode_event(row) if row else None

    def get_event_by_title_key(self, title_key: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM events WHERE title_key=? ORDER BY id LIMIT 1", (title_key,)).fetchone()
        return _decode_event(row) if row else None

    def get_event(self, event_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return _decode_event(row) if row else None

    def insert_event(self, event: dict[str, Any]) -> int:
        data = _encode_event(event)
        cols = ", ".join(data)
        marks = ", ".join("?" for _ in data)
        with self.tx() as c:
            cur = c.execute(f"INSERT INTO events({cols}) VALUES ({marks})", tuple(data.values()))
            return int(cur.lastrowid)

    def update_event(self, event_id: int, fields: dict[str, Any]) -> None:
        data = _encode_event(fields)
        if not data:
            return
        sets = ", ".join(f"{k}=?" for k in data)
        with self.tx() as c:
            c.execute(f"UPDATE events SET {sets} WHERE id=?", (*data.values(), event_id))

    def add_change(self, event_id: int, pole: str, stara: Any, nowa: Any, run_id: int | None) -> None:
        def s(v: Any) -> str | None:
            if v is None:
                return None
            return v if isinstance(v, str) else dumps(v)

        with self.tx() as c:
            c.execute(
                "INSERT INTO event_changes(event_id, pole, stara_wartosc, nowa_wartosc, changed_at, run_id)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (event_id, pole, s(stara), s(nowa), now_iso(), run_id),
            )

    def list_events(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM events ORDER BY COALESCE(data_start, '9999') ASC, id ASC")
        return [_decode_event(r) for r in rows]

    def list_changes(self, days: int = config.CHANGES_WINDOW_DAYS, now: datetime | None = None) -> list[dict[str, Any]]:
        since = (to_warsaw(now or now_warsaw()) - timedelta(days=days)).isoformat()
        rows = self.conn.execute(
            "SELECT ch.*, e.tytul, e.firma FROM event_changes ch JOIN events e ON e.id = ch.event_id"
            " WHERE ch.changed_at >= ? ORDER BY ch.changed_at DESC, ch.id DESC",
            (since,),
        )
        return [dict(r) for r in rows]

    def events_to_score(self, limit: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM events WHERE needs_scoring=1 AND trafne=1 ORDER BY id LIMIT ?", (limit,))
        return [_decode_event(r) for r in rows]

    def save_score(self, event_id: int, ocena: int, uzasadnienie: str, haczyk: str) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE events SET ocena_nb=?, uzasadnienie_nb=?, haczyk_rozmowy=?, scored_at=?, needs_scoring=0 WHERE id=?",
                (ocena, uzasadnienie, haczyk, now_iso(), event_id),
            )

    def monthly_relevant_count(self, now: datetime | None = None) -> int:
        """Trafne wydarzenia znalezione (first_seen) w bieżącym miesiącu kalendarzowym (Warsaw)."""
        start, end = month_bounds(now)
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE trafne=1 AND first_seen >= ? AND first_seen < ?",
            (start.isoformat(), end.isoformat()),
        ).fetchone()
        return int(row["n"])

    def clear_events(self) -> int:
        """Usuwa znalezione wydarzenia, historię zmian i hashe stron (firmy, nisze, ustawienia i przebiegi zostają).
        Następny przebieg przetworzy wszystkie strony od nowa. Zwraca liczbę usuniętych wydarzeń."""
        with self.tx() as c:
            n = c.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            c.execute("DELETE FROM event_changes")
            c.execute("DELETE FROM events")
            c.execute("DELETE FROM page_hashes")
        return int(n)

    def is_empty(self) -> bool:
        return self.conn.execute("SELECT 1 FROM events LIMIT 1").fetchone() is None


def _encode_event(event: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in event.items():
        if k == "id":
            continue
        if k in JSON_EVENT_FIELDS:
            v = dumps(list(v or []))
        elif isinstance(v, bool):
            v = int(v)
        elif isinstance(v, datetime):
            v = v.isoformat()
        out[k] = v
    return out


def _clean_urls(urls: list[str] | str | None) -> list[str]:
    if urls is None:
        return []
    if isinstance(urls, str):
        urls = urls.replace(",", "\n").splitlines()
    return [u.strip() for u in urls if u and u.strip()]


def clean_keywords(words: list[str] | str | None) -> list[str]:
    """Lista słów kluczowych z tekstu („a, b; c” / linie) lub listy — bez pustych i duplikatów."""
    if words is None:
        return []
    if isinstance(words, str):
        words = words.replace(";", ",").replace("\n", ",").split(",")
    out: list[str] = []
    for w in words:
        w = str(w).strip()
        if w and w.lower() not in {x.lower() for x in out}:
            out.append(w)
    return out
