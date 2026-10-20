import json

import pytest

import config
from scraper import (
    KIND_AGGREGATOR,
    FetchError,
    FetchResponse,
    FixtureFetcher,
    Scraper,
    Source,
    build_sources,
    content_hash,
    discover_event_links,
    extract_jsonld_events,
    html_to_text,
)

PAGE = """<html><head><title>T</title><script>var x=1;</script><style>.a{}</style></head><body>
<header><nav><a href="/o-nas">O nas</a></nav></header>
<main><article><header><h2>Webinar: AI w bankowości</h2></header>
<p>12 listopada 2026, 10:00 CET</p><a href="/zapisy/ai">Zapisz się</a></article>
<p>Licznik: 154 osób zapisanych</p></main>
<footer>© 2026 ACME, <a href="/polityka">Polityka</a></footer></body></html>"""


def test_html_to_text_removes_chrome_and_keeps_links():
    text = html_to_text(PAGE, "https://acme.pl/wydarzenia/")
    assert "Webinar: AI w bankowości" in text  # nagłówek wewnątrz <article> zostaje
    assert "O nas" not in text and "Polityka" not in text and "var x" not in text
    assert "[https://acme.pl/zapisy/ai]" in text


def test_content_selector_and_link_selector():
    text = html_to_text(PAGE, "https://acme.pl/", content_selector="article", link_selector="a[href*='/nie-ma/']")
    assert "Licznik" not in text and "Zapisz się" in text and "[https://" not in text


def test_hash_ignores_volatile_counters():
    a = html_to_text(PAGE, "https://acme.pl/")
    b = html_to_text(PAGE.replace("154 osób", "155 osób"), "https://acme.pl/")
    c = html_to_text(PAGE.replace("10:00", "11:00"), "https://acme.pl/")
    assert content_hash(a) == content_hash(b) != content_hash(c)


def test_jsonld_events():
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "Organization", "name": "ACME"},
        {"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "item": {
            "@type": "EducationEvent", "name": "Cloud FinOps w praktyce", "startDate": "2026-11-12T10:00:00+01:00",
            "url": "/e/finops", "organizer": {"name": "Chmura Sp. z o.o."},
            "performer": [{"@type": "Person", "name": "Anna Nowak"}],
            "offers": {"url": "https://bilety.pl/finops"}}}]},
    ]}
    html = f'<html><body><script type="application/ld+json">{json.dumps(ld)}</script>' \
           '<script type="application/ld+json">{zepsuty</script></body></html>'
    ev = extract_jsonld_events(html, "https://agg.pl/lista")
    assert len(ev) == 1
    e = ev[0]
    assert e["tytul"] == "Cloud FinOps w praktyce" and e["prowadzacy"] == ["Anna Nowak"]
    assert e["link_zapisy"] == "https://bilety.pl/finops" and e["link_zrodlo"] == "https://agg.pl/e/finops"
    assert e["organizator"] == "Chmura Sp. z o.o."


def test_discover_event_links():
    html = '<a href="/wydarzenia/">Wydarzenia</a><a href="https://inna.pl/webinar">X</a><a href="/kontakt">K</a>' \
           '<a href="/blog">Nasze webinary</a>'
    assert discover_event_links(html, "https://www.acme.pl/") == ["https://www.acme.pl/blog", "https://www.acme.pl/wydarzenia/"]
    html2 = '<a href="/szkolenia/">Szkolenia</a><a href="/webinary/">Webinary</a>'
    assert discover_event_links(html2, "https://acme.pl/", limit=1) == ["https://acme.pl/webinary/"]


class FakeFetch:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        v = self.pages.get(url, 404)
        if isinstance(v, Exception):
            raise v
        if isinstance(v, int):
            return FetchResponse(v, url, "")
        return FetchResponse(200, url, v)


def _scraper(pages):
    fetch = FakeFetch(pages)
    return Scraper(fetch=fetch, delay_s=0, sleep=lambda s: None), fetch


SRC = Source(key="klient:ACME:https://acme.pl/", nazwa="ACME", url="https://acme.pl/", kind="klient", firma="ACME",
             discover=True)


def test_robots_disallow():
    s, fetch = _scraper({"https://acme.pl/robots.txt": "User-agent: *\nDisallow: /", "https://acme.pl/": PAGE})
    r = s.fetch_page(SRC)
    assert not r.ok and "robots" in r.error and "https://acme.pl/" not in fetch.calls


def test_robots_rules_for_other_bots_do_not_apply():
    robots = ("User-agent: monitoring\nDisallow: /\n\nUser-agent: robot\nDisallow: /\n\n"
              "User-agent: web\nDisallow: /\n\nUser-agent: *\nAllow: /\n")
    s, _ = _scraper({"https://acme.pl/robots.txt": robots, "https://acme.pl/": PAGE})
    assert s.allowed("https://acme.pl/wydarzenia/")


def test_robots_reason_names_the_rule():
    s, _ = _scraper({"https://acme.pl/robots.txt": "User-agent: WebinarRadar\nDisallow: /\n"})
    r = s.fetch_page(Source(key="k", nazwa="ACME", url="https://acme.pl/x", kind="klient"))
    assert "webinarradar" in r.error.lower()
    s2, _ = _scraper({"https://b.pl/robots.txt": "User-agent: *\nDisallow: /\n"})
    assert s2.site_blocked("https://b.pl/a/b") and "wszystkich botów" in s2.fetch_page(
        Source(key="k", nazwa="B", url="https://b.pl/a", kind="klient")).error


def test_robots_missing_allows_and_discovery():
    home = '<main><a href="/wydarzenia/">Wydarzenia</a></main>'
    s, fetch = _scraper({"https://acme.pl/": home, "https://acme.pl/wydarzenia/": PAGE})
    results = s.scrape([SRC], previous_hash=lambda k: None)
    assert [r.url for r in results] == ["https://acme.pl/", "https://acme.pl/wydarzenia/"]
    assert results[1].hash_key == "klient:ACME:https://acme.pl/#https://acme.pl/wydarzenia/"
    assert all(r.ok and r.changed for r in results)


def test_network_down_reported_as_connection_error():
    s, fetch = _scraper({"https://acme.pl/robots.txt": FetchError("Could not resolve host"),
                         "https://acme.pl/": FetchError("Could not resolve host")})
    r = s.fetch_page(Source(key="k", nazwa="ACME", url="https://acme.pl/", kind="klient"))
    assert not r.ok and r.error.startswith("Brak połączenia") and "robots" not in r.error.lower()


def test_unchanged_page_flagged():
    s, _ = _scraper({"https://acme.pl/": PAGE})
    src = Source(key="k", nazwa="ACME", url="https://acme.pl/", kind="klient")
    first = s.scrape([src], previous_hash=lambda k: None)[0]
    second = s.scrape([src], previous_hash=lambda k: first.content_hash)[0]
    assert first.changed and not second.changed


def test_retries_then_error_does_not_raise():
    s, fetch = _scraper({"https://acme.pl/": FetchError("timeout")})
    src = Source(key="k", nazwa="ACME", url="https://acme.pl/", kind="klient")
    r = s.scrape([src], previous_hash=lambda k: None)[0]
    assert not r.ok and "timeout" in r.error
    assert fetch.calls.count("https://acme.pl/") == 1 + config.MAX_RETRIES


def test_http_5xx_retried_and_reported():
    s, fetch = _scraper({"https://acme.pl/": 503})
    src = Source(key="k", nazwa="ACME", url="https://acme.pl/", kind="klient")
    r = s.fetch_page(src)
    assert not r.ok and r.http_status == 503 and fetch.calls.count("https://acme.pl/") == 3


def test_linkedin_never_fetched():
    s, fetch = _scraper({})
    src = Source(key="k", nazwa="X", url="https://www.linkedin.com/company/x/", kind="klient")
    r = s.fetch_page(src)
    assert not r.ok and fetch.calls == []


CLIENTS = [
    {"nazwa": "ACME", "aktywny": True, "strony_www": ["https://acme.pl/", "https://linkedin.com/company/acme"]},
    {"nazwa": "Bank Nowy", "aktywny": True, "strony_www": []},  # sama nazwa — tylko agregatory
    {"nazwa": "Uśpiony", "aktywny": False, "strony_www": ["https://off.pl/"]},
]
NICHES = [
    {"nazwa": "AI", "slowa_kluczowe": ["ai"], "aktywna": True},
    {"nazwa": "Fintech", "slowa_kluczowe": ["płatności"], "aktywna": True},
    {"nazwa": "HR", "slowa_kluczowe": [], "aktywna": False},
]
SETTINGS = {config.SETTING_AGGREGATORS: ["Crossweb", "Eventbrite", "Meetup"], config.SETTING_SEARCH_COMPANIES: True}


def test_build_sources_full_run():
    srcs = build_sources(CLIENTS, NICHES, SETTINGS)
    names = [s.nazwa for s in srcs]
    assert "ACME" in names and "Uśpiony" not in names and "Konferencje Bankowe" not in names
    assert not any("linkedin" in s.url for s in srcs) and not any("off.pl" in s.url for s in srcs)
    assert "Crossweb" in names  # ogólna lista bez {query}
    eb = [s for s in srcs if s.nazwa.startswith("Eventbrite")]
    assert [s.nazwa for s in eb] == ["Eventbrite (nisza: AI)", "Eventbrite (nisza: Fintech)",
                                     "Eventbrite (firma: ACME)", "Eventbrite (firma: Bank Nowy)"]
    assert eb[3].url == "https://www.eventbrite.pl/d/poland/bank-nowy--events/"
    assert eb[3].key == "agregator:Eventbrite:firma:Bank Nowy" and eb[3].kind == KIND_AGGREGATOR
    meetup = next(s for s in srcs if s.nazwa == "Meetup (nisza: Fintech)")
    assert "keywords=fintech" in meetup.url


def test_build_sources_company_search_toggle():
    srcs = build_sources(CLIENTS, NICHES, {**SETTINGS, config.SETTING_SEARCH_COMPANIES: False})
    assert not any("firma:" in s.nazwa for s in srcs)


def test_build_sources_single_company():
    srcs = build_sources(CLIENTS, NICHES, SETTINGS, company="bank nowy")
    assert [s.nazwa for s in srcs] == ["Eventbrite (firma: Bank Nowy)", "Meetup (firma: Bank Nowy)"]
    acme = build_sources(CLIENTS, NICHES, SETTINGS, company="ACME")
    assert [s.nazwa for s in acme] == ["ACME", "Eventbrite (firma: ACME)", "Meetup (firma: ACME)"]


def test_build_sources_single_niche_even_if_inactive():
    srcs = build_sources(CLIENTS, NICHES, SETTINGS, niche="hr")
    assert [s.nazwa for s in srcs] == ["Eventbrite (nisza: HR)", "Meetup (nisza: HR)"]


def test_fixture_fetcher(tmp_path):
    (tmp_path / "a.html").write_text("<p>{{D+1|iso}}</p>", encoding="utf-8")
    (tmp_path / "pages.json").write_text(json.dumps({"https://a.pl/": "a.html", "https://b.pl/*": "a.html",
                                                     "https://c.pl/": "!timeout"}), encoding="utf-8")
    f = FixtureFetcher(tmp_path)
    assert f("https://a.pl/").status == 200 and "{{" not in f("https://a.pl/").html
    assert f("https://b.pl/x?q=1").status == 200
    assert f("https://zzz.pl/").status == 404
    with pytest.raises(FetchError):
        f("https://c.pl/")
