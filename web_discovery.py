"""Szukanie webinarów w całym internecie (strony organizatorów, Crossweb, Eventbrite, ClickMeeting, Meetup) oraz
osobno na LinkedIn (publiczne LinkedIn Events / LinkedIn Live) przez wyszukiwarkę Claude.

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

_COMMON_RULES = """\
Zasady:
- Tylko wydarzenia, które DOPIERO SIĘ ODBĘDĄ — w podanym okresie. Pomiń nagrania, on-demand, archiwum,
  relacje z minionych wydarzeń, artykuły i oferty pracy. Sprawdź rok: wydarzenia z poprzednich lat pomiń.
- data_raw: termin w formacie RRRR-MM-DD, wyłącznie gdy w źródle jest pełna data z rokiem; bez daty z rokiem
  — pomiń wydarzenie. godzina_raw / strefa_raw jak w źródle (np. „10:00”, „CET”).
- Każde wydarzenie osobno, z danymi z wyników wyszukiwania. Nie wymyślaj — brak danych = null / pusta lista.
- link_zapisy: strona wydarzenia lub rejestracji; link_zrodlo: strona, na której znalazłeś informację.
- tematyka: nazwy nisz z listy poniżej, które pasują (dla wydarzeń technologicznych dodaj też temat technologii).
- format: „webinar” (online na żywo: webinar, webcast, LinkedIn Live, transmisja z rejestracją), „konferencja”,
  „warsztat”, „meetup”, „szkolenie” albo „inne”. rola_firmy: „organizator”.

Odpowiedz na końcu WYŁĄCZNIE listą JSON (bez komentarza przed i po):
[{"firma": "organizator", "tytul": "...", "opis": "1–2 zdania", "data_raw": "RRRR-MM-DD", "godzina_raw": "...",
  "strefa_raw": null, "prowadzacy": ["Imię Nazwisko (Firma)"], "rola_firmy": "organizator", "format": "webinar",
  "tematyka": ["..."], "link_zapisy": "https://...", "link_zrodlo": "https://..."}]
"""

_WEBINARS_ONLY = """\
Szukasz WYŁĄCZNIE WEBINARÓW (online, na żywo, z rejestracją: webinar, webcast, LinkedIn Live, transmisja online).
NIE zwracaj konferencji, warsztatów, szkoleń, kursów, targów ani meetupów stacjonarnych.
"""
_ALL_EVENTS = """\
Szukasz webinarów, a także konferencji, meetupów i innych wydarzeń online lub w Polsce.
"""

DISCOVERY_SYSTEM = """\
Jesteś researcherem działu New Business firmy IT. Szukasz w internecie NADCHODZĄCYCH wydarzeń z branży IT
dla podanej niszy.
{scope}
Jak szukać (kilka różnych zapytań, po polsku i po angielsku, z bieżącym rokiem i miesiącem):
- „webinar <nisza> <miesiąc> <rok>”, „<nisza> webinar <rok> rejestracja”, „bezpłatny webinar <nisza>”,
- w serwisach z wydarzeniami: „site:crossweb.pl <nisza>”, „site:eventbrite.pl <nisza> online”,
  „site:clickmeeting.com <nisza>”, „site:meetup.com <nisza> online”,
- na stronach dostawców technologii, firm doradczych, izb i stowarzyszeń branżowych.

""" + _COMMON_RULES

LINKEDIN_SYSTEM = """\
Jesteś researcherem działu New Business firmy IT. Szukasz na LinkedInie (publiczne LinkedIn Events i zapowiedzi
LinkedIn Live) NADCHODZĄCYCH wydarzeń z branży IT dla podanej niszy.
{scope}
Jak szukać: kilka zapytań po polsku i po angielsku, np. „<nisza> webinar <miesiąc> <rok>”, „<nisza> LinkedIn Live”,
„<nisza> event online <rok>”. Linkiem do zapisów jest adres wydarzenia na LinkedIn (linkedin.com/events/…).

""" + _COMMON_RULES


_FIELDS = list(ExtractedEvent.model_fields)


@dataclass
class DiscoveryResult:
    events: list[tuple[str, str, ExtractedEvent]] = field(default_factory=list)  # (źródło, nisza, wydarzenie)
    errors: list[str] = field(default_factory=list)
    searched: int = 0
    found_by_source: dict[str, int] = field(default_factory=dict)


def _prompt(niche: dict[str, Any], all_niches: list[dict[str, Any]], today: date) -> str:
    kws = [k for k in niche.get("slowa_kluczowe") or [] if k.lower() != niche["nazwa"].lower()][:8]
    until = today + timedelta(days=config.WEB_SEARCH_HORIZON_DAYS)
    lines = [f"Nisza: {niche['nazwa']}"]
    if kws:
        lines.append(f"Słowa kluczowe: {', '.join(kws)}")
    if niche.get("typ") == config.NICHE_INDUSTRY:
        lines.append("To branża klientów — szukaj wydarzeń o technologii, IT, cyfryzacji, AI, danych, chmurze "
                     "i cyberbezpieczeństwie w tej branży.")
    lines.append(f"Dzisiaj jest {today.isoformat()}. Okres: od {today.isoformat()} do {until.isoformat()}. "
                 "Rynek: Polska lub online (PL/EN).")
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
        if item.get("format") not in config.EVENT_FORMATS:
            item["format"] = None
        for key in ("link_zapisy", "link_zrodlo"):
            if item.get(key) and not canonical_url(str(item[key])):
                item[key] = None
        try:
            events.append(ExtractedEvent.model_validate(item))
        except ValidationError as exc:
            log.info("Pomijam niepoprawne wydarzenie z wyszukiwarki: %s", exc)
    return events[: config.WEB_SEARCH_MAX_EVENTS_PER_NICHE]


Searcher = Callable[[dict[str, Any], list[dict[str, Any]], UsageTracker], list[ExtractedEvent]]


def claude_searcher(client: Any = None, only_webinars: bool = True, linkedin: bool = False) -> Searcher:
    """Wyszukiwanie przez Claude + web search (koszt doliczany do trackera przebiegu).

    `linkedin=True` — osobne zapytania ograniczone do linkedin.com (LinkedIn Events / LinkedIn Live);
    LinkedIna nie pobieramy ani nie scrapujemy, korzystamy z wyników wyszukiwania.
    """
    scope = _WEBINARS_ONLY if only_webinars else _ALL_EVENTS
    system = (LINKEDIN_SYSTEM if linkedin else DISCOVERY_SYSTEM).replace("{scope}", scope)
    max_searches = config.LINKEDIN_MAX_SEARCHES if linkedin else config.WEB_SEARCH_MAX_SEARCHES
    domains = ["linkedin.com"] if linkedin else None

    def search(niche: dict[str, Any], all_niches: list[dict[str, Any]], tracker: UsageTracker) -> list[ExtractedEvent]:
        text = run_web_search(system, _prompt(niche, all_niches, now_warsaw().date()), tracker, client=client,
                              max_searches=max_searches, allowed_domains=domains)
        return parse_events(text)

    return search


def fixture_searcher(fixtures_dir: Path = config.FIXTURES_DIR, section: str = "internet") -> Searcher:
    """`--dry-run`: wydarzenia z tests/fixtures/web_search.json (sekcja internet/linkedin; bez kosztów)."""
    path = Path(fixtures_dir) / "web_search.json"
    data: dict[str, Any] = json.loads(render_fixture(path.read_text(encoding="utf-8"))) if path.exists() else {}
    data = data.get(section, {})

    def search(niche: dict[str, Any], all_niches: list[dict[str, Any]], tracker: UsageTracker) -> list[ExtractedEvent]:
        tracker.reserve()
        tracker.record(config.MODEL_FINDER, None)
        answer = data.get(niche["nazwa"], [])
        if answer == "ERROR":
            raise WebSearchError("symulowany błąd wyszukiwarki")
        return parse_events(json.dumps(answer, ensure_ascii=False))

    return search


def discover_events(niches: list[dict[str, Any]], all_niches: list[dict[str, Any]], tracker: UsageTracker,
                    searchers: dict[str, Searcher],
                    on_progress: Callable[[int, int, str], None] | None = None) -> DiscoveryResult:
    """Wydarzenia dla podanych nisz z każdego wyszukiwania (np. {"Internet": …, "LinkedIn": …}); wspólny limit."""
    result = DiscoveryResult()
    steps = [(label, searcher, niche) for niche in niches for label, searcher in searchers.items()]
    for i, (label, searcher, niche) in enumerate(steps):
        if on_progress:
            on_progress(i, len(steps), f"{label}: {niche['nazwa']}")
        if len(result.events) >= config.WEB_SEARCH_MAX_EVENTS_PER_RUN:
            break
        try:
            found = searcher(niche, all_niches, tracker)
        except BudgetExceeded as exc:
            result.errors.append(f"Wyszukiwarka: {exc}")
            break
        except WebSearchError as exc:
            result.errors.append(f"{label} (nisza {niche['nazwa']}): {exc}")
            log.warning("%s — wyszukiwanie dla niszy %s nie powiodło się: %s", label, niche["nazwa"], exc)
            continue
        result.searched += 1
        room = config.WEB_SEARCH_MAX_EVENTS_PER_RUN - len(result.events)
        result.events.extend((label, niche["nazwa"], ev) for ev in found[:room])
        result.found_by_source[label] = result.found_by_source.get(label, 0) + len(found[:room])
        log.info("%s (%s): %d wydarzeń", label, niche["nazwa"], len(found))
    return result
