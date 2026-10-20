"""Jednorazowe szukanie podstrony wydarzeń firmy dodanej samą nazwą (Claude + wyszukiwarka internetowa).

Wynik to tylko podpowiedź — użytkownik zatwierdza ją w dashboardzie, zanim trafi do `target_clients`.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ValidationError

import config
from costs import UsageTracker
from database import Database
from processor import canonical_url, normalize_text
from web_search import MAX_CONTINUATIONS, WebSearchError, extract_json, make_client, run_web_search

log = logging.getLogger("webinar_radar.company_finder")

FINDER_SYSTEM = """\
Znajdujesz w internecie oficjalne strony firmy, żeby dział New Business mógł śledzić jej webinary i wydarzenia.
Użyj wyszukiwarki. Szukaj przede wszystkim oficjalnej podstrony z wydarzeniami / webinarami / konferencjami
(np. /wydarzenia, /events, /webinary) na domenie firmy — nie agregatorów, nie mediów, nie LinkedIna.
Jeśli firma nie ma takiej podstrony, zostaw strona_wydarzen jako null. Nie zgaduj adresów, których nie widziałeś.

Odpowiedz na końcu WYŁĄCZNIE jednym obiektem JSON (bez komentarza przed i po):
{"strona_wydarzen": "https://..." | null, "strona_glowna": "https://..." | null,
 "linkedin": "https://www.linkedin.com/company/..." | null, "uwagi": "jedno zdanie po polsku"}
"""


class CompanyPages(BaseModel):
    """Podpowiedź adresów dla firmy."""

    strona_wydarzen: str | None = None
    strona_glowna: str | None = None
    linkedin: str | None = None
    uwagi: str = ""


class FinderError(WebSearchError):
    """Nie udało się znaleźć stron (brak klucza, błąd API, niepoprawna odpowiedź)."""


def _extract_json(text: str) -> CompanyPages:
    try:
        return CompanyPages.model_validate(extract_json(text, "{"))
    except (WebSearchError, ValidationError) as exc:
        raise FinderError(f"Niepoprawna odpowiedź z adresami: {exc}") from exc


def _clean(pages: CompanyPages) -> CompanyPages:
    """Odrzuca adresy, które nie są poprawnymi http(s) i pilnuje, by LinkedIn był tylko w polu linkedin."""

    def url_ok(u: str | None) -> str | None:
        if not u or not canonical_url(u):
            return None
        return u.strip()

    events, home, linkedin = url_ok(pages.strona_wydarzen), url_ok(pages.strona_glowna), url_ok(pages.linkedin)
    if events and "linkedin.com" in urlparse(events).netloc:
        linkedin, events = linkedin or events, None
    if home and "linkedin.com" in urlparse(home).netloc:
        linkedin, home = linkedin or home, None
    if linkedin and "linkedin.com" not in urlparse(linkedin).netloc:
        linkedin = None
    return CompanyPages(strona_wydarzen=events, strona_glowna=home, linkedin=linkedin, uwagi=pages.uwagi.strip())


def find_company_pages(nazwa: str, branza: str = "", db: Database | None = None, client: Any = None) -> CompanyPages:
    """Szuka podstrony wydarzeń firmy. Koszt (tokeny + wyszukiwania) zapisuje w `api_usage`, jeśli podano `db`."""
    nazwa = nazwa.strip()
    if not nazwa:
        raise FinderError("Podaj nazwę firmy")
    tracker = UsageTracker(max_calls=1 + MAX_CONTINUATIONS)
    prompt = f"Firma: {nazwa}" + (f"\nBranża: {branza}" if branza.strip() else "") + "\nRynek: Polska (jeśli dotyczy)."
    try:
        text = run_web_search(FINDER_SYSTEM, prompt, tracker, client=client or make_client())
    except WebSearchError as exc:
        raise FinderError(str(exc).replace("Model odmówił odpowiedzi", "Model odmówił odpowiedzi — dodaj adres ręcznie")
                          ) from exc
    finally:
        if db is not None and tracker.calls:
            db.record_api_usage(f"strona firmy: {nazwa}", config.MODEL_FINDER, tracker.tokens_in, tracker.tokens_out,
                                round(tracker.cost, 6))
        log.info("Szukanie stron %s: %d wywołań, %d wyszukiwań, koszt≈$%.4f", nazwa, tracker.calls, tracker.searches,
                 tracker.cost)
    return _clean(_extract_json(text))


def demo_company_pages(nazwa: str) -> CompanyPages:
    """Atrapa dla trybu demo (`--demo`) — bez API i bez kosztów."""
    slug = re.sub(r"\s+", "-", normalize_text(nazwa)) or "firma"
    return CompanyPages(
        strona_wydarzen=f"https://www.{slug}.pl/wydarzenia/",
        strona_glowna=f"https://www.{slug}.pl/",
        linkedin=f"https://www.linkedin.com/company/{slug}/",
        uwagi="[demo] Przykładowe adresy — w trybie demo nie łączymy się z internetem.",
    )
