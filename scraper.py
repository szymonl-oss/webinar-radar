"""Pobieranie stron klientów docelowych i agregatorów (biblioteka `scrapling`).

Zasady: respektujemy robots.txt, własny User-Agent (bez podszywania się pod przeglądarkę),
opóźnienia między zapytaniami do tej samej domeny, timeout i max 2 ponowienia.
LinkedIn nie jest scrapowany (regulamin) — link zapisujemy tylko do ręcznego sprawdzenia.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote, quote_plus, urljoin, urlparse

import lxml.html
from protego import Protego

import config

log = logging.getLogger("webinar_radar.scraper")

KIND_CLIENT = "klient"
KIND_AGGREGATOR = "agregator"
KIND_WEB = "internet"  # strona wydarzenia znaleziona wyszukiwarką internetową

BLOCKED_DOMAINS = ("linkedin.com",)

_DROP_XPATH = (
    "//script|//style|//noscript|//template|//svg|//iframe|//form|//nav|//aside|//dialog"
    "|//*[@role='navigation']|//*[@aria-hidden='true']|//*[@hidden]"
    "|//header[not(ancestor::article) and not(ancestor::main) and not(ancestor::section)]"
    "|//footer[not(ancestor::article) and not(ancestor::main) and not(ancestor::section)]"
)
_BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "li", "ul", "ol", "tr", "table", "br", "h1", "h2", "h3", "h4",
    "h5", "h6", "header", "footer", "time", "dd", "dt", "dl", "figcaption", "blockquote", "pre", "td", "th",
}
# Linie, które zmieniają się bez zmiany treści wydarzeń (liczniki, „x minut temu”) — wyłączone z hasha.
_VOLATILE_LINE = re.compile(
    r"(\d+\s*(osób|osoby|osoba|zapisanych|uczestników|attendees|going|interested|views|wyświetleń))"
    r"|(\d+\s*(min|minut|godz|godzin|hours?|minutes?)\s*(temu|ago))|(©|copyright)",
    re.IGNORECASE,
)


# --- Modele danych ----------------------------------------------------------------------------


@dataclass
class Source:
    """Jedno źródło do pobrania (strona klienta lub wyszukiwanie w agregatorze)."""

    key: str
    nazwa: str
    url: str
    kind: str
    firma: str | None = None
    content_selector: str | None = None
    link_selector: str | None = None
    discover: bool = False


@dataclass
class FetchResponse:
    status: int
    url: str
    html: str


class FetchError(Exception):
    """Błąd sieci / timeout po wyczerpaniu ponowień."""


@dataclass
class PageResult:
    """Wynik pobrania jednej strony."""

    source: Source
    url: str
    ok: bool
    http_status: int | None = None
    error: str | None = None
    text: str = ""
    jsonld_events: list[dict[str, Any]] = field(default_factory=list)
    content_hash: str = ""
    changed: bool = True
    hash_key: str = ""
    links: list[str] = field(default_factory=list)  # odkryte podstrony z wydarzeniami


Fetch = Callable[[str], FetchResponse]


# --- Lista źródeł ----------------------------------------------------------------------------


def _norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().lower()


def build_sources(clients: list[dict[str, Any]], niches: list[dict[str, Any]], settings: dict[str, Any],
                  company: str | None = None, niche: str | None = None) -> list[Source]:
    """Źródła dla aktywnych firm i nisz.

    - strony WWW aktywnych firm,
    - agregatory z `{query}`: zapytanie na każdą aktywną niszę (nazwa niszy) oraz — jeśli włączone
      „szukaj firm w agregatorach” — na każdą aktywną firmę (nazwa firmy),
    - agregatory bez `{query}` (ogólna lista wydarzeń) tylko w pełnym przebiegu.
    `company` / `niche` zawężają przebieg do jednej firmy (jej strony + zapytania z jej nazwą) albo jednej niszy.
    """
    sources: list[Source] = []
    firms = [c for c in clients if c.get("aktywny", True)]
    if company:
        firms = [c for c in firms if _norm_name(c["nazwa"]) == _norm_name(company)]
    if not niche:
        for client in firms:
            for url in client.get("strony_www") or []:
                if any(d in urlparse(url).netloc for d in BLOCKED_DOMAINS):
                    continue  # LinkedIn tylko jako link do ręcznego sprawdzenia
                path = urlparse(url).path
                sources.append(Source(
                    key=f"{KIND_CLIENT}:{client['nazwa']}:{url}", nazwa=client["nazwa"], url=url, kind=KIND_CLIENT,
                    firma=client["nazwa"], discover=path in ("", "/"),
                ))

    queries: list[tuple[str, str]] = []  # (etykieta, zapytanie)
    if not company:
        for n in niches:
            if niche and _norm_name(n["nazwa"]) != _norm_name(niche):
                continue
            if not niche and not n.get("aktywna", True):
                continue
            queries.append((f"nisza: {n['nazwa']}", n["nazwa"]))
    if not niche and settings.get(config.SETTING_SEARCH_COMPANIES, True):
        queries.extend((f"firma: {c['nazwa']}", c["nazwa"]) for c in firms)

    active_aggs = set(settings.get(config.SETTING_AGGREGATORS) or [])
    for agg in config.AGGREGATORS:
        if agg["nazwa"] not in active_aggs:
            continue
        common = dict(kind=KIND_AGGREGATOR, content_selector=agg.get("content_selector") or None,
                      link_selector=agg.get("link_selector") or None)
        template = agg["search_url"]
        if "{query}" not in template:
            if not company and not niche:
                sources.append(Source(key=f"{KIND_AGGREGATOR}:{agg['nazwa']}", nazwa=agg["nazwa"], url=template, **common))
            continue
        in_query_string = "?" in template and template.index("{query}") > template.index("?")
        for label, query in queries:
            q = query.strip().lower()
            encoded = quote_plus(q) if in_query_string else quote(re.sub(r"\s+", "-", q))
            sources.append(Source(
                key=f"{KIND_AGGREGATOR}:{agg['nazwa']}:{label.replace(': ', ':')}", nazwa=f"{agg['nazwa']} ({label})",
                url=template.format(query=encoded), **common,
            ))
    return sources


# --- Pobieranie -------------------------------------------------------------------------------


def scrapling_fetch(url: str) -> FetchResponse:
    """Pobiera stronę przez `scrapling.fetchers.Fetcher` (HTTP, bez trybu stealth)."""
    from scrapling.fetchers import Fetcher  # import leniwy: dry-run i testy nie wymagają curl_cffi

    try:
        page = Fetcher.get(
            url,
            timeout=config.REQUEST_TIMEOUT_S,
            retries=1,  # ponowienia obsługujemy sami (także dla 5xx/429)
            headers={"User-Agent": config.USER_AGENT, "Accept-Language": "pl,en;q=0.8"},
            stealthy_headers=False,
            impersonate=None,
            follow_redirects="safe",
        )
    except Exception as exc:  # curl_cffi zgłasza własne typy wyjątków
        raise FetchError(f"{type(exc).__name__}: {exc}") from exc
    body = page.body
    html = body.decode(page.encoding or "utf-8", errors="replace") if isinstance(body, bytes) else str(body)
    return FetchResponse(status=int(page.status), url=str(page.url or url), html=html)


_PL_MONTHS_GEN = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia",
                  "września", "października", "listopada", "grudnia"]
_PLACEHOLDER = re.compile(r"\{\{D([+-]\d+)(?:\|(pl|dmy|iso))?\}\}")


def render_fixture(text: str, today: date | None = None) -> str:
    """Podmienia w fixture'ach `{{D+3}}`, `{{D-1|dmy}}`, `{{D+10|iso}}` na daty względem dziś,
    żeby `--dry-run` zawsze pokazywał wydarzenia dzisiejsze, nadchodzące i minione."""
    from dates import now_warsaw

    today = today or now_warsaw().date()

    def repl(m: re.Match[str]) -> str:
        d = today + timedelta(days=int(m.group(1)))
        fmt = m.group(2) or "pl"
        if fmt == "iso":
            return d.isoformat()
        if fmt == "dmy":
            return d.strftime("%d.%m.%Y")
        return f"{d.day} {_PL_MONTHS_GEN[d.month - 1]} {d.year}"

    return _PLACEHOLDER.sub(repl, text)


class FixtureFetcher:
    """Fetcher dla `--dry-run`: zwraca HTML z tests/fixtures/ zamiast łączyć się z internetem."""

    def __init__(self, fixtures_dir: Path = config.FIXTURES_DIR) -> None:
        self.dir = Path(fixtures_dir)
        mapping = self.dir / "pages.json"
        self.pages: dict[str, str] = json.loads(mapping.read_text(encoding="utf-8")) if mapping.exists() else {}

    def __call__(self, url: str) -> FetchResponse:
        name = self.pages.get(url)
        if name is None:  # wpisy zakończone „*” dopasowują prefiks adresu
            name = next((v for k, v in self.pages.items() if k.endswith("*") and url.startswith(k[:-1])), None)
        if name is None:
            return FetchResponse(404, url, "")
        if name.startswith("!"):  # symulacja błędu sieci, np. "!timeout"
            raise FetchError(f"Symulowany błąd: {name[1:]}")
        return FetchResponse(200, url, render_fixture((self.dir / name).read_text(encoding="utf-8")))


class Scraper:
    """Pobiera źródła z respektowaniem robots.txt, opóźnień i limitu ponowień."""

    def __init__(self, fetch: Fetch | None = None, delay_s: float = config.REQUEST_DELAY_S,
                 max_retries: int = config.MAX_RETRIES, sleep: Callable[[float], None] = time.sleep) -> None:
        self.fetch = fetch or scrapling_fetch
        self.delay_s = delay_s
        self.max_retries = max_retries
        self.sleep = sleep
        self._robots: dict[str, Protego | None] = {}
        self._robots_errors: dict[str, str] = {}
        self._robots_own_group: set[str] = set()  # strony z osobną grupą „User-agent: WebinarRadar”
        self._last_request: dict[str, float] = {}

    # robots.txt -----------------------------------------------------------------------------

    def _robots_for(self, url: str) -> Protego | None:
        """None = wszystko zabronione (robots.txt 5xx/niedostępny)."""
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        rp: Protego | None
        try:
            resp = self._get(origin + "/robots.txt", retries=0)
            if resp.status >= 500:
                rp = None
                self._robots_errors[origin] = f"robots.txt niedostępny (HTTP {resp.status})"
            elif resp.status >= 400:
                rp = Protego.parse("")  # brak robots.txt = wszystko dozwolone
            else:
                text = resp.html.lstrip("\ufeff")
                rp = Protego.parse(text)
                own = re.compile(rf"^\s*user-agent\s*:\s*{re.escape(config.ROBOTS_AGENT_TOKEN)}\s*$", re.I | re.M)
                if own.search(text):
                    self._robots_own_group.add(origin)
        except FetchError as exc:
            rp = None
            self._robots_errors[origin] = f"Brak połączenia: {exc}"
        self._robots[origin] = rp
        return rp

    def _agent(self, url: str) -> str:
        """Grupa reguł robots.txt: nasza, jeśli strona ją ma, inaczej ogólna „*”.

        Nie podajemy Protego pełnej nazwy bota, bo dopasowuje ona grupy po samym początku nazwy
        (np. „User-agent: web” blokowałoby „WebinarRadar”).
        """
        parsed = urlparse(url)
        own = f"{parsed.scheme}://{parsed.netloc}" in self._robots_own_group
        return config.ROBOTS_AGENT_TOKEN if own else "*"

    def allowed(self, url: str) -> bool:
        rp = self._robots_for(url)
        return rp is not None and rp.can_fetch(url, self._agent(url))

    def _blocked_reason(self, url: str) -> str:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._robots_errors:
            return self._robots_errors[origin]
        who = (f"reguła dla „{config.ROBOTS_AGENT_TOKEN}”" if origin in self._robots_own_group
               else "reguła dla wszystkich botów, User-agent: *")
        return f"Zablokowane przez robots.txt strony ({who})"

    # pobieranie -----------------------------------------------------------------------------

    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        delay = self.delay_s
        rp = self._robots.get(f"{urlparse(url).scheme}://{host}")
        if rp is not None:
            crawl_delay = rp.crawl_delay(self._agent(url))
            if crawl_delay:
                delay = max(delay, min(float(crawl_delay), 10.0))
        last = self._last_request.get(host)
        if last is not None and delay > 0:
            wait = delay - (time.monotonic() - last)
            if wait > 0:
                self.sleep(wait)
        self._last_request[host] = time.monotonic()

    def _get(self, url: str, retries: int | None = None) -> FetchResponse:
        retries = self.max_retries if retries is None else retries
        last_exc: Exception | None = None
        resp: FetchResponse | None = None
        for attempt in range(retries + 1):
            self._throttle(url)
            try:
                resp = self.fetch(url)
            except FetchError as exc:
                last_exc = exc
                resp = None
            if resp is not None and resp.status < 500 and resp.status != 429:
                return resp
            if attempt < retries:
                self.sleep(min(2.0 * (attempt + 1), 10.0))
        if resp is not None:
            return resp
        raise FetchError(str(last_exc) if last_exc else "Nieznany błąd pobierania")

    def fetch_page(self, source: Source, url: str | None = None) -> PageResult:
        """Pobiera i czyści jedną stronę. Nigdy nie rzuca wyjątku — błąd jest w PageResult."""
        url = url or source.url
        hash_key = source.key if url == source.url else f"{source.key}#{url}"
        if any(d in urlparse(url).netloc for d in BLOCKED_DOMAINS):
            return PageResult(source, url, False, error="Domena wykluczona (LinkedIn) — sprawdź ręcznie", hash_key=hash_key)
        try:
            if not self.allowed(url):
                return PageResult(source, url, False, error=self._blocked_reason(url), hash_key=hash_key)
            resp = self._get(url)
        except FetchError as exc:
            return PageResult(source, url, False, error=str(exc), hash_key=hash_key)
        if resp.status >= 400:
            return PageResult(source, url, False, http_status=resp.status, error=f"HTTP {resp.status}", hash_key=hash_key)
        try:
            text = html_to_text(resp.html, resp.url, source.content_selector, source.link_selector)
            events = extract_jsonld_events(resp.html, resp.url)
            links = discover_event_links(resp.html, resp.url) if source.discover and url == source.url else []
        except Exception as exc:  # uszkodzony HTML nie może zatrzymać przebiegu
            return PageResult(source, url, False, http_status=resp.status, error=f"Błąd parsowania: {exc}", hash_key=hash_key)
        return PageResult(
            source, resp.url, True, http_status=resp.status, text=text, jsonld_events=events,
            content_hash=content_hash(text, events), hash_key=hash_key, links=links,
        )

    def scrape(self, sources: Iterable[Source], previous_hash: Callable[[str], str | None],
               on_progress: Callable[[int, int, str], None] | None = None) -> list[PageResult]:
        """Pobiera wszystkie źródła (z odkrywaniem podstron dla stron głównych klientów)."""
        sources = list(sources)
        results: list[PageResult] = []
        for i, src in enumerate(sources):
            if on_progress:
                on_progress(i, len(sources), src.nazwa)
            page = self.fetch_page(src)
            pages = [page]
            if page.ok and src.discover:
                pages.extend(self.fetch_page(src, link) for link in page.links)
            for p in pages:
                if p.ok:
                    p.changed = previous_hash(p.hash_key) != p.content_hash
                results.append(p)
            log.info("Źródło %s: %s", src.nazwa, "ok" if page.ok else page.error)
        return results


# --- Czyszczenie HTML -------------------------------------------------------------------------


_HTML_PARSER = lxml.html.HTMLParser(encoding="utf-8")


def _parse_html(html: str) -> lxml.html.HtmlElement:
    if not html.strip():
        html = "<html><body></body></html>"
    # tekst jest już zdekodowany — wymuszamy UTF-8, inaczej lxml zakłada latin-1 dla bajtów bez <meta charset>
    return lxml.html.fromstring(html.encode("utf-8"), parser=_HTML_PARSER)


def html_to_text(html: str, base_url: str, content_selector: str | None = None,
                 link_selector: str | None = None) -> str:
    """HTML → czysty tekst (bez nawigacji, stopek, skryptów). Linki do wydarzeń jako „[url]”."""
    tree = _parse_html(html)
    keep_links: set[Any] | None = None
    if link_selector:
        try:
            keep_links = set(tree.cssselect(link_selector))
        except Exception:
            keep_links = None
    for el in tree.xpath(_DROP_XPATH):
        if el.getparent() is not None:
            el.drop_tree()
    roots = [tree]
    if content_selector:
        try:
            found = tree.cssselect(content_selector)
            if found:
                roots = found
        except Exception:
            pass
    for root in roots:
        for a in root.iter("a"):
            href = (a.get("href") or "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            if keep_links is not None and a not in keep_links:
                continue
            a.tail = f" [{urljoin(base_url, href)}]" + (a.tail or "")
        for el in root.iter():
            if isinstance(el.tag, str) and el.tag.lower() in _BLOCK_TAGS:
                el.tail = "\n" + (el.tail or "")
    raw = "\n".join(r.text_content() for r in roots)
    lines: list[str] = []
    for line in raw.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    return "\n".join(lines)


def content_hash(text: str, jsonld_events: list[dict[str, Any]] | None = None) -> str:
    """SHA-256 z oczyszczonego tekstu (bez linii zmiennych, np. liczników) i wydarzeń JSON-LD."""
    stable = "\n".join(l for l in text.splitlines() if not _VOLATILE_LINE.search(l))
    payload = stable + "\n" + json.dumps(jsonld_events or [], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def discover_event_links(html: str, base_url: str, limit: int = config.MAX_DISCOVERED_LINKS) -> list[str]:
    """Linki (ta sama domena) do podstron z wydarzeniami/webinarami ze strony głównej.

    Kolejność według priorytetu słów w DISCOVERY_KEYWORDS (webinar przed szkoleniem).
    """
    tree = _parse_html(html)
    base_host = urlparse(base_url).netloc.removeprefix("www.")
    ranked: dict[str, int] = {}
    for a in tree.iter("a"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = urljoin(base_url, href).split("#")[0]
        if urlparse(url).netloc.removeprefix("www.") != base_host or url.rstrip("/") == base_url.rstrip("/"):
            continue
        haystack = (url + " " + (a.text_content() or "")).lower()
        prio = next((i for i, k in enumerate(config.DISCOVERY_KEYWORDS) if k in haystack), None)
        if prio is not None and prio < ranked.get(url, 10**6):
            ranked[url] = prio
    return sorted(ranked, key=lambda u: (ranked[u], len(u)))[:limit]


# --- JSON-LD ----------------------------------------------------------------------------------


def _iter_jsonld_nodes(data: Any) -> Iterable[dict[str, Any]]:
    if isinstance(data, list):
        for item in data:
            yield from _iter_jsonld_nodes(item)
    elif isinstance(data, dict):
        yield data
        for key in ("@graph", "itemListElement", "item", "subEvent"):
            if key in data:
                yield from _iter_jsonld_nodes(data[key])


def _is_event(node: dict[str, Any]) -> bool:
    t = node.get("@type")
    types = t if isinstance(t, list) else [t]
    return any(isinstance(x, str) and x.endswith("Event") for x in types)


def _name(value: Any) -> str | None:
    if isinstance(value, dict):
        return value.get("name")
    if isinstance(value, list) and value:
        return _name(value[0])
    return value if isinstance(value, str) else None


def _is_online(node: dict[str, Any]) -> bool:
    """schema.org: eventAttendanceMode=Online albo location typu VirtualLocation."""
    mode = str(node.get("eventAttendanceMode") or "")
    loc = node.get("location")
    locs = loc if isinstance(loc, list) else [loc]
    virtual = any(isinstance(l, dict) and "Virtual" in str(l.get("@type")) for l in locs)
    return "Online" in mode or virtual


def extract_jsonld_events(html: str, page_url: str) -> list[dict[str, Any]]:
    """Wydarzenia `schema.org/*Event` z JSON-LD w formacie pól ekstrakcji (bez tematyki i firmy)."""
    tree = _parse_html(html)
    events: list[dict[str, Any]] = []
    for script in tree.xpath("//script[@type='application/ld+json']"):
        try:
            data = json.loads(script.text_content() or "")
        except json.JSONDecodeError:
            continue
        for node in _iter_jsonld_nodes(data):
            if not _is_event(node) or not node.get("name"):
                continue
            offers = node.get("offers")
            offer_url = _name({"name": offers.get("url")}) if isinstance(offers, dict) else None
            performers = node.get("performer") or []
            if isinstance(performers, dict):
                performers = [performers]
            organizer = _name(node.get("organizer"))
            url = node.get("url")
            events.append({
                "tytul": str(node["name"]).strip(),
                "opis": re.sub(r"\s+", " ", str(node.get("description") or ""))[:1500],
                "data_raw": node.get("startDate"),
                "godzina_raw": None,
                "strefa_raw": None,
                "prowadzacy": [n for n in (_name(p) for p in performers) if n],
                "organizator": organizer,
                "link_zapisy": urljoin(page_url, offer_url or url) if (offer_url or url) else None,
                "link_zrodlo": urljoin(page_url, url) if url else page_url,
                "online": _is_online(node),
            })
    return events
