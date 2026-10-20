"""Wspólne wywołanie Claude z narzędziem wyszukiwania w internecie (web search, wykonywane po stronie Anthropic).

Używane przez `company_finder` (strona wydarzeń firmy) i `web_discovery` (webinary dla nisz w całym internecie).
Same strony wydarzeń pobiera potem `scraper.py` (scrapling).
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import config
from costs import UsageTracker

log = logging.getLogger("webinar_radar.web_search")

MAX_CONTINUATIONS = 3  # wznowienia po stop_reason="pause_turn"


class WebSearchError(Exception):
    """Brak klucza, błąd API albo odpowiedź bez oczekiwanego JSON."""


def make_client() -> Any:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise WebSearchError("Brak ANTHROPIC_API_KEY — uzupełnij plik .env")
    import anthropic

    return anthropic.Anthropic(max_retries=2, timeout=180.0)


def run_web_search(system: str, prompt: str, tracker: UsageTracker, *, client: Any = None,
                   max_searches: int = config.FINDER_MAX_SEARCHES, allowed_domains: list[str] | None = None) -> str:
    """Wywołuje model z wyszukiwarką; obsługuje `pause_turn`. Tokeny i wyszukiwania dolicza do `tracker`.

    Zwraca tekst końcowej odpowiedzi. Rzuca WebSearchError (także BudgetExceeded z trackera przepuszcza dalej).
    """
    client = client or make_client()
    tool: dict[str, Any] = {"type": "web_search_20260209", "name": "web_search", "max_uses": max_searches}
    if allowed_domains:
        tool["allowed_domains"] = allowed_domains  # np. tylko linkedin.com
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    response: Any = None
    try:
        for _ in range(1 + MAX_CONTINUATIONS):
            tracker.reserve()
            response = client.messages.create(
                model=config.MODEL_FINDER,
                max_tokens=config.MAX_TOKENS_FINDER,
                system=system,
                messages=messages,
                tools=[tool],
                output_config={"effort": config.EFFORT_FINDER},
            )
            usage = getattr(response, "usage", None)
            tracker.record(config.MODEL_FINDER, usage)
            tracker.record_searches(getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0)
            if getattr(response, "stop_reason", None) != "pause_turn":
                break
            # serwerowa pętla wyszukiwania osiągnęła limit iteracji — wysyłamy turę ponownie, API wznawia
            messages = [{"role": "user", "content": prompt}, {"role": "assistant", "content": response.content}]
    except WebSearchError:
        raise
    except Exception as exc:
        name = type(exc).__name__
        if name == "BudgetExceeded":
            raise
        raise WebSearchError("Nieprawidłowy klucz API" if name == "AuthenticationError" else f"{name}: {exc}") from exc
    if getattr(response, "stop_reason", None) == "refusal":
        raise WebSearchError("Model odmówił odpowiedzi")
    if getattr(response, "stop_reason", None) == "max_tokens":
        log.warning("Odpowiedź wyszukiwarki ucięta (limit tokenów) — używam tego, co przyszło")
    # Przy cytowaniach odpowiedź jest pocięta na wiele bloków tekstu — także w środku napisów JSON,
    # więc sklejamy je bez separatora (to jeden ciągły tekst).
    return "".join(b.text for b in (getattr(response, "content", None) or []) if getattr(b, "type", None) == "text")


def extract_json(text: str, opening: str = "{") -> Any:
    """Pierwszy obiekt (`{`) albo lista (`[`) JSON z tekstu odpowiedzi."""
    closing = "}" if opening == "{" else "]"
    start, end = text.find(opening), text.rfind(closing)
    if start < 0 or end <= start:
        raise WebSearchError("Model nie zwrócił JSON")
    chunk = text[start : end + 1]
    try:
        return json.loads(chunk)
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(chunk, strict=False)  # dopuszcza znaki nowej linii w napisach
    except json.JSONDecodeError as exc:
        raise WebSearchError(f"Niepoprawny JSON: {exc}") from exc
