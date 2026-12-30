"""
End-to-end smoke test of load/unload and scheduled shutdown windows using the
fake llama-server (tests/mock/llama-server.bat) and the mock nvidia-smi.

No GPU, no real models. Real code paths exercised: ModelLifecycleManager,
LlamaCppAdapter (subprocess + /health polling), ProcessRegistry, WindowScheduler.
Models take MOCK_LLAMA_LOAD_SECONDS to load and the process lingers
MOCK_LLAMA_UNLOAD_SECONDS after being stopped.

Runs in a temp working directory with a throwaway config and DB, so the real
config/, data/ and database are untouched.

Run (from anywhere):
    python scripts/test_windows_mock_llama.py [--load 6] [--unload 3]
"""
import argparse
import asyncio
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

MOCK_BAT = ROOT / "tests" / "mock" / "llama-server.bat"


def write_config(cfg_dir: Path, work: Path) -> None:
    cfg_dir.mkdir()
    for name in ("alpha", "beta"):
        (work / f"{name}.gguf").write_bytes(b"\0" * 1024)
    (cfg_dir / "llamacpp-config.yaml").write_text(
        "llama_cpp:\n"
        "  executable_path: '{}'\n"
        "  default_host: 127.0.0.1\n"
        "  gpu_ports: {{gpu0: 18081, gpu1: 18088}}\n".format(MOCK_BAT)
    )
    models = "models:\n"
    for name in ("alpha", "beta"):
        models += (
            f"  - id: {name}\n    name: {name}\n    path: '{work / (name + '.gguf')}'\n"
        )
    (cfg_dir / "models-config.yaml").write_text(models)
    (cfg_dir / "auth-config.yaml").write_text("authentication:\n  users: []\n")


def timeline(lifecycle, db_factory, crud, t0, wid) -> str:
    with db_factory() as db:
        w = crud.get_window(db, wid)
        status = w.status
    loaded = sorted(lifecycle.gpu_instances) or "-"
    return f"[{time.time() - t0:5.1f}s] window={status:<8} loaded={loaded}"


def snap(Session, crud, wid) -> dict:
    with Session() as db:
        w = crud.get_window(db, wid)
        return {
            "status": w.status,
            "enabled": w.enabled,
            "failures": w.consecutive_failures,
            "error": w.last_error,
            "snapshot": w.active_snapshot,
        }


def audit_actions(Session, crud, wid) -> list:
    with Session() as db:
        logs = crud.get_audit_logs(db, limit=1000)
        return [a.action for a in logs if a.resource == str(wid)]


async def unload_all(lifecycle) -> None:
    for key in list(lifecycle.gpu_instances):
        await lifecycle.unload_model(key)


async def failure_scenarios(lifecycle, Session, crud, WindowScheduler, check) -> None:
    """Reload failure, 3-strike cancel, and cancel/delete around a sweep."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from llamacontroller.api.windows import delete_window

    # --- A. load failure on reload (one-shot) ---
    print("\n-- A. reload failure (MOCK_LLAMA_FAIL=1) --")
    await unload_all(lifecycle)
    await lifecycle.load_model("alpha", 0)
    now = datetime.now()
    with Session() as db:
        wid = crud.create_window(
            db, name="fail-reload", recurrence="none", weekday=None,
            start_time=None, end_time=None,
            start_at=now - timedelta(seconds=1), end_at=now + timedelta(seconds=3),
            enabled=True, status="pending", created_by="smoke",
        ).id
    sched = WindowScheduler(Session, lifecycle, poll_interval=1.0)
    await sched.tick()
    s = snap(Session, crud, wid)
    check(s["status"] == "active" and not lifecycle.gpu_instances, "A: shutdown fired, nothing loaded")
    os.environ["MOCK_LLAMA_FAIL"] = "1"
    await asyncio.sleep(3.5)
    await sched.tick()
    os.environ.pop("MOCK_LLAMA_FAIL", None)
    s = snap(Session, crud, wid)
    print(f"       {s}")
    check(not lifecycle.gpu_instances, "A: failed model is not loaded")
    check(s["status"] == "expired", "A: one-shot window still expires after failed reload")
    check(s["failures"] == 1 and bool(s["error"]), "A: failure counted and last_error recorded")
    check("window_reload" in audit_actions(Session, crud, wid), "A: reload audit entry written")

    # --- B. 3 consecutive failures cancel a recurring window ---
    print("\n-- B. 3 consecutive failed occurrences cancel a daily window --")
    # start tomorrow: occurrences that began before the window was created never fire
    base = datetime.now() + timedelta(days=1)
    clock = {"now": base.replace(hour=0, minute=0, second=0, microsecond=0)}
    sched = WindowScheduler(Session, lifecycle, clock=lambda: clock["now"], poll_interval=1.0)
    with Session() as db:
        wid = crud.create_window(
            db, name="daily-fail", recurrence="daily", weekday=None,
            start_time="01:00", end_time="02:00", start_at=None, end_at=None,
            enabled=True, status="pending", created_by="smoke",
        ).id
    for day in range(3):
        d = clock["now"].replace(hour=0)
        await unload_all(lifecycle)
        await lifecycle.load_model("alpha", 0)
        clock["now"] = d.replace(hour=1, minute=0, second=30)
        await sched.tick()
        check(snap(Session, crud, wid)["status"] == "active", f"B: day {day + 1} shutdown fired")
        os.environ["MOCK_LLAMA_FAIL"] = "1"
        clock["now"] = d.replace(hour=2, minute=0, second=30)
        await sched.tick()
        os.environ.pop("MOCK_LLAMA_FAIL", None)
        s = snap(Session, crud, wid)
        print(f"       day {day + 1}: status={s['status']} failures={s['failures']}")
        clock["now"] = d + timedelta(days=1)
    s = snap(Session, crud, wid)
    check(s["status"] == "cancelled" and s["failures"] == 3, "B: cancelled after 3 consecutive failures")
    check("window_failed" in audit_actions(Session, crud, wid), "B: window_failed audit entry written")
    before = len(audit_actions(Session, crud, wid))
    clock["now"] = clock["now"].replace(hour=1, minute=0, second=30)
    await sched.tick()
    check(len(audit_actions(Session, crud, wid)) == before, "B: cancelled window no longer fires")

    # --- C. cancel / delete around a sweep ---
    print("\n-- C. cancel/delete around a sweep --")
    req = SimpleNamespace(client=None)

    async def api_delete(wid):
        with Session() as db:
            try:
                return (await delete_window(req, wid, current_user=None, db=db)).success
            except HTTPException as exc:
                return exc.status_code

    # C1. active window cannot be cancelled
    await unload_all(lifecycle)
    await lifecycle.load_model("alpha", 0)
    now = datetime.now()
    with Session() as db:
        wid = crud.create_window(
            db, name="cancel-active", recurrence="none", weekday=None,
            start_time=None, end_time=None,
            start_at=now - timedelta(seconds=1), end_at=now + timedelta(seconds=4),
            enabled=True, status="pending", created_by="smoke",
        ).id
    sched = WindowScheduler(Session, lifecycle, poll_interval=1.0)
    await sched.tick()
    check(await api_delete(wid) == 409, "C1: DELETE on active window -> 409")
    await asyncio.sleep(4.5)
    await sched.tick()
    check(snap(Session, crud, wid)["status"] == "expired", "C1: active window still reloads/expires")
    check(await api_delete(wid) == 409, "C1: DELETE on expired window -> 409")
    check("alpha" in " ".join(lifecycle.gpu_instances), "C1: model reloaded")

    # C2. pending window cancelled before it is due never fires
    now = datetime.now()
    with Session() as db:
        wid = crud.create_window(
            db, name="cancel-pending", recurrence="none", weekday=None,
            start_time=None, end_time=None,
            start_at=now + timedelta(seconds=3), end_at=now + timedelta(seconds=6),
            enabled=True, status="pending", created_by="smoke",
        ).id
    check(await api_delete(wid) is True, "C2: DELETE on pending window succeeds")
    await asyncio.sleep(3.5)
    await sched.tick()
    check(snap(Session, crud, wid)["status"] == "cancelled" and bool(lifecycle.gpu_instances),
          "C2: cancelled window did not shut models down")

    # C3. cancel attempted WHILE the shutdown sweep is unloading
    now = datetime.now()
    with Session() as db:
        wid = crud.create_window(
            db, name="cancel-mid-sweep", recurrence="none", weekday=None,
            start_time=None, end_time=None,
            start_at=now - timedelta(seconds=1), end_at=now + timedelta(seconds=5),
            enabled=True, status="pending", created_by="smoke",
        ).id
    # slow the unload so the DELETE reliably lands mid-sweep
    real_unload = lifecycle.unload_model

    async def slow_unload(key, *a, **kw):
        await asyncio.sleep(1.5)
        return await real_unload(key, *a, **kw)

    lifecycle.unload_model = slow_unload
    sweep = asyncio.create_task(sched.tick())
    await asyncio.sleep(0.3)
    res = await api_delete(wid)  # the sweep has already claimed the window
    await sweep
    lifecycle.unload_model = real_unload
    s = snap(Session, crud, wid)
    print(f"       DELETE during sweep -> {res}; final {s['status']} enabled={s['enabled']}")
    check(res == 409, "C3: DELETE during sweep -> 409")
    check(s["status"] == "active" and s["enabled"], "C3: sweep completes, window stays reloadable")
    await asyncio.sleep(5.5)
    await sched.tick()
    s = snap(Session, crud, wid)
    check(s["status"] == "expired", f"C3: window reloads and expires (status: {s['status']})")
    check(bool(lifecycle.gpu_instances),
          f"C3: models restored (loaded: {sorted(lifecycle.gpu_instances)})")


async def main(load_s: int, unload_s: int) -> int:
    if not MOCK_BAT.exists():
        print(f"missing {MOCK_BAT}")
        return 2
    os.environ["MOCK_LLAMA_PYTHON"] = sys.executable
    os.environ["MOCK_LLAMA_LOAD_SECONDS"] = str(load_s)
    os.environ["MOCK_LLAMA_UNLOAD_SECONDS"] = str(unload_s)

    work = Path(tempfile.mkdtemp(prefix="mock_llama_"))
    os.chdir(work)  # relative paths (data/processes.json) stay in the temp dir
    (work / "data").mkdir()
    write_config(work / "config", work)

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from llamacontroller.core.config import ConfigManager
    from llamacontroller.core.lifecycle import ModelLifecycleManager
    from llamacontroller.core.scheduler import WindowScheduler
    from llamacontroller.db import crud
    from llamacontroller.db.base import Base

    cm = ConfigManager(str(work / "config"))
    cm.load_config()
    lifecycle = ModelLifecycleManager(cm)

    engine = create_engine(f"sqlite:///{work / 'smoke.db'}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    failures = []

    def check(cond: bool, msg: str) -> None:
        print(("[ok]   " if cond else "[FAIL] ") + msg)
        if not cond:
            failures.append(msg)

    try:
        # 1. Loading takes real time
        t = time.time()
        await lifecycle.load_model("alpha", 0)
        took = time.time() - t
        check(took >= load_s - 1, f"load took {took:.1f}s (>= ~{load_s}s simulated)")
        await lifecycle.load_model("beta", 1)
        check(len(lifecycle.gpu_instances) == 2, "two instances loaded")

        # 2. Unload then reload one model; port lingers for unload_s
        t = time.time()
        await lifecycle.unload_model("0:alpha")
        print(f"       unload call returned in {time.time() - t:.1f}s")
        check("0:alpha" not in lifecycle.gpu_instances, "alpha unloaded")
        await lifecycle.load_model("alpha", 0)
        check("0:alpha" in lifecycle.gpu_instances, "alpha reloaded after lingering unload")

        # 3. Scheduled window: shutdown now, reload ~15s later
        now = datetime.now()
        with Session() as db:
            row = crud.create_window(
                db,
                name="mock window",
                recurrence="none",
                weekday=None,
                start_time=None,
                end_time=None,
                start_at=now - timedelta(seconds=1),
                end_at=now + timedelta(seconds=15),
                enabled=True,
                status="pending",
                created_by="smoke",
            )
            wid = row.id

        scheduler = WindowScheduler(
            session_factory=Session, lifecycle_manager=lifecycle, poll_interval=1.0
        )
        task = asyncio.create_task(scheduler.run())
        t0 = time.time()
        seen = set()
        deadline = t0 + 15 + 2 * load_s + 2 * unload_s + 60
        last = None
        while time.time() < deadline:
            line = timeline(lifecycle, Session, crud, t0, wid)
            state = line.split("] ", 1)[1]
            if state != last:
                print(line)
                last = state
            with Session() as db:
                status = crud.get_window(db, wid).status
            seen.add(status)
            if status == "expired":
                break
            await asyncio.sleep(0.5)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        check("active" in seen, "window went active (models shut down)")
        check("expired" in seen, "one-shot window expired after reload")
        check(
            sorted(lifecycle.gpu_instances) == ["0:alpha", "1:beta"],
            f"snapshot models back on original GPUs: {sorted(lifecycle.gpu_instances)}",
        )

        await failure_scenarios(lifecycle, Session, crud, WindowScheduler, check)
    finally:
        os.environ.pop("MOCK_LLAMA_FAIL", None)
        for key in list(lifecycle.gpu_instances):
            try:
                await lifecycle.unload_model(key)
            except Exception as e:  # best-effort cleanup
                print(f"cleanup {key}: {e}")

    print("\n=== PASSED ===" if not failures else f"\n=== FAILED ({len(failures)}) ===")
    return 1 if failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--load", type=int, default=6, help="simulated load seconds")
    ap.add_argument("--unload", type=int, default=3, help="simulated unload seconds")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.load, a.unload)))
