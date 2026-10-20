import json
from types import SimpleNamespace

import pytest

import config
from company_finder import FinderError, demo_company_pages, find_company_pages
from database import Database


def _resp(text=None, stop="end_turn", searches=1):
    content = [SimpleNamespace(type="server_tool_use", name="web_search")]
    if text is not None:
        content.append(SimpleNamespace(type="text", text=text))
    usage = SimpleNamespace(input_tokens=5000, output_tokens=300,
                            server_tool_use=SimpleNamespace(web_search_requests=searches))
    return SimpleNamespace(content=content, stop_reason=stop, usage=usage)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


GOOD = json.dumps({"strona_wydarzen": "https://acme.pl/wydarzenia/", "strona_glowna": "https://acme.pl/",
                   "linkedin": "https://www.linkedin.com/company/acme/", "uwagi": "Znaleziono podstronę wydarzeń."})


@pytest.fixture
def db(db_path):
    d = Database(db_path)
    yield d
    d.close()


def test_finds_pages_and_records_cost(db):
    client = FakeClient([_resp("Oto wynik:\n" + GOOD)])
    pages = find_company_pages("ACME", "IT", db=db, client=client)
    assert pages.strona_wydarzen == "https://acme.pl/wydarzenia/" and "linkedin.com" in pages.linkedin
    call = client.calls[0]
    assert call["model"] == config.MODEL_FINDER and call["tools"][0]["type"] == "web_search_20260209"
    assert "ACME" in call["messages"][0]["content"] and "IT" in call["messages"][0]["content"]
    usage = db.list_api_usage()[0]
    assert usage["cel"] == "strona firmy: ACME" and usage["koszt_usd"] == pytest.approx(5000 * 2e-6 + 300 * 1e-5 + 0.01)


def test_pause_turn_is_resumed(db):
    client = FakeClient([_resp(None, stop="pause_turn"), _resp(GOOD)])
    pages = find_company_pages("ACME", db=db, client=client)
    assert pages.strona_glowna == "https://acme.pl/" and len(client.calls) == 2
    second = client.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant"]  # bez dodatkowego „kontynuuj”


def test_invalid_json_raises_and_still_records_cost(db):
    client = FakeClient([_resp("Nie wiem, sprawdź sam.")])
    with pytest.raises(FinderError):
        find_company_pages("ACME", db=db, client=client)
    assert len(db.list_api_usage()) == 1


def test_bad_urls_are_dropped_and_linkedin_moved():
    raw = json.dumps({"strona_wydarzen": "https://www.linkedin.com/company/acme/events/", "strona_glowna": "acme",
                      "linkedin": None, "uwagi": "x"})
    pages = find_company_pages("ACME", client=FakeClient([_resp(raw)]))
    assert pages.strona_wydarzen is None and pages.strona_glowna is None
    assert pages.linkedin == "https://www.linkedin.com/company/acme/events/"


def test_api_error_and_missing_key(monkeypatch):
    class AuthenticationError(Exception):
        pass

    with pytest.raises(FinderError, match="klucz"):
        find_company_pages("ACME", client=FakeClient([AuthenticationError("401")]))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(FinderError, match="ANTHROPIC_API_KEY"):
        find_company_pages("ACME")


def test_demo_pages():
    p = demo_company_pages("Bank Nowy S.A.")
    assert p.strona_wydarzen == "https://www.bank-nowy-s-a.pl/wydarzenia/" and "[demo]" in p.uwagi
