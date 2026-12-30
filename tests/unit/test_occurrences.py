"""Unit tests for pure occurrence math in core.scheduler."""
from datetime import date, datetime

import pytest

from llamacontroller.core.scheduler import (
    find_due_occurrence,
    next_occurrence_start,
    parse_hhmm,
    recurring_occurrence_end,
)

NOW = datetime(2026, 12, 16, 10, 0, 0)  # Wednesday, 2026-12-16 (weekday 2)


# -- parse_hhmm ---------------------------------------------------------------

def test_parse_hhmm_valid():
    assert parse_hhmm("00:00") == (0, 0)
    assert parse_hhmm("18:30") == (18, 30)
    assert parse_hhmm("23:59") == (23, 59)


def test_parse_hhmm_invalid():
    with pytest.raises(ValueError):
        parse_hhmm("24:00")
    with pytest.raises(ValueError):
        parse_hhmm("9:00")
    with pytest.raises(ValueError):
        parse_hhmm("18:60")
    with pytest.raises(ValueError):
        parse_hhmm("abc")


# -- find_due_occurrence ------------------------------------------------------

def _daily(start="18:00", end="09:00"):
    return {
        "recurrence": "daily",
        "weekday": None,
        "start_time": start,
        "end_time": end,
        "start_at": None,
        "end_at": None,
    }


def test_daily_fires_when_start_passed():
    # window created long ago, today 18:00 has passed -> fire today
    created = datetime(2026, 12, 10, 0, 0, 0)
    start = find_due_occurrence(_daily(), datetime(2026, 12, 16, 20, 0, 0), created, None)
    assert start == datetime(2026, 12, 16, 18, 0, 0)


def test_daily_does_not_fire_when_start_not_passed_and_created_today():
    created = datetime(2026, 12, 16, 9, 0, 0)  # today, before the 18:00 start
    start = find_due_occurrence(_daily(), NOW, created, None)
    assert start is None


def test_daily_catch_up_fires_yesterday_occurrence_when_window_existed_then():
    # window created yesterday 17:00 (before yesterday's 18:00 start), app down, now 10:00 today
    created = datetime(2026, 12, 15, 17, 0, 0)
    start = find_due_occurrence(_daily(), NOW, created, None)
    assert start == datetime(2026, 12, 15, 18, 0, 0)


def test_daily_no_stale_occurrence_when_created_after_occurrence():
    # window created yesterday 19:00 (after yesterday 18:00 start) -> no fire for yesterday
    created = datetime(2026, 12, 15, 19, 0, 0)
    start = find_due_occurrence(_daily(), NOW, created, None)
    assert start is None


def test_daily_last_start_date_dedupe_prevents_refire():
    created = datetime(2026, 12, 10, 0, 0, 0)
    now = datetime(2026, 12, 16, 20, 0, 0)
    # already fired today (last_start_date = today) -> no fire
    assert find_due_occurrence(_daily(), now, created, date(2026, 12, 16)) is None


def test_daily_fires_after_reload_when_last_start_date_yesterday():
    created = datetime(2026, 12, 10, 0, 0, 0)
    now = datetime(2026, 12, 17, 20, 0, 0)  # tomorrow, 20:00
    start = find_due_occurrence(_daily(), now, created, date(2026, 12, 16))
    assert start == datetime(2026, 12, 17, 18, 0, 0)


def test_one_shot_fires_after_start_at():
    fields = {
        "recurrence": "none", "weekday": None,
        "start_time": None, "end_time": None,
        "start_at": datetime(2026, 12, 16, 9, 0, 0),
        "end_at": datetime(2026, 12, 16, 12, 0, 0),
    }
    start = find_due_occurrence(fields, NOW, datetime(2026, 12, 16, 8, 0, 0), None)
    assert start == datetime(2026, 12, 16, 9, 0, 0)


def test_one_shot_not_due_before_start_at():
    fields = {
        "recurrence": "none", "weekday": None,
        "start_time": None, "end_time": None,
        "start_at": datetime(2026, 12, 17, 9, 0, 0),
        "end_at": datetime(2026, 12, 18, 12, 0, 0),
    }
    assert find_due_occurrence(fields, NOW, datetime(2026, 12, 16, 8, 0, 0), None) is None


def test_one_shot_dedupe_via_last_start_date():
    fields = {
        "recurrence": "none", "weekday": None,
        "start_time": None, "end_time": None,
        "start_at": datetime(2026, 12, 16, 9, 0, 0),
        "end_at": datetime(2026, 12, 16, 12, 0, 0),
    }
    start = find_due_occurrence(fields, NOW, datetime(2026, 12, 16, 8, 0, 0), date(2026, 12, 16))
    assert start is None


def test_weekly_fires_on_matching_weekday_after_start():
    # weekly on Wednesday (weekday 2), start 10:30 -> now Wed 11:00 -> fire today
    fields = {
        "recurrence": "weekly", "weekday": 2,
        "start_time": "10:30", "end_time": "20:00",
        "start_at": None, "end_at": None,
    }
    created = datetime(2026, 12, 1, 0, 0, 0)
    start = find_due_occurrence(fields, datetime(2026, 12, 16, 11, 0, 0), created, None)
    assert start == datetime(2026, 12, 16, 10, 30, 0)


def test_weekly_does_not_fire_on_non_matching_weekday():
    # weekly on Wednesday, today is Wednesday evening 20:00... no: today is Wednesday
    # let's use Thursday:
    now = datetime(2026, 12, 17, 20, 0, 0)  # Thursday
    fields = {
        "recurrence": "weekly", "weekday": 2,
        "start_time": "18:00", "end_time": "20:00",
        "start_at": None, "end_at": None,
    }
    created = datetime(2026, 12, 1, 0, 0, 0)
    # most recent Wednesday occurrence = this morning 18:00 (last week)
    start = find_due_occurrence(fields, now, created, date(2026, 12, 16))
    # already fired last Wednesday (last_start_date == 2026-12-16) -> None
    assert start is None


def test_weekly_fires_catch_up_on_past_weekday():
    # weekly Wednesday 18:00; app down Tuesday->Friday evening; now Friday 20:00;
    # most recent matching weekday was Wednesday (today-2) 18:00, created long ago
    now = datetime(2026, 12, 18, 20, 0, 0)  # Friday
    fields = {
        "recurrence": "weekly", "weekday": 2,
        "start_time": "18:00", "end_time": "20:00",
        "start_at": None, "end_at": None,
    }
    created = datetime(2026, 12, 1, 0, 0, 0)
    start = find_due_occurrence(fields, now, created, None)
    assert start == datetime(2026, 12, 16, 18, 0, 0)


# -- recurring_occurrence_end --------------------------------------------------

def test_occurrence_end_same_day():
    end = recurring_occurrence_end("10:00", "12:00", date(2026, 12, 16))
    assert end == datetime(2026, 12, 16, 12, 0, 0)


def test_occurrence_end_crossing_midnight():
    end = recurring_occurrence_end("18:00", "09:00", date(2026, 12, 16))
    assert end == datetime(2026, 12, 17, 9, 0, 0)


def test_occurrence_end_crossing_midnight_at_midnight():
    end = recurring_occurrence_end("22:00", "00:30", date(2026, 12, 16))
    assert end == datetime(2026, 12, 17, 0, 30, 0)


# -- next_occurrence_start ----------------------------------------------------

def test_next_occurrence_daily_future_today():
    fields = _daily()
    next_start = next_occurrence_start(fields, datetime(2026, 12, 16, 12, 0, 0))
    assert next_start == datetime(2026, 12, 16, 18, 0, 0)


def test_next_occurrence_daily_tomorrow_after_start():
    fields = _daily()
    next_start = next_occurrence_start(fields, datetime(2026, 12, 16, 19, 0, 0))
    assert next_start == datetime(2026, 12, 17, 18, 0, 0)


def test_next_occurrence_weekly_next_matching_weekday():
    # weekly Wednesday 18:00; now = Wednesday 10:00 -> today
    fields = {
        "recurrence": "weekly", "weekday": 2,
        "start_time": "18:00", "end_time": "20:00",
        "start_at": None, "end_at": None,
    }
    next_start = next_occurrence_start(fields, datetime(2026, 12, 16, 10, 0, 0))
    assert next_start == datetime(2026, 12, 16, 18, 0, 0)


def test_next_occurrence_weekly_next_week_after_start_passed():
    # weekly Wednesday 18:00; now = Wednesday 19:00 -> next week's Wednesday
    fields = {
        "recurrence": "weekly", "weekday": 2,
        "start_time": "18:00", "end_time": "20:00",
        "start_at": None, "end_at": None,
    }
    next_start = next_occurrence_start(fields, datetime(2026, 12, 16, 19, 0, 0))
    assert next_start == datetime(2026, 12, 23, 18, 0, 0)


def test_next_occurrence_one_shot_future():
    fields = {
        "recurrence": "none", "weekday": None,
        "start_time": None, "end_time": None,
        "start_at": datetime(2026, 12, 17, 18, 0, 0),
        "end_at": datetime(2026, 12, 18, 9, 0, 0),
    }
    next_start = next_occurrence_start(fields, NOW)
    assert next_start == datetime(2026, 12, 17, 18, 0, 0)


def test_next_occurrence_one_shot_past_returns_none():
    fields = {
        "recurrence": "none", "weekday": None,
        "start_time": None, "end_time": None,
        "start_at": datetime(2026, 12, 15, 18, 0, 0),
        "end_at": datetime(2026, 12, 16, 9, 0, 0),
    }
    assert next_occurrence_start(fields, NOW) is None
