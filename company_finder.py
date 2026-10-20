"""Jednorazowe szukanie podstrony wydarzeń firmy dodanej samą nazwą (Claude + wyszukiwarka internetowa).

Wynik to tylko podpowiedź — użytkownik zatwierdza ją w dashboardzie, zanim trafi do `target_clients`.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ValidationError

import config
from costs import WEB_SEARCH_COST_USD, UsageTracker
from database import Database
from processor import canonical_url, normalize_text

log = logging.getLogger("webinar_radar.company_finder")

MAX_CONTINUATIONS = 3  # wznowienia po stop_reason="pause_turn"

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


class FinderError(Exception):
    """Nie udało się znaleźć stron (brak klucza, błąd API, niepoprawna odpowiedź)."""


def _extract_json(text: str) -> CompanyPages:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise FinderError("Model nie zwrócił JSON z adresami")
    try:
        data = json.loads(text[start : end + 1])
        return CompanyPages.model_validate(data)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise FinderError(f"Niepoprawny JSON z adresami: {exc}") from exc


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


def _final_text(response: Any) -> str:
    return "\n".join(b.text for b in (getattr(response, "content", None) or []) if getattr(b, "type", None) == "text")


def find_company_pages(nazwa: str, branza: str = "", db: Database | None = None, client: Any = None) -> CompanyPages:
    """Szuka podstrony wydarzeń firmy. Koszt (tokeny + wyszukiwania) zapisuje w `api_usage`, jeśli podano `db`."""
    nazwa = nazwa.strip()
    if not nazwa:
        raise FinderError("Podaj nazwę firmy")
    if client is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise FinderError("Brak ANTHROPIC_API_KEY — uzupełnij plik .env, żeby szukać stron automatycznie")
        import anthropic

        client = anthropic.Anthropic(max_retries=2, timeout=180.0)

    tracker = UsageTracker(max_calls=1 + MAX_CONTINUATIONS)
    searches = 0
    prompt = f"Firma: {nazwa}" + (f"\nBranża: {branza}" if branza.strip() else "") + "\nRynek: Polska (jeśli dotyczy)."
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    response: Any = None
    try:
        for _ in range(1 + MAX_CONTINUATIONS):
            tracker.reserve()
            response = client.messages.create(
                model=config.MODEL_FINDER,
                max_tokens=config.MAX_TOKENS_FINDER,
                system=FINDER_SYSTEM,
                messages=messages,
                tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": config.FINDER_MAX_SEARCHES}],
                output_config={"effort": config.EFFORT_FINDER},
            )
            usage = getattr(response, "usage", None)
            tracker.record(config.MODEL_FINDER, usage)
            stu = getattr(usage, "server_tool_use", None)
            searches += int(getattr(stu, "web_search_requests", 0) or 0)
            if getattr(response, "stop_reason", None) != "pause_turn":
                break
            # serwerowa pętla wyszukiwania osiągnęła limit iteracji — wysyłamy turę ponownie, API wznawia
            messages = [{"role": "user", "content": prompt}, {"role": "assistant", "content": response.content}]
    except FinderError:
        raise
    except Exception as exc:  # błędy API (sieć, limit, klucz)
        name = type(exc).__name__
        raise FinderError("Nieprawidłowy klucz API" if name == "AuthenticationError" else f"{name}: {exc}") from exc
    finally:
        cost = tracker.cost + searches * WEB_SEARCH_COST_USD
        if db is not None and tracker.calls:
            db.record_api_usage(f"strona firmy: {nazwa}", config.MODEL_FINDER, tracker.tokens_in, tracker.tokens_out,
                                round(cost, 6))
        log.info("Szukanie stron %s: %d wywołań, %d wyszukiwań, koszt≈$%.4f", nazwa, tracker.calls, searches, cost)

    if getattr(response, "stop_reason", None) == "refusal":
        raise FinderError("Model odmówił odpowiedzi — dodaj adres ręcznie")
    return _clean(_extract_json(_final_text(response)))


def demo_company_pages(nazwa: str) -> CompanyPages:
    """Atrapa dla trybu demo (`--demo`) — bez API i bez kosztów."""
    slug = re.sub(r"\s+", "-", normalize_text(nazwa)) or "firma"
    return CompanyPages(
        strona_wydarzen=f"https://www.{slug}.pl/wydarzenia/",
        strona_glowna=f"https://www.{slug}.pl/",
        linkedin=f"https://www.linkedin.com/company/{slug}/",
        uwagi="[demo] Przykładowe adresy — w trybie demo nie łączymy się z internetem.",
    )
