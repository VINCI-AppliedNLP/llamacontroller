"""Unit tests for the CreateWindowRequest validation model."""
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from llamacontroller.models.schedule import (
    CreateWindowRequest,
    check_future_window,
)

NOW = datetime(2026, 12, 16, 12, 0, 0)


# -- one-shot shape -----------------------------------------------------------

def test_one_shot_valid():
    req = CreateWindowRequest(
        name="night",
        recurrence="none",
        start_at=NOW + timedelta(hours=2),
        end_at=NOW + timedelta(hours=4),
    )
    assert req.recurrence == "none"
    assert req.name == "night"


def test_one_shot_requires_start_at_and_end_at():
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="none", start_at=NOW + timedelta(hours=1))
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="none", end_at=NOW + timedelta(hours=1))


def test_one_shot_rejects_end_before_start():
    with pytest.raises(ValidationError):
        CreateWindowRequest(
            recurrence="none",
            start_at=NOW + timedelta(hours=4),
            end_at=NOW + timedelta(hours=2),
        )


def test_one_shot_rejects_recurring_fields():
    with pytest.raises(ValidationError):
        CreateWindowRequest(
            recurrence="none",
            start_at=NOW + timedelta(hours=2),
            end_at=NOW + timedelta(hours=4),
            start_time="18:00",
        )
    with pytest.raises(ValidationError):
        CreateWindowRequest(
            recurrence="none",
            start_at=NOW + timedelta(hours=2),
            end_at=NOW + timedelta(hours=4),
            weekday=0,
        )


# -- recurring shape ----------------------------------------------------------

def test_recurring_daily_valid():
    req = CreateWindowRequest(recurrence="daily", start_time="18:00", end_time="09:00")
    assert req.weekday is None


def test_recurring_weekly_requires_weekday():
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="weekly", start_time="18:00", end_time="09:00")


def test_recurring_weekly_with_weekday_valid():
    req = CreateWindowRequest(
        recurrence="weekly", weekday=0, start_time="18:00", end_time="09:00"
    )
    assert req.weekday == 0


def test_recurring_rejects_weekday_for_daily():
    with pytest.raises(ValidationError):
        CreateWindowRequest(
            recurrence="daily", weekday=0, start_time="18:00", end_time="09:00"
        )


def test_recurring_requires_start_and_end_time():
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="daily", start_time="18:00")
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="daily", end_time="09:00")


def test_recurring_rejects_malformed_time():
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="daily", start_time="25:00", end_time="09:00")
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="daily", start_time="18:00", end_time="9:00")


def test_recurring_rejects_equal_times():
    with pytest.raises(ValidationError):
        CreateWindowRequest(recurrence="daily", start_time="18:00", end_time="18:00")


def test_recurring_rejects_absolute_datetimes():
    with pytest.raises(ValidationError):
        CreateWindowRequest(
            recurrence="daily",
            start_time="18:00",
            end_time="09:00",
            start_at=NOW + timedelta(hours=2),
        )


def test_name_is_normalized():
    req = CreateWindowRequest(
        name="  night window  ",
        recurrence="daily",
        start_time="18:00",
        end_time="09:00",
    )
    assert req.name == "night window"


def test_empty_name_becomes_none():
    req = CreateWindowRequest(
        name="   ",
        recurrence="daily",
        start_time="18:00",
        end_time="09:00",
    )
    assert req.name is None


# -- future / horizon (via check_future_window) ------------------------------

def test_future_window_valid():
    req = CreateWindowRequest(
        recurrence="none",
        start_at=NOW + timedelta(days=1),
        end_at=NOW + timedelta(days=1, hours=5),
    )
    check_future_window(req, NOW)  # should not raise


def test_future_window_rejects_past_start():
    req = CreateWindowRequest(
        recurrence="none",
        start_at=NOW - timedelta(hours=1),
        end_at=NOW + timedelta(hours=1),
    )
    with pytest.raises(ValueError, match="future"):
        check_future_window(req, NOW)


def test_future_window_rejects_too_far_ahead():
    req = CreateWindowRequest(
        recurrence="none",
        start_at=NOW + timedelta(days=31),
        end_at=NOW + timedelta(days=31, hours=1),
    )
    with pytest.raises(ValueError, match="30"):
        check_future_window(req, NOW)


def test_future_window_ignores_recurring():
    req = CreateWindowRequest(
        recurrence="daily", start_time="18:00", end_time="09:00"
    )
    check_future_window(req, NOW)  # recurring: no absolute-time constraint
