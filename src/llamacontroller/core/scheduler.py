"""
Time-window based model shutdown/reload scheduler.

The scheduler owns a small in-process ``asyncio`` background loop that evaluates
pending/active shutdown windows against the clock and fires the due steps
(shutdown sweep, reload sweep) sequentially.  All state changes persist to the
``shutdown_windows`` table via ``db/crud.py``.

The pure occurrence math (no I/O, no clock) is split into module-level helpers
so it can be unit-tested directly; the ``WindowScheduler`` class on top is driven
by an injectable clock in tests.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple

from ..db import crud
from ..models.schedule import deserialize_snapshot, serialize_snapshot

logger = logging.getLogger(__name__)

HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(value: str) -> Tuple[int, int]:
    """Parse an HH:MM string into (hour, minute). Raises ValueError on bad input."""
    if not isinstance(value, str):
        raise ValueError(f"invalid time (expected HH:MM): {value!r}")
    m = HHMM_RE.match(value)
    if not m:
        raise ValueError(f"invalid time (expected HH:MM): {value!r}")
    return int(m.group(1)), int(m.group(2))


def _combine(day: date, hour: int, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute)


def find_due_occurrence(fields: dict, now: datetime, created_at: Optional[datetime],
                        last_start_date: Optional[date]) -> Optional[datetime]:
    """Return the occurrence start datetime that should fire now, or None.

    ``fields`` is a dict with keys ``recurrence`` ('none'/'daily'/'weekly'),
    ``weekday`` (0=Mon..6=Sun, weekly only), ``start_time``/``end_time`` (HH:MM,
    recurring only), ``start_at``/``end_at`` (absolute, one-shot only).

    ``last_start_date`` deduplicates double-fires: the candidate occurrence is
    only returned when it is genuinely due (start <= now), that occurrence has
    not been fired yet (its date differs from ``last_start_date``) and the
    window existed before it started (``start >= created_at``).
    """
    recurrence = fields.get("recurrence") or "none"

    if recurrence == "none":
        start_at = fields.get("start_at")
        if start_at is None or now < start_at:
            return None
        if last_start_date is not None and last_start_date == start_at.date():
            return None
        return start_at

    max_back = 1 if recurrence == "daily" else 7
    start_time = fields.get("start_time")
    if start_time is None:
        return None
    try:
        hour, minute = parse_hhmm(start_time)
    except ValueError:
        return None

    for offset in range(max_back + 1):
        cand_date = now.date() - timedelta(days=offset)
        if recurrence == "weekly" and (fields.get("weekday") is None
                                       or cand_date.weekday() != fields.get("weekday")):
            continue
        cand_start = _combine(cand_date, hour, minute)
        if cand_start > now:
            continue
        if created_at is not None and cand_start < created_at:
            # window created after this occurrence started -> only future
            # occurrences may fire; nothing is due
            return None
        if last_start_date is not None and last_start_date == cand_date:
            return None
        return cand_start

    return None


def recurring_occurrence_end(start_time: str, end_time: str, start_date: date) -> datetime:
    """End datetime of the recurring occurrence that started on ``start_date``."""
    sh, sm = parse_hhmm(start_time)
    eh, em = parse_hhmm(end_time)
    start = _combine(start_date, sh, sm)
    end = _combine(start_date, eh, em)
    if end <= start:
        end += timedelta(days=1)
    return end


def next_occurrence_start(fields: dict, now: datetime) -> Optional[datetime]:
    """Start datetime of the next upcoming occurrence (display/countdown)."""
    recurrence = fields.get("recurrence") or "none"

    if recurrence == "none":
        start_at = fields.get("start_at")
        if start_at is None or now >= start_at:
            return None
        return start_at

    start_time = fields.get("start_time")
    if start_time is None:
        return None
    try:
        hour, minute = parse_hhmm(start_time)
    except ValueError:
        return None

    if recurrence == "daily":
        cand = _combine(now.date(), hour, minute)
        if cand <= now:
            cand += timedelta(days=1)
        return cand

    if recurrence == "weekly":
        weekday = fields.get("weekday")
        for offset in range(8):
            cand_date = now.date() + timedelta(days=offset)
            if cand_date.weekday() != weekday:
                continue
            cand = _combine(cand_date, hour, minute)
            if cand > now:
                return cand
        return None  # unreachable for valid configs

    return None


def get_active_blackout(db, now: datetime) -> Optional[dict]:
    """Describe the shutdown window(s) currently holding the GPUs down, or None.

    A window blocks from the moment it goes active until its reload step
    finishes, so ``restoring`` is True once the end time has passed. Overlapping
    windows are merged: earliest start, latest end.
    """
    spans = []
    for window in crud.list_windows(db, status="active", enabled=True, limit=1000):
        if window.recurrence == "none":
            start, end = window.start_at, window.end_at
        elif window.last_start_date is not None:
            hour, minute = parse_hhmm(window.start_time)
            start = _combine(window.last_start_date, hour, minute)
            end = recurring_occurrence_end(
                window.start_time, window.end_time, window.last_start_date
            )
        else:
            continue
        if start is None or end is None:
            continue
        spans.append((start, end, window.name or f"Window #{window.id}"))

    if not spans:
        return None
    end = max(span[1] for span in spans)
    return {
        "names": ", ".join(span[2] for span in spans),
        "start": min(span[0] for span in spans),
        "end": end,
        "seconds_remaining": max(0, int((end - now).total_seconds())),
        "restoring": now >= end,
    }


def blackout_message(blackout: dict) -> str:
    """Why a model load is being refused."""
    return (
        f"Model loading is disabled by the scheduled shutdown '{blackout['names']}' "
        f"until {blackout['end']:%Y-%m-%d %H:%M} (server time)"
    )


def reenable_fields(window, now: datetime) -> dict:
    """Fields to store when re-enabling a pending window.

    An occurrence whose start already passed must not fire retroactively, so its
    date is recorded in ``last_start_date`` (recurring). A one-shot whose start
    has passed cannot be re-enabled (ValueError).
    """
    fields = {
        "recurrence": window.recurrence,
        "weekday": window.weekday,
        "start_time": window.start_time,
        "end_time": window.end_time,
        "start_at": window.start_at,
        "end_at": window.end_at,
    }
    if window.recurrence == "none":
        if window.start_at is None or window.start_at <= now:
            raise ValueError("window start time has passed and it cannot be re-enabled")
        return {"enabled": True}
    due = find_due_occurrence(fields, now, window.created_at, window.last_start_date)
    if due is not None:
        return {"enabled": True, "last_start_date": due.date()}
    return {"enabled": True}


class WindowConflictError(ValueError):
    """The window is not in a state that allows the requested operation."""


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

def _split_instance_key(instance_key):
    """Split an instance key like '0:llama-3' into (gpu_id, model_id)."""
    key = str(instance_key)
    if ":" not in key:
        return None, None
    gpu_id, _, model_id = key.partition(":")
    if not gpu_id or not model_id:
        return None, None
    return gpu_id, model_id


def _instance_parts(instance_key, instance_value):
    """Return (gpu_id, model_id) for one loaded instance.

    Prefers the GpuInstance object's own attributes when available.
    """
    if instance_value is not None and not isinstance(instance_value, bool):
        gpu_id = getattr(instance_value, "gpu_id", None)
        model_id = getattr(instance_value, "model_id", None)
        if gpu_id is not None and model_id is not None:
            return str(gpu_id), str(model_id)
    gpu_id, model_id = _split_instance_key(instance_key)
    if gpu_id is None:
        return None, None
    return str(gpu_id), str(model_id)


class WindowScheduler:
    """In-process asyncio scheduler for time-windowed model shutdown/reload.

    The scheduler is driven by a single background ``run()`` task (started in
    the FastAPI lifespan) and is also callable directly in unit tests via
    ``tick()`` with an injectable clock.
    """

    def __init__(self,
                 session_factory,
                 lifecycle_manager,
                 *,
                 clock=None,
                 poll_interval: float = 5.0,
                 max_consecutive_failures: int = 3):
        self.session_factory = session_factory
        self.lifecycle = lifecycle_manager
        self.clock = clock or datetime.now
        self.poll_interval = poll_interval
        self.max_consecutive_failures = max_consecutive_failures
        self.load_wait_interval = 0.5
        self._stopped = False
        # serializes tick sweeps against manual cancel-active
        self._lock = asyncio.Lock()

    # -- lifecycle helpers -----------------------------------------------

    async def run(self):
        """Background loop: evaluate every enabled window every poll_interval."""
        logger.info("WindowScheduler started")
        while not self._stopped:
            try:
                await self.tick()
            except Exception:
                logger.exception("WindowScheduler tick failed")
            try:
                await asyncio.sleep(self.poll_interval)
            except asyncio.CancelledError:
                break
        logger.info("WindowScheduler stopped")

    def stop(self):
        self._stopped = True

    # -- evaluation -------------------------------------------------------

    async def tick(self):
        """Evaluate all enabled windows once."""
        async with self._lock:
            now = self.clock()
            with self.session_factory() as db:
                windows = crud.list_windows(db, enabled=True, limit=1000)
                windows = [w for w in windows if w.status in ("pending", "active")]
                for window in windows:
                    try:
                        # earlier awaits in this sweep (or a toggle/cancel) may
                        # have changed the row since the list was read
                        db.refresh(window)
                        if not window.enabled or window.status not in ("pending", "active"):
                            continue
                        await self._evaluate(db, window, now)
                    except Exception:
                        logger.exception("Window %s evaluation failed", window.id)

    async def cancel_active(self, db, window_id: int) -> dict:
        """Cancel an active window and restore its models.

        Returns ``{"window", "reloaded", "moved", "errors"}``. Raises
        ``LookupError`` if unknown and ``WindowConflictError`` if not active.
        Load failures do not block the cancel; they are kept in ``last_error``.
        """
        async with self._lock:
            window = crud.get_window(db, window_id)
            if window is None:
                raise LookupError("window not found")
            db.refresh(window)
            if window.status != "active":
                raise WindowConflictError(
                    f"window is {window.status} and cannot be cancelled"
                )

            snapshot = deserialize_snapshot(window.active_snapshot)
            others = [
                w for w in crud.list_windows(db, status="active", limit=1000)
                if w.id != window.id
            ]
            errors: List[str] = []
            reloaded = 0
            moved = False

            if others:
                # another window still holds the GPUs down: hand the models over
                target = others[0]
                merged = deserialize_snapshot(target.active_snapshot)
                for inst in snapshot:
                    if inst not in merged:
                        merged.append(inst)
                crud.update_window_state(
                    db, target, active_snapshot=serialize_snapshot(merged)
                )
                moved = True
            else:
                gpu_instances = getattr(self.lifecycle, "gpu_instances", None) or {}
                for inst in snapshot:
                    key = f"{inst['gpu_id']}:{inst['model_id']}"
                    if key in gpu_instances:
                        continue
                    try:
                        await self.lifecycle.load_model(inst["model_id"], inst["gpu_id"])
                        reloaded += 1
                    except Exception as exc:
                        errors.append(f"{key}: {exc}")

            db.refresh(window)
            crud.update_window_state(
                db, window,
                status="cancelled",
                enabled=False,
                active_snapshot=None,
                last_error="; ".join(errors) if errors else None,
            )
            return {"window": window, "reloaded": reloaded, "moved": moved, "errors": errors}

    async def _evaluate(self, db, window, now):
        # shutdown step (pending windows whose occurrence is due)
        if window.status == "pending":
            fields = {
                "recurrence": window.recurrence,
                "weekday": window.weekday,
                "start_time": window.start_time,
                "end_time": window.end_time,
                "start_at": window.start_at,
                "end_at": window.end_at,
            }
            start = find_due_occurrence(fields, now, window.created_at, window.last_start_date)
            if start is not None:
                await self._shutdown_step(db, window, start)

        # reload step (active windows whose snapshot end time has passed)
        if window.status == "active":
            await self._reload_step(db, window, now)

    # -- steps ------------------------------------------------------------

    async def _shutdown_step(self, db, window, start):
        snapshot: List[dict] = []
        errors: List[str] = []

        # claim the window first so it cannot be cancelled/disabled mid-sweep
        crud.update_window_state(
            db, window, status="active", last_start_date=start.date(), last_error=None
        )

        # a model still loading is not in gpu_instances yet and would survive
        while getattr(self.lifecycle, "loading_keys", None):
            await asyncio.sleep(self.load_wait_interval)
        gpu_instances = getattr(self.lifecycle, "gpu_instances", None) or {}

        for instance_key, instance_value in list(gpu_instances.items()):
            key = str(instance_key)
            try:
                await self.lifecycle.unload_model(key)
            except Exception as exc:
                errors.append(f"{key}: {exc}")
                continue
            gpu_id, model_id = _instance_parts(key, instance_value)
            if gpu_id is None:
                errors.append(f"{key}: could not parse instance key")
                continue
            snapshot.append({"gpu_id": gpu_id, "model_id": model_id})

        window.active_snapshot = serialize_snapshot(snapshot)
        window.last_error = "; ".join(errors) if errors else None
        crud.update_window_state(
            db, window,
            active_snapshot=window.active_snapshot,
            last_error=window.last_error,
        )
        crud.create_audit_log(
            db,
            action="window_shutdown",
            success=not errors,
            resource=str(window.id),
            details=f"window '{window.name or window.id}': "
                    f"{len(snapshot)} instance(s) shut down"
                    + (f"; {len(errors)} failed" if errors else ""),
        )
        logger.info(
            "Window %s shutdown fired: %d snapshot instance(s), %d error(s)",
            window.id, len(snapshot), len(errors),
        )

    async def _reload_step(self, db, window, now):
        # end of the occurrence that started on last_start_date (or end_at)
        if window.recurrence == "none":
            end = window.end_at
        elif window.last_start_date is not None:
            end = recurring_occurrence_end(
                window.start_time, window.end_time, window.last_start_date
            )
        else:
            end = None

        if end is None:
            logger.warning("Window %s active but no end time; skipping reload", window.id)
            return
        if now < end:
            return  # window not over yet

        snapshot = deserialize_snapshot(window.active_snapshot)
        errors: List[str] = []
        loaded: List[dict] = []
        gpu_instances = getattr(self.lifecycle, "gpu_instances", None) or {}

        for inst in snapshot:
            key = f"{inst['gpu_id']}:{inst['model_id']}"
            if key in gpu_instances:
                continue  # already running -> nothing to do
            try:
                await self.lifecycle.load_model(inst["model_id"], inst["gpu_id"])
                loaded.append(inst)
            except Exception as exc:
                errors.append(f"{key}: {exc}")

        # an active window's last_error is the persisted shutdown-step failure
        shutdown_failed = bool(window.last_error)
        occurrence_failed = shutdown_failed or bool(errors)

        if occurrence_failed:
            new_failures = (window.consecutive_failures or 0) + 1
            last_error = "; ".join(errors) if errors else (window.last_error or "occurrence failed")
        else:
            new_failures = 0
            last_error = None

        is_one_shot = window.recurrence == "none"
        new_status = "expired" if is_one_shot else "pending"
        new_enabled = False if is_one_shot else (window.enabled if window.enabled is not None else True)

        window.active_snapshot = None
        window.consecutive_failures = new_failures
        window.last_error = last_error
        window.status = new_status
        window.enabled = new_enabled
        crud.update_window_state(
            db, window,
            active_snapshot=None,
            consecutive_failures=new_failures,
            last_error=last_error,
            status=new_status,
            enabled=new_enabled,
        )

        # 3 consecutive failed occurrences -> recurring window cancelled (terminal)
        if not is_one_shot and new_failures >= self.max_consecutive_failures:
            crud.update_window_state(db, window, status="cancelled")
            logger.warning("Window %s cancelled after %d consecutive failures",
                           window.id, new_failures)
            crud.create_audit_log(
                db,
                action="window_failed",
                success=False,
                resource=str(window.id),
                details=f"window '{window.name or window.id}': "
                        f"{new_failures} consecutive failed occurrences",
            )

        crud.create_audit_log(
            db,
            action="window_reload",
            success=not occurrence_failed,
            resource=str(window.id),
            details=f"window '{window.name or window.id}': "
                    f"{len(loaded)} instance(s) reloaded"
                    + (f"; {len(errors)} failed" if errors else ""),
        )
        if is_one_shot:
            crud.create_audit_log(
                db,
                action="window_expired",
                success=True,
                resource=str(window.id),
                details=f"one-shot window '{window.name or window.id}' expired",
            )
        logger.info(
            "Window %s reload fired: %d reloaded, %d failed, status=%s",
            window.id, len(loaded), len(errors), is_one_shot and "expired" or "pending",
        )
