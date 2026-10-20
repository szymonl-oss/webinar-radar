from datetime import datetime
from types import SimpleNamespace

import pytest

import config
from costs import UsageTracker
from database import Database
from dates import WARSAW
from processor import (
    ClaudeLLM,
    ExtractedEvent,
    ExtractionResult,
    InvalidModelResponse,
    NBScore,
    NBScoreBatch,
    Processor,
    assess_relevance,
    canonical_url,
    chunk_text,
    find_clients,
    make_dedup_key,
    niche_hints,
    niches_from_text,
)
from scraper import PageResult, Source

NOW = datetime(2026, 10, 20, 9, 30, tzinfo=WARSAW)
CLIENT_SRC = Source(key="klient:ACME:https://acme.pl/w", nazwa="ACME", url="https://acme.pl/w", kind="klient", firma="ACME")
AGG_SRC = Source(key="agregator:Crossweb", nazwa="Crossweb", url="https://crossweb.pl/w", kind="agregator")


def ev(**kw):
    base = dict(firma="ACME", tytul="Webinar: AI w bankowości", opis="Opis", data_raw="12 listopada 2026",
                godzina_raw="10:00", strefa_raw=None, prowadzacy=["Jan Kowalski"], rola_firmy="organizator",
                tematyka=["AI"], link_zapisy="https://acme.pl/zapisy/ai?utm_source=x", link_zrodlo=None,
                format="webinar")
    base.update(kw)
    return ExtractedEvent(**base)


def page(src=CLIENT_SRC, text="tekst", changed=True, jsonld=None, h="h1"):
    return PageResult(src, src.url, True, 200, text=text, jsonld_events=jsonld or [], content_hash=h,
                      changed=changed, hash_key=src.key)


class StubLLM:
    def __init__(self, events=None, tracker=None):
        self.events = events or []
        self.extract_calls = 0
        self.score_calls = 0
        self.tracker = tracker

    def extract(self, page, topics):
        if self.tracker:
            self.tracker.reserve()
        self.extract_calls += 1
        return list(self.events)

    def score(self, events):
        self.score_calls += 1
        return [NBScore(id=e["id"], ocena_nb=9, uzasadnienie_nb="u", haczyk_rozmowy="h") for e in events]


@pytest.fixture
def db(db_path):
    d = Database(db_path, seed=False)
    d.add_client("ACME S.A.", "IT", ["https://acme.pl/w"])
    d.add_client("Bank Pekao", "Finanse", [])
    yield d
    d.close()


def make_proc(db, llm, run_id=None, tracker=None):
    return Processor(db, llm, tracker or UsageTracker(), run_id, now=NOW)


# --- normalizacja ----------------------------------------------------------------------------


def test_canonical_url_and_dedup_key():
    a = canonical_url("http://www.ACME.pl/zapisy/ai/?utm_source=nl&b=2&a=1#form")
    assert a == "https://acme.pl/zapisy/ai?a=1&b=2"
    assert canonical_url("javascript:void(0)") is None
    k1 = make_dedup_key("https://acme.pl/zapisy/ai?utm_campaign=x", "ACME", "T", None)
    k2 = make_dedup_key("https://www.acme.pl/zapisy/ai/", "Inna", "Inny", None)
    assert k1 == k2
    d = datetime(2026, 11, 12, 10, tzinfo=WARSAW)
    assert make_dedup_key(None, "ACME S.A.", "Webinar: AI!", d) == make_dedup_key(None, "acme", "webinar ai", d)


def test_find_clients_word_boundaries():
    clients = [{"nazwa": "ACME S.A."}, {"nazwa": "Bank Pekao"}, {"nazwa": "PZU"}]
    assert find_clients("Prelegent: Anna (Acme)", clients) == ["ACME S.A."]
    assert find_clients("ACMEX Sp. z o.o.", clients) == []
    assert find_clients("eksperci banku Pekao i Bank Pekao SA", clients) == ["Bank Pekao"]


def test_relevance_rules():
    clients = [{"nazwa": "ACME S.A.", "aktywny": True}, {"nazwa": "Nieaktywny", "aktywny": False}]
    topic = assess_relevance({"firma": "X", "tematyka": ["AI"]}, ["AI"], clients)
    assert topic.trafne and not topic.klient_prelegentem
    off = assess_relevance({"firma": "X", "tematyka": ["HR"]}, ["AI"], clients)
    assert not off.trafne
    organizer = assess_relevance({"firma": "ACME", "tematyka": []}, ["AI"], clients)
    assert organizer.trafne and not organizer.klient_prelegentem and organizer.klient_nazwa == "ACME S.A."
    speaker = assess_relevance({"firma": "Konferencja X", "prowadzacy": ["Jan (ACME)"], "tematyka": []}, ["AI"], clients)
    assert speaker.trafne and speaker.klient_prelegentem
    inactive = assess_relevance({"firma": "Nieaktywny", "tematyka": []}, ["AI"], clients)
    assert not inactive.trafne


NICHES = [{"nazwa": k, "slowa_kluczowe": v} for k, v in config.DEFAULT_NICHE_KEYWORDS.items()] + [
    {"nazwa": "Fintech", "slowa_kluczowe": ["fintech", "płatności", "BLIK"]},
    {"nazwa": "Insurtech", "slowa_kluczowe": []},
]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Migracja do chmury i bezpieczeństwa danych", ["Cloud", "Cybersecurity", "Data"]),
        ("Sztuczną inteligencją w HR", ["AI", "HR"]),
        ("Płatnościach mobilnych BLIK", ["Fintech"]),
        ("Insurtech Summit 2026", ["Insurtech"]),  # brak słów kluczowych → nazwa niszy
        ("Data wydarzenia: 12.11, w danym dniu", []),  # „data” = termin, nie nisza Data
        ("Is it worth it?", []),
        ("Kurs gotowania", []),
    ],
)
def test_niches_from_text_polish_inflection(text, expected):
    assert niches_from_text(text, NICHES) == expected


def test_niche_hints_for_prompt():
    hints = niche_hints([{"nazwa": "Fintech", "slowa_kluczowe": ["fintech", "płatności"]}, {"nazwa": "Insurtech"},
                         {"nazwa": "Bankowość", "slowa_kluczowe": ["bank"], "typ": config.NICHE_INDUSTRY}])
    assert hints == ("  Tematy (technologie):\n    - Fintech (płatności)\n    - Insurtech\n"
                     "  Branże klientów (dopisz, jeśli wydarzenie dotyczy tej branży):\n    - Bankowość (bank)")


INDUSTRIES = [{"nazwa": k, "slowa_kluczowe": v, "typ": config.NICHE_INDUSTRY}
              for k, v in config.DEFAULT_INDUSTRY_NICHES.items()]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Cyfryzacja procesów w towarzystwach ubezpieczeniowych", ["Ubezpieczenia"]),
        ("AI w likwidacji szkód komunikacyjnych", ["Ubezpieczenia"]),
        ("Nowoczesna bankowość mobilna", ["Bankowość"]),
        ("Ryzyko kredytowe w bankach spółdzielczych", ["Bankowość"]),
        ("Open Banking i PSD2 w praktyce", ["Bankowość"]),
        ("Digital Banking Summit", ["Bankowość"]),
        ("Cyfryzacja sieci w energetyce i magazynach energii", ["Energetyka"]),
        ("OZE i smart grid w praktyce", ["Energetyka"]),
        ("Polish market entry", []),
        ("Bankiet firmowy", []),
    ],
)
def test_default_industry_keywords(text, expected):
    assert niches_from_text(text, INDUSTRIES) == expected


def test_industry_niche_needs_technology_topic(db):
    llm = StubLLM([
        ev(firma="Izba Ubezpieczeń", tytul="AI w likwidacji szkód", tematyka=["Ubezpieczenia", "AI"], prowadzacy=[],
           link_zapisy="https://x.pl/ai-szkody"),
        ev(firma="Bank Hipoteczny", tytul="Kredyty hipoteczne 2027", tematyka=["Bankowość"], prowadzacy=[],
           link_zapisy="https://x.pl/kredyty"),
    ])
    make_proc(db, llm).process_pages([page(src=AGG_SRC)])
    by_title = {e["tytul"]: e for e in db.list_events()}
    assert by_title["AI w likwidacji szkód"]["trafne"] == 1
    assert by_title["Kredyty hipoteczne 2027"]["trafne"] == 0
    assert by_title["Kredyty hipoteczne 2027"]["tematyka"] == ["Bankowość"]  # tag zostaje (filtr w dashboardzie)


def test_custom_niche_drives_relevance(db):
    db.add_niche("Fintech", "płatności, BLIK")
    llm = StubLLM([ev(firma="Fintech Hub", tytul="Płatności BLIK 2027", tematyka=["Fintech"], link_zapisy="https://x.pl/1")])
    p = make_proc(db, llm)
    p.process_pages([page(src=AGG_SRC)])
    e = db.list_events()[0]
    assert e["tematyka"] == ["Fintech"] and e["trafne"] == 1


def test_inactive_niche_is_tagged_but_not_relevant(db):
    hr = next(n for n in db.list_niches() if n["nazwa"] == "HR")
    db.update_niche(hr["id"], aktywna=False)
    llm = StubLLM([ev(firma="Agencja", tytul="Employer branding", tematyka=["HR"], prowadzacy=[], link_zapisy="https://x.pl/2")])
    make_proc(db, llm).process_pages([page(src=AGG_SRC)])
    e = db.list_events()[0]
    assert e["tematyka"] == ["HR"] and e["trafne"] == 0


# --- tylko nadchodzące webinary ------------------------------------------------------------------


def test_only_webinars_filter(db):
    llm = StubLLM([ev(tytul="Konferencja AI 2026", format="konferencja", link_zapisy="https://x.pl/k"),
                   ev(tytul="Warsztaty chmurowe", format="warsztat", link_zapisy="https://x.pl/w"),
                   ev(tytul="AI webinar", format=None, link_zapisy="https://x.pl/a"),
                   ev(tytul="Spotkanie AI", format="inne", opis="Na miejscu.", link_zapisy="https://x.pl/s")])
    p = make_proc(db, llm)
    p.process_pages([page(src=AGG_SRC)])
    assert [e["tytul"] for e in db.list_events()] == ["AI webinar"] and p.stats.skipped_format == 3
    db.set_setting(config.SETTING_ONLY_WEBINARS, False)
    make_proc(db, llm).process_pages([page(src=AGG_SRC, h="h2")])
    assert len(db.list_events()) == 4


def test_past_and_yearless_new_events_skipped(db):
    llm = StubLLM([ev(tytul="Stary webinar", data_raw="12 maja 2016", link_zapisy="https://x.pl/1"),
                   ev(tytul="Bez roku", data_raw="12 listopada", link_zapisy="https://x.pl/2"),
                   ev(tytul="Wczoraj", data_raw="19.10.2026", link_zapisy="https://x.pl/3"),
                   ev(tytul="Jutro", data_raw="21.10.2026", link_zapisy="https://x.pl/4")])
    p = make_proc(db, llm)
    p.process_pages([page(src=AGG_SRC)])
    assert [e["tytul"] for e in db.list_events()] == ["Jutro"]
    assert p.stats.skipped_past == 2 and p.stats.skipped_undated == 1


def test_yearless_date_allowed_on_client_pages_and_existing_past_kept(db):
    make_proc(db, StubLLM([ev(data_raw="12 listopada")])).process_pages([page()])
    e = db.list_events()[0]
    assert e["data_start"].startswith("2026-11-12")  # strona firmy: rok dopowiedziany
    later = Processor(db, StubLLM([ev(data_raw="12 listopada")]), UsageTracker(), None,
                      now=datetime(2026, 12, 1, 9, tzinfo=WARSAW))
    later.process_pages([page(h="h2")])
    assert len(db.list_events()) == 1  # istniejące, już minione — zostaje w bazie


def test_clear_events(db):
    make_proc(db, StubLLM([ev()])).process_pages([page()])
    assert db.clear_events() == 1 and db.list_events() == [] and db.get_page_hash(CLIENT_SRC.key) is None
    assert db.list_clients() and db.list_niches()


def test_chunk_text_limits():
    text = "\n".join("x" * 100 for _ in range(50))
    chunks = chunk_text(text, max_chars=1000, max_chunks=3)
    assert len(chunks) == 3 and all(len(c) <= 1000 for c in chunks)


# --- przetwarzanie ---------------------------------------------------------------------------


def test_new_event_dates_in_code(db):
    p = make_proc(db, StubLLM([ev(strefa_raw="UTC")]))
    p.process_pages([page()])
    e = db.list_events()[0]
    assert e["data_start"] == "2026-11-12T11:00:00+01:00" and e["godzina_znana"] == 1 and e["strefa_zalozona"] == 0
    assert e["trafne"] == 1 and e["needs_scoring"] == 1 and p.stats.nowe == 1 and p.stats.nowe_trafne == 1
    assert db.get_page_hash(CLIENT_SRC.key) == "h1"


def test_missing_zone_and_missing_date(db):
    make_proc(db, StubLLM([ev(), ev(tytul="Zapowiedź", data_raw="wkrótce", godzina_raw=None, link_zapisy=None)])).process_pages([page()])
    by_title = {e["tytul"]: e for e in db.list_events()}
    assert by_title["Webinar: AI w bankowości"]["strefa_zalozona"] == 1
    assert by_title["Zapowiedź"]["data_start"] is None


def test_unchanged_page_skips_model(db):
    llm = StubLLM([ev()])
    p = make_proc(db, llm)
    p.process_pages([page(changed=False)])
    assert llm.extract_calls == 0 and p.stats.pages_skipped_hash == 1


def test_jsonld_page_skips_model(db):
    llm = StubLLM([ev()])
    raw = {"tytul": "Cloud FinOps", "opis": "chmura", "data_raw": "2026-11-12T10:00:00+01:00", "prowadzacy": [],
           "organizator": None, "link_zapisy": "https://acme.pl/e/1", "link_zrodlo": "https://acme.pl/e/1",
           "online": True}
    make_proc(db, llm).process_pages([page(jsonld=[raw])])
    e = db.list_events()[0]
    assert llm.extract_calls == 0 and e["firma"] == "ACME" and e["tematyka"] == ["Cloud"]


def test_dedup_merges_sources_and_detects_changes(db):
    make_proc(db, StubLLM([ev()]), run_id=1).process_pages([page()])
    # to samo wydarzenie z agregatora, ten sam link (z innym utm) — scalenie, bez zmian
    p2 = make_proc(db, StubLLM([ev(link_zapisy="https://www.acme.pl/zapisy/ai/?utm_medium=y", link_zrodlo="https://crossweb.pl/e/9")]), run_id=2)
    p2.process_pages([page(src=AGG_SRC, h="h2")])
    events = db.list_events()
    assert len(events) == 1 and "https://crossweb.pl/e/9" in events[0]["zrodla"] and p2.stats.zmienione == 0
    # zmiana godziny i prelegentów
    p3 = make_proc(db, StubLLM([ev(godzina_raw="12:00", prowadzacy=["Anna Nowak"])]), run_id=3)
    p3.process_pages([page(h="h3")])
    fields = {c["pole"] for c in db.list_changes(now=NOW)}
    assert fields == {"godzina", "prowadzacy"} and p3.stats.zmienione == 1
    e = db.list_events()[0]
    assert e["data_start"].startswith("2026-11-12T12:00") and e["needs_scoring"] == 1 and e["first_seen_run_id"] == 1


def test_date_appears_for_announcement(db):
    make_proc(db, StubLLM([ev(data_raw=None, godzina_raw=None)])).process_pages([page()])
    make_proc(db, StubLLM([ev()])).process_pages([page(h="h2")])
    ch = db.list_changes(now=NOW)
    assert [c["pole"] for c in ch] == ["data"] and ch[0]["stara_wartosc"] is None


def test_missing_values_do_not_create_changes(db):
    make_proc(db, StubLLM([ev()])).process_pages([page()])
    make_proc(db, StubLLM([ev(prowadzacy=[], godzina_raw=None)])).process_pages([page(h="h2")])
    assert db.list_changes(now=NOW) == []


def test_title_key_merges_other_source_without_change(db):
    make_proc(db, StubLLM([ev()])).process_pages([page()])
    make_proc(db, StubLLM([ev(link_zapisy="https://crossweb.pl/e/ai")])).process_pages([page(src=AGG_SRC, h="h2")])
    events = db.list_events()
    assert len(events) == 1 and db.list_changes(now=NOW) == []
    assert "https://crossweb.pl/e/ai" in events[0]["zrodla"]


def test_irrelevant_not_scored(db):
    llm = StubLLM([ev(firma="Szkoła Gotowania", tytul="Kurs pierogów", tematyka=[], prowadzacy=[], link_zapisy=None)])
    p = make_proc(db, llm)
    p.process_pages([page(src=AGG_SRC)])
    p.score_pending()
    e = db.list_events()[0]
    assert e["trafne"] == 0 and llm.score_calls == 0 and e["ocena_nb"] is None


def test_scoring_in_batches_and_clamped(db):
    events = [ev(tytul=f"AI {i}", link_zapisy=f"https://acme.pl/{i}") for i in range(config.SCORE_BATCH_SIZE + 2)]
    llm = StubLLM(events)
    p = make_proc(db, llm)
    p.process_pages([page()])
    assert p.score_pending() == len(events) and llm.score_calls == 2
    assert {e["ocena_nb"] for e in db.list_events()} == {5}


def test_budget_exceeded_stops_extraction_and_keeps_hash(db):
    tracker = UsageTracker(max_calls=1)
    llm = StubLLM([ev()], tracker=tracker)
    p = make_proc(db, llm, tracker=tracker)
    second = Source(key="klient:ACME:https://acme.pl/2", nazwa="ACME", url="https://acme.pl/2", kind="klient", firma="ACME")
    p.process_pages([page(), page(src=second, h="x")])
    assert p.stats.budget_exceeded and db.get_page_hash(second.key) is None


def test_failed_page_keeps_old_hash(db):
    class Broken(StubLLM):
        def extract(self, page, topics):
            raise InvalidModelResponse("zły JSON")

    p = make_proc(db, Broken())
    p.process_pages([page()])
    assert p.stats.pages_failed == 1 and db.get_page_hash(CLIENT_SRC.key) is None


# --- ClaudeLLM: parsowanie odpowiedzi modelu -------------------------------------------------


def _resp(parsed=None, stop="end_turn", text=None):
    content = [SimpleNamespace(type="text", text=text)] if text is not None else []
    return SimpleNamespace(parsed_output=parsed, stop_reason=stop, content=content,
                           usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        if callable(r):
            return r()
        return r


def fake_client(responses):
    msgs = FakeMessages(responses)
    return SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs)), msgs


def _bad_json():
    ExtractionResult.model_validate_json('{"wydarzenia": [{"tytul": 5')


def test_claude_extract_valid_json():
    client, msgs = fake_client([_resp(ExtractionResult(wydarzenia=[ev()]))])
    tracker = UsageTracker()
    out = ClaudeLLM(tracker, client).extract(page(), NICHES)
    assert out[0].tytul == "Webinar: AI w bankowości"
    call = msgs.calls[0]
    assert call["model"] == config.MODEL_EXTRACT and call["output_format"] is ExtractionResult
    assert call["output_config"] == {"effort": "low"} and "<strona>" in call["messages"][0]["content"]
    assert tracker.calls == 1 and tracker.cost > 0


def test_claude_extract_invalid_json_retried_once():
    good = _resp(ExtractionResult(wydarzenia=[ev()]))
    client, msgs = fake_client([_bad_json, good])
    tracker = UsageTracker()
    out = ClaudeLLM(tracker, client).extract(page(), NICHES)
    assert len(out) == 1 and len(msgs.calls) == 2 and tracker.calls == 2


def test_claude_extract_invalid_twice_raises():
    client, msgs = fake_client([_bad_json, _resp(None, text="to nie jest JSON")])
    with pytest.raises(InvalidModelResponse):
        ClaudeLLM(UsageTracker(), client).extract(page(), NICHES)
    assert len(msgs.calls) == 2


def test_claude_text_block_fallback_and_refusal():
    text = ExtractionResult(wydarzenia=[ev()]).model_dump_json()
    client, _ = fake_client([_resp(None, stop="refusal"), _resp(None, text=text)])
    assert len(ClaudeLLM(UsageTracker(), client).extract(page(), NICHES)) == 1


def test_claude_score_uses_sonnet_with_fallback():
    batch = NBScoreBatch(oceny=[NBScore(id=1, ocena_nb=4, uzasadnienie_nb="u", haczyk_rozmowy="h")])
    client, msgs = fake_client([_resp(batch)])
    out = ClaudeLLM(UsageTracker(), client).score([{"id": 1, "tytul": "T", "prowadzacy": [], "tematyka": ["AI"]}])
    assert out[0].ocena_nb == 4
    call = msgs.calls[0]
    assert call["model"] == config.MODEL_SCORE and call["fallbacks"] == "default"
    assert config.NB_PROFILE.strip()[:30] in call["system"]
