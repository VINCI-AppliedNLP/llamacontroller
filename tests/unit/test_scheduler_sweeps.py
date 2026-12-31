"""Unit tests for the WindowScheduler shutdown/reload sweeps."""
import asyncio
from datetime import date, datetime

from llamacontroller.core.scheduler import WindowScheduler
from llamacontroller.db import crud
from llamacontroller.models.schedule import deserialize_snapshot, serialize_snapshot


def _persist_created_at(session, row):
    # frozen-clock tests need created_at before the clock time, not the real now
    crud.update_window(session, row, created_at=datetime(2026, 12, 1, 0, 0, 0))
    return row


def _make_pending_window(session, **overrides):
    fields = {
        "name": "test window",
        "recurrence": "daily",
        "weekday": None,
        "start_time": "09:00",
        "end_time": "11:00",
        "start_at": None,
        "end_at": None,
        "created_by": "admin",
    }
    fields.update(overrides)
    return _persist_created_at(session, crud.create_window(session, **fields))


def _make_active_window(session, snapshot, **overrides):
    fields = {
        "name": "active window",
        "recurrence": "daily",
        "weekday": None,
        "start_time": "09:00",
        "end_time": "11:00",
        "start_at": None,
        "end_at": None,
        "created_by": "admin",
    }
    fields.update(overrides)
    row = _persist_created_at(session, crud.create_window(session, **fields))
    crud.update_window_state(
        session, row,
        status="active",
        last_start_date=date(2026, 12, 16),
        active_snapshot=serialize_snapshot(snapshot),
        enabled=True,
    )
    return row


def _scheduler(session_factory, lifecycle, clock, max_failures=3):
    return WindowScheduler(
        session_factory=session_factory,
        lifecycle_manager=lifecycle,
        clock=clock,
        poll_interval=0.01,
        max_consecutive_failures=max_failures,
    )


# ---------------------------------------------------------------------------
# Shutdown sweep
# ---------------------------------------------------------------------------

async def test_shutdown_sweep_captures_all_loaded_instances(session_factory, db_session,
                                                           fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("0", "llama-3")
    fake_lifecycle.add_loaded("1", "qwen-7b")
    _make_pending_window(db_session)
    frozen_clock.set(datetime(2026, 12, 16, 10, 30, 0))  # after today's 09:00 start

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.list_windows(db_session)[0]
    assert window.status == "active"
    assert window.last_start_date == date(2026, 12, 16)
    snap = deserialize_snapshot(window.active_snapshot)
    assert {i["gpu_id"] for i in snap} == {"0", "1"}
    # both models unloaded
    assert fake_lifecycle.unload_calls == ["0:llama-3", "1:qwen-7b"]
    # model instances are gone
    assert len(fake_lifecycle.gpu_instances) == 0


async def test_shutdown_sweep_waits_for_in_flight_load(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    _make_pending_window(db_session)
    frozen_clock.set(datetime(2026, 12, 16, 10, 30, 0))
    fake_lifecycle.loading_keys = {"1:qwen-7b"}
    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    sched.load_wait_interval = 0.01

    sweep = asyncio.create_task(sched.tick())
    await asyncio.sleep(0.05)
    assert not sweep.done()
    fake_lifecycle.add_loaded("1", "qwen-7b")
    fake_lifecycle.loading_keys = set()
    await sweep
    db_session.expire_all()

    assert fake_lifecycle.unload_calls == ["1:qwen-7b"]
    window = crud.list_windows(db_session)[0]
    assert deserialize_snapshot(window.active_snapshot) == [
        {"gpu_id": "1", "model_id": "qwen-7b"}
    ]


async def test_shutdown_sweep_partial_failure_excluded_from_snapshot(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("0", "llama-3")
    fake_lifecycle.add_loaded("1", "qwen-7b")
    fake_lifecycle.fail_unloads.add("1:qwen-7b")
    _make_pending_window(db_session)
    frozen_clock.set(datetime(2026, 12, 16, 10, 30, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.list_windows(db_session)[0]
    snap = deserialize_snapshot(window.active_snapshot)
    assert snap == [{"gpu_id": "0", "model_id": "llama-3"}]
    assert window.status == "active"
    assert window.last_error is not None  # failure recorded
    # failed unload stays running
    assert "1:qwen-7b" in fake_lifecycle.gpu_instances


async def test_shutdown_sweep_empty_gpu_case(session_factory, db_session,
                                            fake_lifecycle, frozen_clock):
    # nothing loaded
    _make_pending_window(db_session)
    frozen_clock.set(datetime(2026, 12, 16, 10, 30, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.list_windows(db_session)[0]
    assert deserialize_snapshot(window.active_snapshot) == []
    assert window.status == "active"


# ---------------------------------------------------------------------------
# Reload sweep
# ---------------------------------------------------------------------------

async def test_reload_sweep_loads_snapshot_on_original_gpus(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    snapshot = [{"gpu_id": "0", "model_id": "llama-3"},
                {"gpu_id": "1", "model_id": "qwen-7b"}]
    _make_active_window(db_session, snapshot)
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))  # after 11:00 end

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.list_windows(db_session)[0]
    assert window.status == "pending"          # recurring: back to pending
    assert window.active_snapshot is None      # snapshot cleared
    assert fake_lifecycle.load_calls == [("llama-3", "0"), ("qwen-7b", "1")]
    assert window.consecutive_failures == 0


async def test_reload_sweep_skips_already_running(session_factory, db_session,
                                                  fake_lifecycle, frozen_clock):
    snapshot = [{"gpu_id": "0", "model_id": "llama-3"}]
    _make_active_window(db_session, snapshot)
    fake_lifecycle.add_loaded("0", "llama-3")  # already running manually
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.list_windows(db_session)[0]
    assert window.status == "pending"
    assert fake_lifecycle.load_calls == []     # skipped, not reloaded


async def test_reload_sweep_records_load_failure(session_factory, db_session,
                                                 fake_lifecycle, frozen_clock):
    snapshot = [{"gpu_id": "0", "model_id": "llama-3"}]
    _make_active_window(db_session, snapshot)
    fake_lifecycle.fail_loads.add("0:llama-3")
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.list_windows(db_session)[0]
    assert window.status == "pending"
    assert window.consecutive_failures == 1
    assert window.last_error is not None


async def test_reload_sweep_recurring_window_rearms_for_next_occurrence(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    snapshot = [{"gpu_id": "0", "model_id": "llama-3"}]
    row = _make_active_window(db_session, snapshot)
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.get_window(db_session, row.id)
    assert window.status == "pending"
    assert window.enabled is True
    assert window.consecutive_failures == 0


async def test_reload_sweep_one_shot_expires(session_factory, db_session,
                                             fake_lifecycle, frozen_clock):
    snapshot = [{"gpu_id": "0", "model_id": "llama-3"}]
    row = _make_active_window(
        db_session, snapshot,
        recurrence="none",
        start_time=None, end_time=None,
        start_at=datetime(2026, 12, 16, 9, 0, 0),
        end_at=datetime(2026, 12, 16, 12, 0, 0),
    )
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.get_window(db_session, row.id)
    assert window.status == "expired"
    assert window.enabled is False
    assert window.active_snapshot is None


async def test_reload_sweep_recurring_at_max_failures_cancels(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    snapshot = [{"gpu_id": "0", "model_id": "llama-3"}]
    row = _make_active_window(db_session, snapshot)
    crud.update_window(db_session, row, consecutive_failures=2)
    fake_lifecycle.fail_loads.add("0:llama-3")
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.get_window(db_session, row.id)
    assert window.status == "cancelled"  # 2 + 1 failure = max -> cancelled
    assert window.consecutive_failures == 3


async def test_shutdown_failure_counts_after_restart(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("0", "llama-3")
    fake_lifecycle.fail_unloads.add("0:llama-3")
    row = _make_pending_window(db_session)
    frozen_clock.set(datetime(2026, 12, 16, 9, 30, 0))
    await _scheduler(session_factory, fake_lifecycle, frozen_clock).tick()

    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))
    await _scheduler(session_factory, fake_lifecycle, frozen_clock).tick()  # "restarted" app
    db_session.expire_all()

    window = crud.get_window(db_session, row.id)
    assert window.consecutive_failures == 1
    assert "unload failed" in window.last_error


async def test_window_is_claimed_before_unloading(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("0", "llama-3")
    row = _make_pending_window(db_session)
    frozen_clock.set(datetime(2026, 12, 16, 9, 30, 0))
    seen = []
    unload = fake_lifecycle.unload_model

    async def spy(key):
        with session_factory() as db:  # what a concurrent cancel would read
            seen.append(crud.get_window(db, row.id).status)
        return await unload(key)

    fake_lifecycle.unload_model = spy
    await _scheduler(session_factory, fake_lifecycle, frozen_clock).tick()

    assert seen == ["active"]


async def test_shutdown_then_reload_in_same_tick_when_window_passed(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    # one-shot window, app down; start/end both passed -> shutdown + reload in one tick
    row = _make_active_window(
        db_session, [],
        recurrence="none",
        start_time=None, end_time=None,
        start_at=datetime(2026, 12, 16, 8, 0, 0),
        end_at=datetime(2026, 12, 16, 10, 0, 0),
    )
    crud.update_window_state(db_session, row, status="pending", active_snapshot=None,
                              last_start_date=None)
    fake_lifecycle.add_loaded("0", "llama-3")
    frozen_clock.set(datetime(2026, 12, 16, 11, 0, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window = crud.get_window(db_session, row.id)
    assert window.status == "expired"
    # the model was unloaded then reloaded (net state: running again)
    assert "0:llama-3" in fake_lifecycle.gpu_instances


async def test_failing_sweeps_are_isolated_per_window(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    # two windows both active; one has a failing reload -> other still processed
    snapshot_a = [{"gpu_id": "0", "model_id": "llama-3"}]
    snapshot_b = [{"gpu_id": "1", "model_id": "qwen-7b"}]
    row_a = _make_active_window(db_session, snapshot_a, name="a")
    row_b = _make_active_window(db_session, snapshot_b, name="b")
    fake_lifecycle.fail_loads.add("0:llama-3")
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))

    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    await sched.tick()
    db_session.expire_all()

    window_a = crud.get_window(db_session, row_a.id)
    window_b = crud.get_window(db_session, row_b.id)
    assert window_a.consecutive_failures == 1
    assert window_b.status == "pending"
    assert window_b.consecutive_failures == 0


# ---------------------------------------------------------------------------
# Cancel active window
# ---------------------------------------------------------------------------

async def test_cancel_active_reloads_snapshot_skipping_running(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("1", "qwen-7b")  # already running -> skipped
    row = _make_active_window(db_session, [
        {"gpu_id": "0", "model_id": "llama-3"},
        {"gpu_id": "1", "model_id": "qwen-7b"},
    ])
    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)

    result = await sched.cancel_active(db_session, row.id)

    assert fake_lifecycle.load_calls == [("llama-3", "0")]
    assert result["reloaded"] == 1 and result["errors"] == []
    db_session.expire_all()
    row = crud.get_window(db_session, row.id)
    assert (row.status, row.enabled, row.active_snapshot) == ("cancelled", False, None)


async def test_cancel_active_load_failure_stays_cancelled(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.fail_loads.add("0:llama-3")
    row = _make_active_window(db_session, [{"gpu_id": "0", "model_id": "llama-3"}])
    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)

    result = await sched.cancel_active(db_session, row.id)

    assert len(result["errors"]) == 1
    db_session.expire_all()
    row = crud.get_window(db_session, row.id)
    assert row.status == "cancelled"
    assert "llama-3" in row.last_error


async def test_cancel_active_hands_snapshot_to_other_active_window(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    first = _make_active_window(db_session, [{"gpu_id": "0", "model_id": "llama-3"}])
    other = _make_active_window(db_session, [{"gpu_id": "1", "model_id": "qwen-7b"}],
                                name="other")
    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)

    result = await sched.cancel_active(db_session, first.id)

    assert result["moved"] is True
    assert fake_lifecycle.load_calls == []
    db_session.expire_all()
    snap = deserialize_snapshot(crud.get_window(db_session, other.id).active_snapshot)
    assert {"gpu_id": "0", "model_id": "llama-3"} in snap
    assert len(snap) == 2


async def test_cancel_active_rejects_non_active(session_factory, db_session,
                                               fake_lifecycle, frozen_clock):
    import pytest
    from llamacontroller.core.scheduler import WindowConflictError

    row = _make_pending_window(db_session)
    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)
    with pytest.raises(WindowConflictError):
        await sched.cancel_active(db_session, row.id)
    with pytest.raises(LookupError):
        await sched.cancel_active(db_session, 999)


async def test_cancel_waits_for_running_sweep_and_tick_skips_cancelled(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    import asyncio

    row = _make_active_window(db_session, [{"gpu_id": "0", "model_id": "llama-3"}])
    frozen_clock.set(datetime(2026, 12, 16, 12, 0, 0))  # past the 11:00 end
    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)

    async with sched._lock:  # simulate a sweep in progress
        task = asyncio.ensure_future(sched.cancel_active(db_session, row.id))
        await asyncio.sleep(0.05)
        assert not task.done()
    await task

    await sched.tick()  # cancelled window must not be reloaded/modified again
    assert fake_lifecycle.load_calls == [("llama-3", "0")]
    db_session.expire_all()
    assert crud.get_window(db_session, row.id).status == "cancelled"


async def test_tick_skips_window_disabled_after_listing(
        session_factory, db_session, fake_lifecycle, frozen_clock):
    fake_lifecycle.add_loaded("0", "llama-3")
    first = _make_pending_window(db_session, name="a")
    second = _make_pending_window(db_session, name="b", start_time="09:30")
    frozen_clock.set(datetime(2026, 12, 16, 10, 30, 0))
    sched = _scheduler(session_factory, fake_lifecycle, frozen_clock)

    # disable both from a separate session right after the tick reads its list
    original = sched._evaluate

    async def evaluate(db, window, now):
        for w in (first, second):
            if w.id != window.id:
                with session_factory() as other:
                    crud.update_window(other, crud.get_window(other, w.id), enabled=False)
        await original(db, window, now)

    sched._evaluate = evaluate
    await sched.tick()
    db_session.expire_all()
    statuses = sorted(w.status for w in crud.list_windows(db_session))
    assert statuses == ["active", "pending"]  # only the first-evaluated one fired
