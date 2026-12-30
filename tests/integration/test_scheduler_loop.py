"""Integration tests for the WindowScheduler asyncio background loop.

These drive the real ``WindowScheduler.run()`` loop (with a short poll
interval and an injected frozen clock) against an in-memory SQLite database
and a fake lifecycle manager, mirroring how the scheduler is wired in the
FastAPI lifespan.
"""
import asyncio
import time
from datetime import date, datetime

from llamacontroller.core.scheduler import WindowScheduler
from llamacontroller.db import crud


def _persist_created_at(session, row):
    # frozen-clock tests need created_at strictly before the occurrence start
    crud.update_window(session, row, created_at=datetime(2026, 12, 1, 0, 0, 0))
    return row


def _status_of(db_session, wid):
    db_session.expire_all()
    row = crud.get_window(db_session, wid)
    return row.status if row is not None else None


def _failures_of(db_session, wid):
    db_session.expire_all()
    row = crud.get_window(db_session, wid)
    return row.consecutive_failures if row is not None else None


async def _wait_for(predicate, timeout=5.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception:
            pass
        await asyncio.sleep(interval)
    raise AssertionError("timed out waiting for window condition")


def _make_scheduler(session_factory, lifecycle, clock):
    return WindowScheduler(
        session_factory=session_factory,
        lifecycle_manager=lifecycle,
        clock=clock,
        poll_interval=0.02,
    )


async def _stopped(sched, task):
    sched.stop()
    await asyncio.wait_for(task, timeout=2.0)
    assert task.done()


async def test_one_shot_lifecycle_via_background_loop(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("0", "llama-3")
    row = crud.create_window(
        db_session,
        name="nightly",
        recurrence="none",
        weekday=None,
        start_time=None,
        end_time=None,
        start_at=datetime(2026, 12, 16, 9, 0, 0),
        end_at=datetime(2026, 12, 16, 12, 0, 0),
        enabled=True,
        status="pending",
        created_by="admin",
    )
    _persist_created_at(db_session, row)
    frozen_clock.set(datetime(2026, 12, 16, 10, 0, 0))

    sched = _make_scheduler(session_factory, fake_lifecycle, frozen_clock)
    task = asyncio.create_task(sched.run())
    try:
        # startup -> shutdown fires immediately (occurrence already due)
        await _wait_for(lambda: _status_of(db_session, row.id) == "active")
        assert fake_lifecycle.gpu_instances == {}

        # end of the occurrence -> reload fires, one-shot expires
        frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))
        await _wait_for(lambda: _status_of(db_session, row.id) == "expired")
        assert fake_lifecycle.load_calls == [("llama-3", "0")]
        assert "0:llama-3" in fake_lifecycle.gpu_instances
    finally:
        await _stopped(sched, task)

    db_session.expire_all()
    final = crud.get_window(db_session, row.id)
    assert final.status == "expired"
    assert final.enabled is False
    assert final.active_snapshot is None


async def test_daily_window_fires_each_day_via_background_loop(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("0", "llama-3")
    row = crud.create_window(
        db_session,
        name="quiet hours",
        recurrence="daily",
        weekday=None,
        start_time="10:00",
        end_time="12:00",
        start_at=None,
        end_at=None,
        enabled=True,
        status="pending",
        created_by="admin",
    )
    _persist_created_at(db_session, row)
    frozen_clock.set(datetime(2026, 12, 16, 10, 30, 0))

    sched = _make_scheduler(session_factory, fake_lifecycle, frozen_clock)
    task = asyncio.create_task(sched.run())
    try:
        # today: shutdown fires
        await _wait_for(lambda: _status_of(db_session, row.id) == "active")
        assert "0:llama-3" not in fake_lifecycle.gpu_instances

        # today: reload fires, window re-arms as pending
        frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))
        await _wait_for(lambda: _status_of(db_session, row.id) == "pending")
        assert "0:llama-3" in fake_lifecycle.gpu_instances

        # tomorrow: the same window fires again
        frozen_clock.set(datetime(2026, 12, 17, 10, 30, 0))
        await _wait_for(lambda: _status_of(db_session, row.id) == "active")
        assert "0:llama-3" not in fake_lifecycle.gpu_instances
    finally:
        await _stopped(sched, task)

    db_session.expire_all()
    final = crud.get_window(db_session, row.id)
    assert final.status == "active"
    assert final.last_start_date == date(2026, 12, 17)


async def test_catch_up_fires_past_occurrence_on_startup(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    # window created while app was "down"; start already passed when scheduler starts
    fake_lifecycle.add_loaded("0", "llama-3")
    fake_lifecycle.add_loaded("1", "qwen-7b")
    row = crud.create_window(
        db_session,
        name="catch-up",
        recurrence="none",
        weekday=None,
        start_time=None,
        end_time=None,
        start_at=datetime(2026, 12, 16, 9, 0, 0),
        end_at=datetime(2026, 12, 16, 12, 0, 0),
        enabled=True,
        status="pending",
        created_by="admin",
    )
    _persist_created_at(db_session, row)
    frozen_clock.set(datetime(2026, 12, 16, 11, 0, 0))  # past start, before end

    sched = _make_scheduler(session_factory, fake_lifecycle, frozen_clock)
    task = asyncio.create_task(sched.run())
    try:
        await _wait_for(lambda: _status_of(db_session, row.id) == "active")
        assert fake_lifecycle.gpu_instances == {}
        snap = crud.get_window(db_session, row.id).active_snapshot
        assert snap is not None
    finally:
        await _stopped(sched, task)


async def test_failing_window_does_not_stop_background_loop(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    from llamacontroller.models.schedule import serialize_snapshot

    row_a = crud.create_window(
        db_session, name="failing", recurrence="daily", weekday=None,
        start_time="10:00", end_time="12:00", start_at=None, end_at=None,
        enabled=True, status="pending", created_by="admin",
    )
    row_b = crud.create_window(
        db_session, name="healthy", recurrence="daily", weekday=None,
        start_time="10:00", end_time="12:00", start_at=None, end_at=None,
        enabled=True, status="pending", created_by="admin",
    )
    _persist_created_at(db_session, row_a)
    _persist_created_at(db_session, row_b)
    for row in (row_a, row_b):
        crud.update_window_state(
            db_session, row,
            status="active",
            last_start_date=date(2026, 12, 16),
            active_snapshot=serialize_snapshot(
                [{"gpu_id": "0", "model_id": "llama-3"}] if row is row_a
                else [{"gpu_id": "1", "model_id": "qwen-7b"}]
            ),
            enabled=True,
        )
    fake_lifecycle.fail_loads.add("0:llama-3")
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))  # end of window passed

    sched = _make_scheduler(session_factory, fake_lifecycle, frozen_clock)
    task = asyncio.create_task(sched.run())
    try:
        await _wait_for(lambda: (
            _status_of(db_session, row_b.id) == "pending"
            and _status_of(db_session, row_a.id) in ("pending", "cancelled")
        ), timeout=5.0)
        assert _failures_of(db_session, row_a.id) >= 1
        assert _failures_of(db_session, row_b.id) == 0
        # healthy window reloaded its model
        assert ("qwen-7b", "1") in fake_lifecycle.load_calls
    finally:
        await _stopped(sched, task)


async def test_stop_terminates_background_loop(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    sched = _make_scheduler(session_factory, fake_lifecycle, frozen_clock)
    task = asyncio.create_task(sched.run())
    await asyncio.sleep(0.1)
    sched.stop()
    await asyncio.wait_for(task, timeout=2.0)
    assert task.done()
