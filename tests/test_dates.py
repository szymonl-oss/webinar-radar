from datetime import date, datetime, time, timedelta, timezone

import pytest

import config
from dates import (
    WARSAW,
    last_due_time,
    month_bounds,
    next_run_time,
    parse_date,
    parse_event_datetime,
    parse_time,
    resolve_timezone,
    time_status,
)

REF = datetime(2026, 10, 20, 12, 0, tzinfo=WARSAW)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("12 listopada 2026", date(2026, 11, 12)),
        ("czwartek, 12 listopada 2026 r.", date(2026, 11, 12)),
        ("12.11.2026", date(2026, 11, 12)),
        ("2026-11-12", date(2026, 11, 12)),
        ("12 lis 2026", date(2026, 11, 12)),
        ("November 12, 2026", date(2026, 11, 12)),
        ("3 marca", date(2027, 3, 3)),  # bez roku → najbliższy (marzec 2027 bliżej niż 2026)
        ("15 października", date(2026, 10, 15)),  # bez roku, niedawno minione
        ("10 stycznia", date(2027, 1, 10)),
    ],
)
def test_parse_date(text, expected):
    assert parse_date(text, REF.date()) == expected


@pytest.mark.parametrize("text", ["listopad 2026", "wkrótce", "", None, "Q1", "termin wkrótce, odbędzie sie online"])
def test_parse_date_missing(text):
    assert parse_date(text, REF.date()) is None


@pytest.mark.parametrize(
    "text,expected",
    [("10:00", time(10)), ("10.30-11.30", time(10, 30)), ("9 AM", time(9)), ("2:15 pm ET", time(14, 15)),
     ("godz. 17:00 CET", time(17)), ("brak", None), ("25:00", None)],
)
def test_parse_time(text, expected):
    assert parse_time(text) == expected


def test_resolve_timezone():
    assert resolve_timezone(None) == (WARSAW, True)
    assert resolve_timezone("bzdura")[1] is True
    assert resolve_timezone("CET")[1] is False
    tz, assumed = resolve_timezone("UTC+2")
    assert not assumed and tz.utcoffset(None) == timedelta(hours=2)
    tz, _ = resolve_timezone("America/New_York")
    assert str(tz) == "America/New_York"


def test_missing_zone_assumes_warsaw():
    dt, known, assumed = parse_event_datetime("12 listopada 2026", "10:00", None, REF)
    assert dt == datetime(2026, 11, 12, 10, 0, tzinfo=WARSAW)
    assert known and assumed


def test_zone_inside_time_string():
    dt, _, assumed = parse_event_datetime("12.11.2026", "10:00 UTC", None, REF)
    assert not assumed
    assert dt.hour == 11  # listopad: CET = UTC+1


def test_utc_conversion_across_eu_dst_end():
    # 25.10.2026 — koniec czasu letniego w UE
    before, _, _ = parse_event_datetime("2026-10-24", "10:00", "UTC", REF)
    after, _, _ = parse_event_datetime("2026-10-26", "10:00", "UTC", REF)
    assert before.hour == 12 and before.utcoffset() == timedelta(hours=2)
    assert after.hour == 11 and after.utcoffset() == timedelta(hours=1)


def test_us_eu_dst_gap():
    # 10.03.2026: USA już w czasie letnim (od 8.03), Polska jeszcze nie (od 29.03) → różnica 5h
    dt, _, _ = parse_event_datetime("2026-03-10", "11:00", "ET", REF)
    assert dt.hour == 16


def test_iso_with_offset_from_jsonld():
    dt, known, assumed = parse_event_datetime("2026-11-12T09:00:00Z", None, None, REF)
    assert dt == datetime(2026, 11, 12, 10, 0, tzinfo=WARSAW) and known and not assumed


def test_no_time_keeps_day():
    dt, known, _ = parse_event_datetime("12 listopada 2026", None, "PST", REF)
    assert dt.date() == date(2026, 11, 12) and not known


def test_no_date():
    assert parse_event_datetime(None, "10:00", None, REF)[0] is None


def test_conversion_crossing_midnight():
    # 23:30 UTC 31.12 → 00:30 Warsaw 1.01
    dt, _, _ = parse_event_datetime("31.12.2026", "23:30", "UTC", REF)
    assert dt.date() == date(2027, 1, 1) and dt.hour == 0


# --- statusy ---------------------------------------------------------------------------------

NOW = datetime(2026, 10, 20, 23, 59, tzinfo=WARSAW)


@pytest.mark.parametrize(
    "event,expected",
    [
        (None, config.STATUS_BRAK_DATY),
        (datetime(2026, 10, 20, 0, 0, tzinfo=WARSAW), config.STATUS_DZISIAJ),
        (datetime(2026, 10, 20, 23, 59, tzinfo=WARSAW), config.STATUS_DZISIAJ),
        (datetime(2026, 10, 21, 0, 0, tzinfo=WARSAW), config.STATUS_NAJBLIZSZE),  # tuż po północy
        (datetime(2026, 10, 19, 23, 59, tzinfo=WARSAW), config.STATUS_MINIONE),
        (datetime(2026, 10, 27, 23, 0, tzinfo=WARSAW), config.STATUS_NAJBLIZSZE),  # dziś + 7
        (datetime(2026, 10, 28, 0, 0, tzinfo=WARSAW), config.STATUS_POZNIEJ),  # dziś + 8
    ],
)
def test_time_status(event, expected):
    assert time_status(event, NOW) == expected


def test_time_status_uses_warsaw_calendar_day():
    # 22:30 UTC 20.10 = 00:30 Warsaw 21.10 → już nie „dzisiaj”
    utc_event = datetime(2026, 10, 20, 22, 30, tzinfo=timezone.utc)
    assert time_status(utc_event, datetime(2026, 10, 20, 12, tzinfo=WARSAW)) == config.STATUS_NAJBLIZSZE


def test_time_status_on_dst_change_day():
    now = datetime(2026, 10, 25, 1, 30, tzinfo=WARSAW)
    assert time_status(datetime(2026, 10, 25, 23, 0, tzinfo=WARSAW), now) == config.STATUS_DZISIAJ
    assert time_status("2026-10-25T10:00:00+01:00", now) == config.STATUS_DZISIAJ


def test_month_bounds_december():
    start, end = month_bounds(datetime(2026, 12, 15, tzinfo=WARSAW))
    assert start == datetime(2026, 12, 1, tzinfo=WARSAW) and end == datetime(2027, 1, 1, tzinfo=WARSAW)


def test_next_run_time_daily():
    assert next_run_time(datetime(2026, 10, 20, 8, 0, tzinfo=WARSAW), config.FREQ_DAILY).day == 20
    assert next_run_time(datetime(2026, 10, 20, 9, 0, tzinfo=WARSAW), config.FREQ_DAILY).day == 21


# 20.10.2026 to wtorek; domyślny termin tygodniowy: poniedziałek 9:00
@pytest.mark.parametrize(
    "now,expected",
    [
        (datetime(2026, 10, 19, 8, 59, tzinfo=WARSAW), datetime(2026, 10, 12, 9, tzinfo=WARSAW)),  # pon. przed 9:00
        (datetime(2026, 10, 19, 9, 0, tzinfo=WARSAW), datetime(2026, 10, 19, 9, tzinfo=WARSAW)),   # pon. 9:00
        (datetime(2026, 10, 20, 7, 0, tzinfo=WARSAW), datetime(2026, 10, 19, 9, tzinfo=WARSAW)),   # wtorek rano
        (datetime(2026, 10, 25, 23, 0, tzinfo=WARSAW), datetime(2026, 10, 19, 9, tzinfo=WARSAW)),  # niedziela
    ],
)
def test_last_due_time_weekly(now, expected):
    assert last_due_time(now) == expected


def test_weekly_custom_weekday_and_next_run():
    now = datetime(2026, 10, 20, 12, 0, tzinfo=WARSAW)  # wtorek
    assert last_due_time(now, config.FREQ_WEEKLY, 4) == datetime(2026, 10, 16, 9, tzinfo=WARSAW)  # piątek
    assert next_run_time(now) == datetime(2026, 10, 26, 9, tzinfo=WARSAW)
    assert next_run_time(now, config.FREQ_WEEKLY, 1) == datetime(2026, 10, 27, 9, tzinfo=WARSAW)


def test_weekly_slot_across_dst_change():
    # 26.10.2026 (pon.) jest już w czasie zimowym — termin nadal 9:00 czasu lokalnego
    nxt = next_run_time(datetime(2026, 10, 21, 12, 0, tzinfo=WARSAW))
    assert nxt.hour == 9 and nxt.utcoffset() == timedelta(hours=1)
    assert last_due_time(datetime(2026, 10, 21, 12, 0, tzinfo=WARSAW)).utcoffset() == timedelta(hours=2)
