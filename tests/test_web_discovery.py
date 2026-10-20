import json
from types import SimpleNamespace

import pytest

import config
from costs import UsageTracker
from scraper import KIND_WEB
from web_discovery import claude_searcher, discover_sources, parse_urls
from web_search import WebSearchError


def _resp(text, stop="end_turn"):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=8000, output_tokens=500,
                                                 server_tool_use=SimpleNamespace(web_search_requests=3)))


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self.responses.pop(0)


EVENTS = [
    {"url": "https://bank-it.pl/konferencja-2026/", "tytul": "IT w bankowości", "data": "2026-11-20"},
    {"url": "https://bank-it.pl/konferencja-2026?utm_source=google", "tytul": "duplikat", "data": None},
    {"url": "https://www.linkedin.com/events/123/", "tytul": "LinkedIn", "data": None},
    {"url": "nie-url", "tytul": "zły", "data": None},
    {"url": "https://www.facebook.com/events/1", "tytul": "FB", "data": None},
    {"url": "https://www.meetup.com/fintech-warsaw/events/42/", "tytul": "Fintech meetup", "data": "2026-11-05"},
]
BANK = {"nazwa": "Bankowość", "slowa_kluczowe": ["bank", "KNF"], "typ": config.NICHE_INDUSTRY, "aktywna": True}


def test_parse_urls_filters_and_dedupes():
    urls = parse_urls("Znalezione:\n" + json.dumps(EVENTS))
    assert urls == ["https://bank-it.pl/konferencja-2026/", "https://www.meetup.com/fintech-warsaw/events/42/"]
    with pytest.raises(WebSearchError):
        parse_urls("brak wyników")


def test_claude_searcher_prompt_and_cost():
    client = FakeClient([_resp(json.dumps(EVENTS))])
    tracker = UsageTracker()
    urls = claude_searcher(client)(BANK, tracker)
    assert len(urls) == 2
    call = client.calls[0]
    assert call["tools"][0]["type"] == "web_search_20260209"
    assert call["tools"][0]["max_uses"] == config.WEB_SEARCH_MAX_SEARCHES
    prompt = call["messages"][0]["content"]
    assert "Nisza: Bankowość" in prompt and "KNF" in prompt and "branża klientów" in prompt
    assert tracker.calls == 1 and tracker.searches == 3
    assert tracker.cost == pytest.approx(8000 * 2e-6 + 500 * 1e-5 + 0.03)


def test_discover_sources_dedupes_across_niches_and_reports_errors():
    def searcher(niche, tracker):
        if niche["nazwa"] == "Zepsuta":
            raise WebSearchError("timeout")
        return ["https://a.pl/e1", "https://a.pl/e1/?utm_source=x", "https://b.pl/e2"]

    niches = [{"nazwa": "AI"}, {"nazwa": "Zepsuta"}, {"nazwa": "Cloud"}]
    res = discover_sources(niches, UsageTracker(), searcher)
    assert [s.url for s in res.sources] == ["https://a.pl/e1", "https://b.pl/e2"]
    assert all(s.kind == KIND_WEB and s.nazwa == "Internet (AI)" for s in res.sources)
    assert res.sources[0].key == "internet:https://a.pl/e1"
    assert res.errors == ["Wyszukiwarka (nisza Zepsuta): timeout"]


def test_discover_sources_respects_run_limit(monkeypatch):
    monkeypatch.setattr(config, "WEB_SEARCH_MAX_URLS_PER_RUN", 3)
    res = discover_sources([{"nazwa": "A"}, {"nazwa": "B"}], UsageTracker(),
                           lambda n, t: [f"https://{n['nazwa'].lower()}.pl/{i}" for i in range(5)])
    assert len(res.sources) == 3


def test_budget_stops_discovery():
    tracker = UsageTracker(max_calls=1)

    def searcher(niche, tr):
        tr.reserve()
        return [f"https://{niche['nazwa']}.pl/x"]

    res = discover_sources([{"nazwa": "a"}, {"nazwa": "b"}], tracker, searcher)
    assert len(res.sources) == 1 and "limit" in res.errors[0]


def test_robots_prefilter_and_skip_domains():
    urls = ["https://zly.pl/a", "https://czesciowo.pl/b", "https://dobry.pl/c", "https://pominiety.pl/d"]
    res = discover_sources(
        [{"nazwa": "AI"}], UsageTracker(), lambda n, t: urls,
        is_allowed=lambda u: "dobry" in u, site_blocked=lambda u: "zly" in u, skip_domains=["pominiety.pl"],
    )
    assert [s.url for s in res.sources] == ["https://dobry.pl/c"]
    assert res.robots_skipped == ["https://zly.pl/a", "https://czesciowo.pl/b", "https://pominiety.pl/d"]
    assert res.blocked_domains == ["zly.pl"]


def test_skip_domains_go_into_prompt():
    client = FakeClient([_resp("[]")])
    claude_searcher(client, skip_domains=["zoom.us", "sap.com"])(BANK, UsageTracker())
    assert "Pomiń te domeny" in client.calls[0]["messages"][0]["content"] and "zoom.us" in client.calls[0]["messages"][0]["content"]


def _blocks_resp(parts, stop="end_turn"):
    content = [SimpleNamespace(type="server_tool_use")] + [SimpleNamespace(type="text", text=t) for t in parts]
    return SimpleNamespace(content=content, stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=10,
                                                 server_tool_use=SimpleNamespace(web_search_requests=1)))


def test_json_split_by_citations_inside_strings():
    # odpowiedź z cytowaniami przychodzi w kawałkach, także w środku tytułu
    parts = ['Na podstawie wyszukiwania [1]: [{"url": "https://bank-it.pl/konf/", "tytul": "IT w ',
             'bankowości 2026", "data": "2026-11-20"}, {"url": "https://ai.pl/w/", "tytul": "AI", "data": null}]']
    urls = claude_searcher(FakeClient([_blocks_resp(parts)]))(BANK, UsageTracker())
    assert urls == ["https://bank-it.pl/konf/", "https://ai.pl/w/"]


def test_broken_json_falls_back_to_urls_in_text():
    text = ('Znalazłem: [{"url": "https://a.pl/webinar-1/", "tytul": "A" ... '
            'oraz https://b.pl/event?id=2. Także (https://www.linkedin.com/events/9)')
    assert parse_urls(text) == ["https://a.pl/webinar-1/", "https://b.pl/event?id=2"]


def test_truncated_response_still_yields_urls():
    resp = _blocks_resp(['[{"url": "https://a.pl/x/", "tytul": "A"}, {"url": "https://b.pl/y/", "tyt'],
                        stop="max_tokens")
    urls = claude_searcher(FakeClient([resp]))(BANK, UsageTracker())
    assert urls == ["https://a.pl/x/", "https://b.pl/y/"]
