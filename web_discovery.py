"""Szukanie webinarów w całym internecie: wyszukiwarka Claude zwraca adresy stron wydarzeń dla każdej niszy,
a strony pobiera i czyta `scraper.py` (scrapling, z respektowaniem robots.txt).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import config
from costs import BudgetExceeded, UsageTracker
from dates import now_warsaw
from processor import canonical_url
from scraper import BLOCKED_DOMAINS, KIND_WEB, Source
from web_search import WebSearchError, extract_json, run_web_search

log = logging.getLogger("webinar_radar.web_discovery")

DISCOVERY_SYSTEM = """\
Szukasz w internecie NADCHODZĄCYCH wydarzeń (webinary, konferencje, meetupy, eventy online i w Polsce) dla działu
New Business firmy IT. Użyj wyszukiwarki (po polsku i po angielsku). Zwracaj tylko konkretne strony pojedynczych
wydarzeń (strona organizatora albo strona rejestracji), z terminem w podanym okresie. Pomiń: nagrania archiwalne,
artykuły, listy wyników wyszukiwania, LinkedIn, Facebook. Nie zgaduj adresów, których nie widziałeś w wynikach.

Odpowiedz na końcu WYŁĄCZNIE listą JSON (bez komentarza):
[{"url": "https://...", "tytul": "...", "data": "RRRR-MM-DD lub null"}]
"""


@dataclass
class DiscoveryResult:
    sources: list[Source] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    robots_skipped: list[str] = field(default_factory=list)  # adresy pominięte, bo robots.txt zabrania
    blocked_domains: list[str] = field(default_factory=list)  # domeny blokujące całą stronę (do zapamiętania)


def domain_of(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def _prompt(niche: dict[str, Any], today: date, skip_domains: list[str] | None = None) -> str:
    kws = [k for k in niche.get("slowa_kluczowe") or [] if k.lower() != niche["nazwa"].lower()][:8]
    until = today + timedelta(days=config.WEB_SEARCH_HORIZON_DAYS)
    lines = [f"Nisza: {niche['nazwa']}"]
    if kws:
        lines.append(f"Słowa kluczowe: {', '.join(kws)}")
    if niche.get("typ") == config.NICHE_INDUSTRY:
        lines.append("To branża klientów — szukaj wydarzeń o technologii/IT/cyfryzacji w tej branży.")
    lines.append(f"Okres: od {today.isoformat()} do {until.isoformat()}. Rynek: Polska lub online.")
    lines.append(f"Podaj maksymalnie {config.WEB_SEARCH_MAX_URLS_PER_NICHE} wydarzeń.")
    if skip_domains:
        lines.append("Pomiń te domeny (nie pozwalają na automatyczne pobieranie): " + ", ".join(skip_domains[:40]))
    return "\n".join(lines)


def _valid_url(url: Any) -> str | None:
    if not isinstance(url, str) or not canonical_url(url):
        return None
    host = urlparse(url).netloc.lower()
    if any(d in host for d in BLOCKED_DOMAINS + ("facebook.com",)):
        return None
    return url.strip()


_URL_RE = re.compile(r"https?://[^\s\"'<>\)\]\}]+")


def parse_urls(text: str) -> list[str]:
    """Adresy z odpowiedzi modelu: lista JSON, a gdy JSON jest uszkodzony — wszystkie adresy z tekstu.
    Niepoprawne i zablokowane domeny pomijane."""
    try:
        data = extract_json(text, "[")
        if not isinstance(data, list):
            raise WebSearchError("Oczekiwano listy wydarzeń")
        candidates = [item.get("url") if isinstance(item, dict) else item for item in data]
    except WebSearchError:
        candidates = [u.rstrip(".,;:") for u in _URL_RE.findall(text)]
        if not candidates:
            raise
        log.info("Odpowiedź bez poprawnego JSON — biorę %d adresów z tekstu", len(candidates))
    urls: list[str] = []
    for item in candidates:
        url = _valid_url(item)
        if url and canonical_url(url) not in {canonical_url(u) for u in urls}:
            urls.append(url)
    return urls[: config.WEB_SEARCH_MAX_URLS_PER_NICHE]


Searcher = Callable[[dict[str, Any], UsageTracker], list[str]]


def claude_searcher(client: Any = None, skip_domains: list[str] | None = None) -> Searcher:
    """Wyszukiwanie przez Claude + web search (koszt doliczany do trackera przebiegu)."""

    def search(niche: dict[str, Any], tracker: UsageTracker) -> list[str]:
        text = run_web_search(DISCOVERY_SYSTEM, _prompt(niche, now_warsaw().date(), skip_domains), tracker,
                              client=client, max_searches=config.WEB_SEARCH_MAX_SEARCHES)
        return parse_urls(text)

    return search


def fixture_searcher(fixtures_dir: Path = config.FIXTURES_DIR) -> Searcher:
    """`--dry-run`: adresy z tests/fixtures/web_search.json (bez internetu i kosztów)."""
    path = Path(fixtures_dir) / "web_search.json"
    data: dict[str, list[str]] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def search(niche: dict[str, Any], tracker: UsageTracker) -> list[str]:
        tracker.reserve()
        tracker.record(config.MODEL_FINDER, None)
        return data.get(niche["nazwa"], [])

    return search


def discover_sources(niches: list[dict[str, Any]], tracker: UsageTracker, searcher: Searcher,
                     on_progress: Callable[[int, int, str], None] | None = None,
                     is_allowed: Callable[[str], bool] | None = None,
                     site_blocked: Callable[[str], bool] | None = None,
                     skip_domains: list[str] | None = None) -> DiscoveryResult:
    """Źródła „Internet (nisza)” dla podanych nisz; wspólny limit adresów na przebieg, bez duplikatów.

    `is_allowed` (robots.txt) odsiewa adresy od razu — zablokowane nie są pobierane ani zgłaszane jako błąd;
    domeny blokujące całą stronę trafiają do `blocked_domains`, żeby wyszukiwarka je potem pomijała.
    """
    result = DiscoveryResult()
    seen: set[str] = set()
    skip = set(skip_domains or [])
    for i, niche in enumerate(niches):
        if on_progress:
            on_progress(i, len(niches), niche["nazwa"])
        if len(result.sources) >= config.WEB_SEARCH_MAX_URLS_PER_RUN:
            break
        try:
            urls = searcher(niche, tracker)
        except BudgetExceeded as exc:
            result.errors.append(f"Wyszukiwarka: {exc}")
            break
        except WebSearchError as exc:
            result.errors.append(f"Wyszukiwarka (nisza {niche['nazwa']}): {exc}")
            log.warning("Wyszukiwanie dla niszy %s nie powiodło się: %s", niche["nazwa"], exc)
            continue
        for url in urls:
            canon = canonical_url(url)
            if not canon or canon in seen or len(result.sources) >= config.WEB_SEARCH_MAX_URLS_PER_RUN:
                continue
            seen.add(canon)
            if domain_of(url) in skip:
                result.robots_skipped.append(url)
                continue
            if is_allowed is not None and not is_allowed(url):
                result.robots_skipped.append(url)
                if site_blocked is not None and site_blocked(url):
                    skip.add(domain_of(url))
                    result.blocked_domains.append(domain_of(url))
                continue
            result.sources.append(Source(
                key=f"{KIND_WEB}:{canon}", nazwa=f"Internet ({niche['nazwa']})", url=url, kind=KIND_WEB,
            ))
        log.info("Internet (%s): %d adresów", niche["nazwa"], len(urls))
    return result
