"""Unit tests for shutdown-window CRUD against in-memory SQLite."""
from datetime import date, datetime

from llamacontroller.db import crud
from llamacontroller.models.schedule import deserialize_snapshot, serialize_snapshot


def _make_window(session, **overrides):
    fields = {
        "name": None,
        "recurrence": "daily",
        "weekday": None,
        "start_time": "18:00",
        "end_time": "09:00",
        "start_at": None,
        "end_at": None,
        "created_by": "admin",
    }
    fields.update(overrides)
    return crud.create_window(session, **fields)


def test_create_window_persists(db_session):
    row = _make_window(db_session, name="quiet hours")
    assert row.id is not None
    assert row.name == "quiet hours"
    assert row.status == "pending"
    assert row.enabled is True
    assert row.consecutive_failures == 0
    assert row.created_at is not None
    # local, not UTC: the scheduler compares it with datetime.now()
    assert abs((datetime.now() - row.created_at).total_seconds()) < 60


def test_get_window_returns_row(db_session):
    row = _make_window(db_session)
    fetched = crud.get_window(db_session, row.id)
    assert fetched is not None
    assert fetched.id == row.id
    assert fetched.start_time == "18:00"


def test_get_window_missing_returns_none(db_session):
    assert crud.get_window(db_session, 999) is None


def test_list_windows_returns_all_pending(db_session):
    _make_window(db_session, name="a")
    _make_window(db_session, name="b", start_time="20:00")
    rows = crud.list_windows(db_session)
    assert len(rows) == 2


def test_list_windows_filters_status(db_session):
    _make_window(db_session, name="a")
    row = _make_window(db_session, name="b")
    row.status = "cancelled"
    db_session.commit()
    rows = crud.list_windows(db_session, status="pending")
    assert len(rows) == 1
    assert rows[0].name == "a"


def test_list_windows_filters_enabled(db_session):
    _make_window(db_session, name="a")
    row = _make_window(db_session, name="b")
    row.enabled = False
    db_session.commit()
    rows = crud.list_windows(db_session, enabled=True)
    assert len(rows) == 1


def test_list_windows_respects_limit(db_session):
    for i in range(5):
        _make_window(db_session, name=f"w{i}", start_time=f"{10 + i:02d}:00",
                     end_time="23:00")
    rows = crud.list_windows(db_session, limit=3)
    assert len(rows) == 3


def test_update_window_partial(db_session):
    row = _make_window(db_session, name="a")
    updated = crud.update_window(db_session, row, name="renamed", consecutive_failures=2)
    assert updated.name == "renamed"
    assert updated.consecutive_failures == 2
    assert updated.start_time == "18:00"


def test_update_window_state(db_session):
    row = _make_window(db_session)
    updated = crud.update_window_state(db_session, row, status="active",
                                      last_start_date=date(2026, 12, 16))
    assert updated.status == "active"
    assert updated.last_start_date == date(2026, 12, 16)


def test_delete_window_removes(db_session):
    row = _make_window(db_session)
    assert crud.delete_window(db_session, row.id) is True
    assert crud.get_window(db_session, row.id) is None


def test_delete_window_missing_returns_false(db_session):
    assert crud.delete_window(db_session, 999) is False


def test_find_duplicate_window(db_session):
    _make_window(db_session, name="dup", start_time="18:00", end_time="09:00")
    dup = crud.find_duplicate_window(db_session, name="dup", recurrence="daily",
                                     weekday=None, start_time="18:00", end_time="09:00",
                                     start_at=None, end_at=None)
    assert dup is not None
    # different name -> not a duplicate
    other = crud.find_duplicate_window(db_session, name="other", recurrence="daily",
                                       weekday=None, start_time="18:00", end_time="09:00",
                                       start_at=None, end_at=None)
    assert other is None


def test_find_duplicate_ignores_expired_and_cancelled(db_session):
    row = _make_window(db_session, name="dup")
    row.status = "cancelled"
    db_session.commit()
    dup = crud.find_duplicate_window(db_session, name="dup", recurrence="daily",
                                     weekday=None, start_time="18:00", end_time="09:00",
                                     start_at=None, end_at=None)
    assert dup is None


def test_snapshot_round_trip_via_model(db_session):
    snap = [{"gpu_id": "0", "model_id": "llama-3"},
            {"gpu_id": "0,1", "model_id": "qwen-7b"}]
    row = _make_window(db_session, active_snapshot=serialize_snapshot(snap))
    db_session.commit()
    fetched = crud.get_window(db_session, row.id)
    assert deserialize_snapshot(fetched.active_snapshot) == snap


def test_one_shot_window_persists_absolute_times(db_session):
    row = _make_window(
        db_session,
        recurrence="none",
        weekday=None,
        start_time=None, end_time=None,
        start_at=datetime(2026, 12, 20, 18, 0, 0),
        end_at=datetime(2026, 12, 21, 9, 0, 0),
    )
    assert row.start_at == datetime(2026, 12, 20, 18, 0, 0)
    assert row.end_at == datetime(2026, 12, 21, 9, 0, 0)
    assert row.start_time is None

def test_update_window_skips_unknown_kwargs(db_session):
    row = _make_window(db_session, name="a")
    updated = crud.update_window(db_session, row, name="renamed", not_a_real_field="x")
    assert updated.name == "renamed"


def test_find_duplicate_excludes_self_by_id(db_session):
    row = _make_window(db_session, name="dup")
    excluded = crud.find_duplicate_window(
        db_session, name="dup", recurrence="daily", weekday=None,
        start_time="18:00", end_time="09:00", start_at=None, end_at=None,
        exclude_id=row.id,
    )
    assert excluded is None
    found = crud.find_duplicate_window(
        db_session, name="dup", recurrence="daily", weekday=None,
        start_time="18:00", end_time="09:00", start_at=None, end_at=None,
    )
    assert found is not None
