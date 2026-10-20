"""Daty, strefy czasowe i statusy czasowe — liczone w kodzie, nigdy przez model.

Wszystkie daty w bazie są w strefie Europe/Warsaw (ISO 8601 z offsetem).
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil import parser as dtparser

import config

WARSAW = ZoneInfo(config.TIMEZONE)


def now_warsaw() -> datetime:
    """Bieżący czas w Europe/Warsaw."""
    return datetime.now(WARSAW)


def now_iso() -> str:
    """Bieżący czas w Europe/Warsaw jako ISO (sekundy)."""
    return now_warsaw().isoformat(timespec="seconds")


def to_warsaw(dt: datetime) -> datetime:
    """Konwertuje datę ze strefą do Europe/Warsaw (naiwna = już Warsaw)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=WARSAW)
    return dt.astimezone(WARSAW)


def parse_iso(value: str | None) -> datetime | None:
    """Parsuje ISO z bazy do datetime w Warsaw; None/puste → None."""
    if not value:
        return None
    try:
        return to_warsaw(datetime.fromisoformat(value))
    except ValueError:
        return None


# --- Strefy -----------------------------------------------------------------------------------

_TZ_ALIASES: dict[str, str] = {
    "cet": "Europe/Warsaw",
    "cest": "Europe/Warsaw",
    "czasu polskiego": "Europe/Warsaw",
    "czas polski": "Europe/Warsaw",
    "pl": "Europe/Warsaw",
    "warsaw": "Europe/Warsaw",
    "warszawa": "Europe/Warsaw",
    "utc": "UTC",
    "gmt": "UTC",
    "z": "UTC",
    "bst": "Europe/London",
    "uk": "Europe/London",
    "london": "Europe/London",
    "wet": "Europe/Lisbon",
    "eet": "Europe/Helsinki",
    "eest": "Europe/Helsinki",
    "et": "America/New_York",
    "est": "America/New_York",
    "edt": "America/New_York",
    "ct": "America/Chicago",
    "cst": "America/Chicago",
    "cdt": "America/Chicago",
    "mt": "America/Denver",
    "mst": "America/Denver",
    "mdt": "America/Denver",
    "pt": "America/Los_Angeles",
    "pst": "America/Los_Angeles",
    "pdt": "America/Los_Angeles",
}

_OFFSET_RE = re.compile(r"^(?:utc|gmt)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$")


def resolve_timezone(strefa_raw: str | None) -> tuple[tzinfo, bool]:
    """Zamienia opis strefy z eventu na tzinfo.

    Zwraca (strefa, zalozona). `zalozona=True`, gdy strefy brak lub jej nie rozpoznano
    (wtedy przyjmujemy Europe/Warsaw).
    """
    if not strefa_raw or not strefa_raw.strip():
        return WARSAW, True
    raw = strefa_raw.strip()
    key = raw.lower().strip(" ()")
    if key in _TZ_ALIASES:
        return ZoneInfo(_TZ_ALIASES[key]), False
    m = _OFFSET_RE.match(key.replace(" ", ""))
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours, minutes = int(m.group(2)), int(m.group(3) or 0)
        if hours <= 14 and minutes < 60:
            return timezone(sign * timedelta(hours=hours, minutes=minutes)), False
    try:
        return ZoneInfo(raw), False
    except (ZoneInfoNotFoundError, ValueError):
        pass
    # „10:00 CET” itp. — szukamy znanego skrótu jako osobnego słowa
    for word in re.findall(r"[a-ząćęłńóśźż]+", key):
        if word in _TZ_ALIASES and len(word) > 1:
            return ZoneInfo(_TZ_ALIASES[word]), False
    return WARSAW, True


# --- Daty po polsku ---------------------------------------------------------------------------

_PL_MONTHS: dict[str, str] = {}
for _num, _forms in enumerate(
    [
        ("stycznia", "styczeń", "styczen", "styczna", "sty"),
        ("lutego", "luty", "lut"),
        ("marca", "marzec", "mar"),
        ("kwietnia", "kwiecień", "kwiecien", "kwi"),
        ("maja", "maj"),
        ("czerwca", "czerwiec", "cze"),
        ("lipca", "lipiec", "lip"),
        ("sierpnia", "sierpień", "sierpien", "sie"),
        ("września", "wrzesnia", "wrzesień", "wrzesien", "wrz"),
        ("października", "pazdziernika", "październik", "pazdziernik", "paź", "paz"),
        ("listopada", "listopad", "lis"),
        ("grudnia", "grudzień", "grudzien", "gru"),
    ],
    start=1,
):
    for _f in _forms:
        _PL_MONTHS[_f] = datetime(2000, _num, 1).strftime("%B")

_PL_NOISE = re.compile(
    r"\b(poniedziałek|poniedzialek|wtorek|środa|sroda|czwartek|piątek|piatek|sobota|niedziela|"
    r"pon|wt|śr|sr|czw|pt|sob|ndz|nd|roku|r|godz|godzina|dnia|w dniu|start|od|o)\b\.?",
    re.IGNORECASE,
)
_MONTH_WORD = re.compile(r"[a-ząćęłńóśźż]+\.?", re.IGNORECASE)
_TIME_RE = re.compile(r"(?<![\d.])(\d{1,2})[:.](\d{2})(?!\d|\.\d)\s*(am|pm)?|(?<!\d)(\d{1,2})\s*(am|pm)\b", re.IGNORECASE)


def _normalize_pl(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        word = m.group(0).lower().rstrip(".")
        if word not in _PL_MONTHS:
            return m.group(0)
        if len(word) <= 3 and word != "maj":
            # skróty („sie”, „lis”) tylko obok liczby — „odbędzie sie” to nie sierpień
            before = text[max(0, m.start() - 3) : m.start()]
            after = text[m.end() : m.end() + 3]
            if not (re.search(r"\d\s*$", before) or re.match(r"^\s*\d", after)):
                return m.group(0)
        return _PL_MONTHS[word]

    text = _MONTH_WORD.sub(repl, text)
    text = _PL_NOISE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" ,-–")


def parse_time(text: str | None) -> time | None:
    """Wyciąga pierwszą godzinę z tekstu: '10:00', '10.30', '9 AM', '10:00-11:30 CET'."""
    if not text:
        return None
    m = _TIME_RE.search(text)
    if not m:
        return None
    if m.group(1) is not None:
        hour, minute, ampm = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        hour, minute, ampm = int(m.group(4)), 0, m.group(5)
    if ampm:
        ampm = ampm.lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


_YEAR_RE = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)")


def has_explicit_year(text: str | None) -> bool:
    """Czy tekst daty zawiera rok (np. „12.11.2026”, „2026-11-12”, „12 listopada 2026”)."""
    return bool(text and _YEAR_RE.search(text))


def parse_date(text: str | None, reference: date) -> date | None:
    """Parsuje datę (PL/EN, różne formaty). Bez roku → rok najbliższy dacie referencyjnej.

    Zwraca None, gdy brak dnia (np. „listopad 2026”, „wkrótce”).
    """
    if not text or not text.strip():
        return None
    raw = text.strip()
    iso = re.match(r"^\d{4}-\d{2}-\d{2}", raw)
    if iso:
        try:
            return date.fromisoformat(iso.group(0))
        except ValueError:
            return None
    cleaned = _TIME_RE.sub(" ", _normalize_pl(raw))
    if not re.search(r"\d", cleaned):
        return None
    try:
        a = dtparser.parse(cleaned, dayfirst=True, fuzzy=True, default=datetime(2000, 1, 1))
        b = dtparser.parse(cleaned, dayfirst=True, fuzzy=True, default=datetime(2004, 2, 2))
    except (ValueError, OverflowError):
        return None
    if a.day != b.day:  # brak dnia w tekście
        return None
    if a.month != b.month:  # brak miesiąca (np. samo „15”)
        return None
    if a.year != b.year:  # brak roku → wybierz najbliższy dacie referencyjnej
        candidates = []
        for y in (reference.year - 1, reference.year, reference.year + 1):
            try:
                candidates.append(date(y, a.month, a.day))
            except ValueError:  # 29 lutego
                continue
        if not candidates:
            return None
        return min(candidates, key=lambda d: abs((d - reference).days))
    return a.date()


def parse_event_datetime(
    data_raw: str | None,
    godzina_raw: str | None,
    strefa_raw: str | None,
    reference: datetime | None = None,
) -> tuple[datetime | None, bool, bool]:
    """Składa datę wydarzenia w Europe/Warsaw.

    Zwraca (data_start, godzina_znana, strefa_zalozona). Brak daty → (None, False, zalozona).
    Pełny ISO z offsetem (np. z JSON-LD) jest konwertowany bezpośrednio.
    """
    reference = to_warsaw(reference) if reference else now_warsaw()
    tz, assumed = resolve_timezone(strefa_raw)

    if data_raw and re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", data_raw.strip()):
        try:
            dt = datetime.fromisoformat(data_raw.strip().replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                return dt.astimezone(WARSAW), True, False
            return dt.replace(tzinfo=tz).astimezone(WARSAW), True, assumed
        except ValueError:
            pass

    # strefa podana razem z godziną („10:00 CET”)
    if (not strefa_raw) and godzina_raw:
        tz2, assumed2 = resolve_timezone(_TIME_RE.sub(" ", godzina_raw))
        if not assumed2:
            tz, assumed = tz2, False

    day = parse_date(data_raw, reference.date())
    if day is None:
        return None, False, assumed
    t = parse_time(godzina_raw) or parse_time(data_raw)
    if t is None:
        # bez godziny nie przesuwamy dnia między strefami
        return datetime.combine(day, time(0, 0), tzinfo=WARSAW), False, assumed
    local = datetime.combine(day, t, tzinfo=tz)
    return local.astimezone(WARSAW), True, assumed


# --- Statusy czasowe --------------------------------------------------------------------------


def time_status(data_start: datetime | str | None, now: datetime | None = None) -> str:
    """Status czasowy według tabeli w specyfikacji (porównanie dat kalendarzowych w Warsaw)."""
    if isinstance(data_start, str):
        data_start = parse_iso(data_start)
    if data_start is None:
        return config.STATUS_BRAK_DATY
    today = to_warsaw(now or now_warsaw()).date()
    d = to_warsaw(data_start).date()
    if d < today:
        return config.STATUS_MINIONE
    if d == today:
        return config.STATUS_DZISIAJ
    if d <= today + timedelta(days=config.UPCOMING_DAYS):
        return config.STATUS_NAJBLIZSZE
    return config.STATUS_POZNIEJ


def month_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Początek bieżącego i następnego miesiąca (Warsaw)."""
    now = to_warsaw(now or now_warsaw())
    start = datetime(now.year, now.month, 1, tzinfo=WARSAW)
    nxt = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=WARSAW)
    return start, nxt


def last_due_time(now: datetime | None = None, frequency: str = config.FREQ_WEEKLY,
                  weekday: int = config.RUN_WEEKDAY) -> datetime:
    """Ostatni termin cyklicznego przebiegu (≤ now), np. ostatni poniedziałek 9:00 (Warsaw)."""
    now = to_warsaw(now or now_warsaw())
    if frequency == config.FREQ_DAILY:
        day = now.date() if now.hour >= config.RUN_HOUR else now.date() - timedelta(days=1)
    else:
        day = now.date() - timedelta(days=(now.weekday() - int(weekday)) % 7)
        if day == now.date() and now.hour < config.RUN_HOUR:
            day -= timedelta(days=7)
    return datetime.combine(day, time(config.RUN_HOUR), tzinfo=WARSAW)


def next_run_time(now: datetime | None = None, frequency: str = config.FREQ_WEEKLY,
                  weekday: int = config.RUN_WEEKDAY) -> datetime:
    """Najbliższy przyszły termin cyklicznego przebiegu (Warsaw)."""
    last = last_due_time(now, frequency, weekday)
    step = 1 if frequency == config.FREQ_DAILY else 7
    return datetime.combine(last.date() + timedelta(days=step), time(config.RUN_HOUR), tzinfo=WARSAW)
