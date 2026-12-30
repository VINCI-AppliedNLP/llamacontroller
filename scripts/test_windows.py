"""
Manual smoke test for the scheduled-shutdown-window feature.

Read-only: does NOT load/unload any real model and does NOT write to the
real data/llamacontroller.db. It only verifies the real wiring:
  1. Config loads and the lifecycle manager constructs.
  2. The window scheduler constructs against a throwaway SQLite DB.
  3. The occurrence math finds a due one-shot window.

Run:
    & "D:\\conda_envs_jianlins\\win_webdev\\python.exe" scripts/test_windows.py
"""
import sys
import asyncio
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from llamacontroller.core import lifecycle as lifecycle_module
from llamacontroller.core.config import ConfigManager
from llamacontroller.core.lifecycle import ModelLifecycleManager
from llamacontroller.core.process_registry import ProcessRegistry
from llamacontroller.core.scheduler import WindowScheduler, find_due_occurrence
from llamacontroller.db.base import Base
from llamacontroller.db import crud


async def main():
    print("\n=== Scheduled Shutdown Window - Smoke Test ===\n")

    # 1. Real config + lifecycle manager (no processes are spawned). The manager
    # rewrites its process registry on construction, so give it a throwaway one.
    tmpdir = tempfile.mkdtemp()
    lifecycle_module.ProcessRegistry = lambda: ProcessRegistry(Path(tmpdir) / "processes.json")
    config_manager = ConfigManager()
    config_manager.load_config()
    lifecycle = ModelLifecycleManager(config_manager)
    print("[ok] Config loaded and lifecycle manager constructed")

    # 2. Throwaway SQLite DB (never touches data/llamacontroller.db)
    db_path = Path(tmpdir) / "smoke.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    print("[ok] Throwaway SQLite DB created")

    # 3. Window scheduler constructs against the throwaway DB
    scheduler = WindowScheduler(session_factory=Session, lifecycle_manager=lifecycle)
    assert scheduler.lifecycle is lifecycle
    assert scheduler.poll_interval == 5.0
    print("[ok] WindowScheduler constructed")

    # 4. Occurrence math: a one-shot whose start has already passed is due
    now = datetime.now()
    fields = {
        "recurrence": "none",
        "weekday": None,
        "start_time": None,
        "end_time": None,
        "start_at": now - timedelta(minutes=5),
        "end_at": now + timedelta(minutes=30),
    }
    due = find_due_occurrence(fields, now, now - timedelta(hours=1), None)
    assert due is not None, "one-shot with past start should be due"
    print(f"[ok] Occurrence math found due one-shot occurrence: {due}")

    # 5. CRUD round-trip on the throwaway DB
    with Session() as db:
        row = crud.create_window(
            db,
            name="smoke test",
            recurrence="daily",
            weekday=None,
            start_time="18:00",
            end_time="20:00",
            start_at=None,
            end_at=None,
            enabled=True,
            status="pending",
            created_by="smoke",
        )
        fetched = crud.get_window(db, row.id)
        assert fetched is not None and fetched.status == "pending"
        assert len(crud.list_windows(db, status="pending")) == 1
    print("[ok] Window CRUD round-trip succeeded")

    print("\n=== SMOKE TEST PASSED ===\n")
    print("Note: this script deliberately does NOT tick the scheduler or touch")
    print("real models - shutdown/reload behavior is covered by pytest.")


if __name__ == "__main__":
    asyncio.run(main())
