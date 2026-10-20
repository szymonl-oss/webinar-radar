import json
from datetime import datetime
from types import SimpleNamespace

import pytest

import config
from costs import UsageTracker
from database import Database
from dates import WARSAW
from processor import ExtractedEvent, Processor
from web_discovery import claude_searcher, discover_events, parse_events
from web_search import WebSearchError


def _resp(parts, stop="end_turn", searches=3):
    if isinstance(parts, str):
        parts = [parts]
    content = [SimpleNamespace(type="server_tool_use")] + [SimpleNamespace(type="text", text=t) for t in parts]
    return SimpleNamespace(content=content, stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=8000, output_tokens=500,
                                                 server_tool_use=SimpleNamespace(web_search_requests=searches)))


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self.responses.pop(0)


def ev(**kw):
    base = {"firma": "Forum IT", "tytul": "Chmura w bankowości", "opis": "Webinar o chmurze w bankach.",
            "data_raw": "20 listopada 2026", "godzina_raw": "10:00", "strefa_raw": None, "prowadzacy": ["Anna Nowak"],
            "rola_firmy": "organizator", "tematyka": ["Bankowość", "Cloud"], "format": "webinar",
            "link_zapisy": "https://www.linkedin.com/events/chmura-123/", "link_zrodlo": None}
    base.update(kw)
    return base


BANK = {"nazwa": "Bankowość", "slowa_kluczowe": ["bank", "KNF"], "typ": config.NICHE_INDUSTRY, "aktywna": True}
NICHES = [BANK, {"nazwa": "Cloud", "slowa_kluczowe": ["chmura"], "typ": config.NICHE_TOPIC, "aktywna": True}]


# --- parsowanie ----------------------------------------------------------------------------------


def test_parse_events_valid_and_cleans_fields():
    raw = [ev(), ev(tytul=""), ev(tytul="Bez linku", link_zapisy="nie-url", rola_firmy="sponsor", prowadzacy=None),
           "śmieć"]
    events = parse_events("Wyniki:\n" + json.dumps(raw, ensure_ascii=False))
    assert [e.tytul for e in events] == ["Chmura w bankowości", "Bez linku"]
    assert events[0].link_zapisy.startswith("https://www.linkedin.com/events/")  # LinkedIn jako link — OK
    assert events[1].link_zapisy is None and events[1].rola_firmy is None and events[1].prowadzacy == []


def test_parse_events_split_by_citations():
    text = json.dumps([ev()], ensure_ascii=False)
    cut = text.index("bankowości")
    events = claude_searcher(FakeClient([_resp([text[:cut], text[cut:]])]))(BANK, NICHES, UsageTracker())
    assert events[0].tytul == "Chmura w bankowości"


def test_parse_events_salvages_objects_from_broken_list():
    good = json.dumps(ev(tytul='Webinar "AI" {beta}'), ensure_ascii=False)
    text = f'Znalazłem [{good}, {{"tytul": "ucięte...'
    events = parse_events(text)
    assert [e.tytul for e in events] == ['Webinar "AI" {beta}']
    with pytest.raises(WebSearchError):
        parse_events("Nic nie znalazłem.")


def test_claude_searcher_prompt_and_cost():
    client = FakeClient([_resp(json.dumps([ev()], ensure_ascii=False))])
    tracker = UsageTracker()
    events = claude_searcher(client)(BANK, NICHES, tracker)
    assert len(events) == 1
    call = client.calls[0]
    assert call["tools"][0] == {"type": "web_search_20260209", "name": "web_search",
                                "max_uses": config.WEB_SEARCH_MAX_SEARCHES}
    prompt = call["messages"][0]["content"]
    assert "Nisza: Bankowość" in prompt and "KNF" in prompt and "branża klientów" in prompt and "Cloud" in prompt
    assert "WYŁĄCZNIE WEBINARÓW" in call["system"] and "RRRR-MM-DD" in call["system"]
    assert "allowed_domains" not in call["tools"][0]
    assert tracker.calls == 1 and tracker.searches == 3
    assert tracker.cost == pytest.approx(8000 * 2e-6 + 500 * 1e-5 + 0.03)


def test_linkedin_searcher_limits_to_linkedin():
    client = FakeClient([_resp(json.dumps([ev()], ensure_ascii=False))])
    claude_searcher(client, linkedin=True)(BANK, NICHES, UsageTracker())
    tool = client.calls[0]["tools"][0]
    assert tool["allowed_domains"] == ["linkedin.com"] and tool["max_uses"] == config.LINKEDIN_MAX_SEARCHES
    assert "LinkedIn Events" in client.calls[0]["system"]
    client2 = FakeClient([_resp("[]")])
    claude_searcher(client2, only_webinars=False)(BANK, NICHES, UsageTracker())
    assert "WYŁĄCZNIE WEBINARÓW" not in client2.calls[0]["system"]


# --- discover_events ------------------------------------------------------------------------------


def test_discover_events_collects_and_reports_errors():
    def searcher(niche, all_niches, tracker):
        if niche["nazwa"] == "Zepsuta":
            raise WebSearchError("timeout")
        return [ExtractedEvent.model_validate(ev(tytul=f"{niche['nazwa']} webinar"))]

    res = discover_events([{"nazwa": "AI"}, {"nazwa": "Zepsuta"}, {"nazwa": "Cloud"}], NICHES, UsageTracker(),
                          {"Internet": searcher, "LinkedIn": searcher})
    assert [(l, n, e.tytul) for l, n, e in res.events] == [
        ("Internet", "AI", "AI webinar"), ("LinkedIn", "AI", "AI webinar"),
        ("Internet", "Cloud", "Cloud webinar"), ("LinkedIn", "Cloud", "Cloud webinar")]
    assert res.searched == 4 and res.found_by_source == {"Internet": 2, "LinkedIn": 2}
    assert res.errors == ["Internet (nisza Zepsuta): timeout", "LinkedIn (nisza Zepsuta): timeout"]


def test_discover_events_run_limit_and_budget(monkeypatch):
    monkeypatch.setattr(config, "WEB_SEARCH_MAX_EVENTS_PER_RUN", 3)
    many = [ExtractedEvent.model_validate(ev(tytul=f"W{i}")) for i in range(5)]
    res = discover_events([{"nazwa": "A"}, {"nazwa": "B"}], NICHES, UsageTracker(), {"Internet": lambda n, a, t: many})
    assert len(res.events) == 3
    tracker = UsageTracker(max_calls=1)

    def searcher(niche, all_niches, tr):
        tr.reserve()
        return many[:1]

    res = discover_events([{"nazwa": "a"}, {"nazwa": "b"}], NICHES, tracker, {"Internet": searcher})
    assert len(res.events) == 1 and "limit" in res.errors[0]


# --- zapis wydarzeń z internetu -------------------------------------------------------------------


class NoLLM:
    def extract(self, page, niches):
        raise AssertionError("wydarzenia z internetu nie idą do ekstrakcji")

    def score(self, events):
        return []


def test_add_web_events_relevance_and_past(db_path):
    db = Database(db_path, seed=False)
    proc = Processor(db, NoLLM(), UsageTracker(), run_id=1, now=datetime(2026, 10, 20, 9, tzinfo=WARSAW))
    items = [
        ("Internet", "Bankowość", ExtractedEvent.model_validate(ev())),  # branża + Cloud → trafne
        ("Internet", "Bankowość", ExtractedEvent.model_validate(ev(tytul="Kredyty hipoteczne 2027", opis="Dla klientów.",
                                                                   tematyka=["Bankowość"], link_zapisy="https://b.pl/k"))),
        ("Internet", "HR", ExtractedEvent.model_validate(ev(tytul="Social media dla e-commerce", opis="Marketing.",
                                                             tematyka=[], link_zapisy="https://www.facebook.com/events/1/"))),
        ("LinkedIn", "Cloud", ExtractedEvent.model_validate(ev(tytul="Stare", data_raw="1 października 2026",
                                                               link_zapisy="https://c.pl/old"))),
        ("LinkedIn", "Cloud", ExtractedEvent.model_validate(ev(tytul="Bez roku", data_raw="20 listopada",
                                                               link_zapisy="https://c.pl/norok"))),
        ("Internet", "Cloud", ExtractedEvent.model_validate(ev(tytul="Konferencja Cloud", format="konferencja",
                                                               link_zapisy="https://c.pl/konf"))),
    ]
    assert proc.add_web_events(items) == 3 and proc.stats.nowe == 3
    assert proc.stats.skipped_past == 1 and proc.stats.skipped_undated == 1 and proc.stats.skipped_format == 1
    by_title = {e["tytul"]: e for e in db.list_events()}
    assert set(by_title) == {"Chmura w bankowości", "Kredyty hipoteczne 2027", "Social media dla e-commerce"}
    assert by_title["Chmura w bankowości"]["trafne"] == 1
    assert by_title["Kredyty hipoteczne 2027"]["trafne"] == 0  # branża bez technologii
    assert by_title["Social media dla e-commerce"]["trafne"] == 0  # nisza szukania nie jest doklejana
    assert by_title["Chmura w bankowości"]["data_start"].startswith("2026-11-20T10:00")
    db.close()
