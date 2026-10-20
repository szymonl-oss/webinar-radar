"""Szukanie webinarów w całym internecie (także publiczne LinkedIn Events, Facebook Events, Meetup, Eventbrite,
Crossweb, ClickMeeting i strony organizatorów) przez wyszukiwarkę Claude.

Wyszukiwarka zwraca od razu GOTOWE wydarzenia (tytuł, termin, organizator, prelegenci, link) — nie pobieramy
tych stron sami, więc wynik nie zależy od tego, czy strona wpuszcza boty, ani od JavaScriptu.
LinkedIna i Facebooka nie scrapujemy: zapisujemy tylko dane z wyników wyszukiwania i link do otwarcia.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

import config
from costs import BudgetExceeded, UsageTracker
from dates import now_warsaw
from processor import ExtractedEvent, canonical_url, niche_hints
from scraper import render_fixture
from web_search import WebSearchError, extract_json, run_web_search

log = logging.getLogger("webinar_radar.web_discovery")

DISCOVERY_SYSTEM = """\
Jesteś researcherem działu New Business firmy IT. Szukasz w internecie NADCHODZĄCYCH wydarzeń z branży IT:
webinarów, konferencji, meetupów, eventów online i w Polsce — dla podanej niszy.

Jak szukać (użyj kilku różnych zapytań, po polsku i po angielsku):
- ogólnie, np. „webinar <nisza> <miesiąc> <rok>”, „konferencja <nisza> <rok> Polska”,
- w serwisach z wydarzeniami, np. „site:linkedin.com/events <nisza>”, „site:crossweb.pl <nisza>”,
  „site:eventbrite.pl <nisza>”, „site:meetup.com <nisza> Warszawa”, „site:clickmeeting.com <nisza>”,
- na stronach organizatorów, dostawców technologii, izb i stowarzyszeń branżowych.

Zasady:
- Tylko wydarzenia z terminem w podanym okresie (nie nagrania, nie artykuły, nie oferty pracy).
- Każde wydarzenie osobno, z danymi z wyników wyszukiwania. Nie wymyślaj — brak danych = null / pusta lista.
- data_raw, godzina_raw, strefa_raw: dokładnie jak w źródle (np. „12 listopada 2026”, „10:00”, „CET”).
- link_zapisy: strona wydarzenia lub rejestracji (może być LinkedIn Events / Facebook / Meetup);
  link_zrodlo: strona, na której znalazłeś informację.
- tematyka: nazwy nisz z listy poniżej, które pasują (dla wydarzeń technologicznych dodaj też temat technologii).
- rola_firmy: rola organizatora („organizator”).

Odpowiedz na końcu WYŁĄCZNIE listą JSON (bez komentarza przed i po):
[{"firma": "organizator", "tytul": "...", "opis": "1–2 zdania", "data_raw": "...", "godzina_raw": "...",
  "strefa_raw": null, "prowadzacy": ["Imię Nazwisko (Firma)"], "rola_firmy": "organizator",
  "tematyka": ["..."], "link_zapisy": "https://...", "link_zrodlo": "https://..."}]
"""

_FIELDS = list(ExtractedEvent.model_fields)


@dataclass
class DiscoveryResult:
    events: list[tuple[str, ExtractedEvent]] = field(default_factory=list)  # (nazwa niszy, wydarzenie)
    errors: list[str] = field(default_factory=list)
    searched: int = 0


def _prompt(niche: dict[str, Any], all_niches: list[dict[str, Any]], today: date) -> str:
    kws = [k for k in niche.get("slowa_kluczowe") or [] if k.lower() != niche["nazwa"].lower()][:8]
    until = today + timedelta(days=config.WEB_SEARCH_HORIZON_DAYS)
    lines = [f"Nisza: {niche['nazwa']}"]
    if kws:
        lines.append(f"Słowa kluczowe: {', '.join(kws)}")
    if niche.get("typ") == config.NICHE_INDUSTRY:
        lines.append("To branża klientów — szukaj wydarzeń o technologii, IT, cyfryzacji, AI, danych, chmurze "
                     "i cyberbezpieczeństwie w tej branży.")
    lines.append(f"Okres: od {today.isoformat()} do {until.isoformat()}. Rynek: Polska lub online (PL/EN).")
    lines.append(f"Podaj do {config.WEB_SEARCH_MAX_EVENTS_PER_NICHE} wydarzeń.")
    lines.append("Lista nisz do pola tematyka:\n" + niche_hints(all_niches, per_niche=3))
    return "\n".join(lines)


def _iter_json_objects(text: str) -> list[dict[str, Any]]:
    """Ratunkowo: pojedyncze obiekty {...} z uszkodzonej listy JSON."""
    out, depth, start, in_str, esc = [], 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
            start = i if depth == 1 else start
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    out.append(json.loads(text[start : i + 1], strict=False))
                except json.JSONDecodeError:
                    pass
    return out


def parse_events(text: str) -> list[ExtractedEvent]:
    """Wydarzenia z odpowiedzi modelu (lista JSON; przy uszkodzonym JSON — pojedyncze poprawne obiekty)."""
    try:
        data = extract_json(text, "[")
        items = data if isinstance(data, list) else []
    except WebSearchError:
        items = _iter_json_objects(text)
        if not items:
            raise
    events: list[ExtractedEvent] = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get("tytul") or "").strip():
            continue
        item = {k: item.get(k) for k in _FIELDS}
        item["prowadzacy"] = [str(p) for p in item.get("prowadzacy") or [] if p]
        item["tematyka"] = [str(t) for t in item.get("tematyka") or [] if t]
        if item.get("rola_firmy") not in config.ROLES:
            item["rola_firmy"] = None
        for key in ("link_zapisy", "link_zrodlo"):
            if item.get(key) and not canonical_url(str(item[key])):
                item[key] = None
        try:
            events.append(ExtractedEvent.model_validate(item))
        except ValidationError as exc:
            log.info("Pomijam niepoprawne wydarzenie z wyszukiwarki: %s", exc)
    return events[: config.WEB_SEARCH_MAX_EVENTS_PER_NICHE]


Searcher = Callable[[dict[str, Any], list[dict[str, Any]], UsageTracker], list[ExtractedEvent]]


def claude_searcher(client: Any = None) -> Searcher:
    """Wyszukiwanie przez Claude + web search (koszt doliczany do trackera przebiegu)."""

    def search(niche: dict[str, Any], all_niches: list[dict[str, Any]], tracker: UsageTracker) -> list[ExtractedEvent]:
        text = run_web_search(DISCOVERY_SYSTEM, _prompt(niche, all_niches, now_warsaw().date()), tracker,
                              client=client, max_searches=config.WEB_SEARCH_MAX_SEARCHES)
        return parse_events(text)

    return search


def fixture_searcher(fixtures_dir: Path = config.FIXTURES_DIR) -> Searcher:
    """`--dry-run`: wydarzenia z tests/fixtures/web_search.json (bez internetu i kosztów)."""
    path = Path(fixtures_dir) / "web_search.json"
    data: dict[str, Any] = json.loads(render_fixture(path.read_text(encoding="utf-8"))) if path.exists() else {}

    def search(niche: dict[str, Any], all_niches: list[dict[str, Any]], tracker: UsageTracker) -> list[ExtractedEvent]:
        tracker.reserve()
        tracker.record(config.MODEL_FINDER, None)
        answer = data.get(niche["nazwa"], [])
        if answer == "ERROR":
            raise WebSearchError("symulowany błąd wyszukiwarki")
        return parse_events(json.dumps(answer, ensure_ascii=False))

    return search


def discover_events(niches: list[dict[str, Any]], all_niches: list[dict[str, Any]], tracker: UsageTracker,
                    searcher: Searcher, on_progress: Callable[[int, int, str], None] | None = None) -> DiscoveryResult:
    """Wydarzenia z internetu dla podanych nisz (wspólny limit na przebieg)."""
    result = DiscoveryResult()
    for i, niche in enumerate(niches):
        if on_progress:
            on_progress(i, len(niches), niche["nazwa"])
        if len(result.events) >= config.WEB_SEARCH_MAX_EVENTS_PER_RUN:
            break
        try:
            found = searcher(niche, all_niches, tracker)
        except BudgetExceeded as exc:
            result.errors.append(f"Wyszukiwarka: {exc}")
            break
        except WebSearchError as exc:
            result.errors.append(f"Wyszukiwarka (nisza {niche['nazwa']}): {exc}")
            log.warning("Wyszukiwanie dla niszy %s nie powiodło się: %s", niche["nazwa"], exc)
            continue
        result.searched += 1
        room = config.WEB_SEARCH_MAX_EVENTS_PER_RUN - len(result.events)
        result.events.extend((niche["nazwa"], ev) for ev in found[:room])
        log.info("Internet (%s): %d wydarzeń", niche["nazwa"], len(found))
    return result
