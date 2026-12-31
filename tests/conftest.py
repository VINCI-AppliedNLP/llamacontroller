"""
Shared pytest fixtures for the scheduled-window unit/integration tests.

The package is imported from ``src/`` on purpose (see AGENTS.md): the editable
install in the win_webdev env is unreliable, so the path is inserted here.
"""
import contextlib
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from types import SimpleNamespace  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

# Must happen before the app is imported: never bind the real data/ database,
# and never attach log handlers that write into the real logs/ directory.
os.environ["DATABASE_URL"] = "sqlite://"

import llamacontroller.utils.logging as _app_logging  # noqa: E402

_app_logging.setup_logging = lambda *args, **kwargs: None

import llamacontroller.api.dependencies as _deps  # noqa: E402
import llamacontroller.main as main_module  # noqa: E402
from llamacontroller.api.dependencies import get_db  # noqa: E402
from llamacontroller.auth.dependencies import get_current_user  # noqa: E402
from llamacontroller.db import crud  # noqa: E402
from llamacontroller.db.base import Base  # noqa: E402


class _NoopScheduler:
    """Stand-in for the lifespan-startup scheduler in tests.

    The real scheduler (and its background task) must never tick against the
    real data/llamacontroller.db or the real lifecycle manager during tests.
    """

    async def run(self):  # immediate no-op; the lifespan task finishes right away
        return

    def stop(self):
        pass


def _stub_lifespan(monkeypatch):
    """Make the app lifespan hermetic: no real config load, no scheduler task,
    no user-sync writes to the real database."""
    monkeypatch.setattr(main_module, "initialize_managers", lambda config_dir="./config": None)
    monkeypatch.setattr(main_module, "start_window_scheduler", lambda: _NoopScheduler())
    monkeypatch.setattr(main_module, "stop_window_scheduler", lambda: None)
    monkeypatch.setattr(_deps, "get_config_manager", lambda: SimpleNamespace(auth=SimpleNamespace()))
    monkeypatch.setattr(crud, "sync_users_from_config",
                        lambda db, auth: {"created": 0, "existing": 0, "total": 0})


# ---------------------------------------------------------------------------
# Throwaway configuration (the real config/*.yaml is machine-specific)
# ---------------------------------------------------------------------------

@pytest.fixture
def config_dir(tmp_path):
    """A complete, valid config directory backed by placeholder files."""
    executable = tmp_path / "llama-server.exe"
    executable.write_bytes(b"")

    def model(model_id, name, parameter_count):
        path = tmp_path / f"{model_id}.gguf"
        path.write_bytes(b"")
        return {
            "id": model_id,
            "name": name,
            "path": str(path),
            "parameters": {"cli_params": {"c": 4096}},
            "metadata": {"parameter_count": parameter_count},
        }

    files = {
        "llamacpp-config.yaml": {"llama_cpp": {
            "executable_path": str(executable),
            "default_host": "127.0.0.1",
            "default_port": 8080,
            "log_level": "info",
            "restart_on_crash": True,
        }},
        "models-config.yaml": {"models": [
            model("phi-4-reasoning", "Phi-4 Reasoning Plus", "14B"),
            model("qwen3-coder-30b", "Qwen3 Coder 30B", "30B"),
        ]},
        "auth-config.yaml": {"authentication": {
            "session_timeout": 3600,
            "max_login_attempts": 5,
            "users": [{"username": "admin", "password": "admin123", "role": "admin"}],
        }},
    }
    directory = tmp_path / "config"
    directory.mkdir()
    for filename, content in files.items():
        (directory / filename).write_text(yaml.safe_dump(content), encoding="utf-8")
    return str(directory)


# ---------------------------------------------------------------------------
# In-memory SQLite
# ---------------------------------------------------------------------------

@pytest.fixture
def db_engine():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(db_engine):
    Session = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def session_factory(db_engine):
    Session = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)
    return Session


# ---------------------------------------------------------------------------
# Fake lifecycle manager
# ---------------------------------------------------------------------------

class FakeLifecycleManager:
    """In-memory stand-in for ModelLifecycleManager.

    Mimics the public surface used by the scheduler:
      * ``gpu_instances`` — dict keyed by ``"<gpu_id>:<model_id>"``
      * ``async load_model(model_id, gpu_id)``
      * ``async unload_model(instance_key)``
    """

    def __init__(self):
        self._gpu_instances = {}
        self.fail_loads = set()    # keys ("gpu:model") that raise on load
        self.fail_unloads = set()  # keys that raise on unload
        self.load_calls = []       # list of (model_id, gpu_id)
        self.unload_calls = []     # list of instance keys

    @property
    def gpu_instances(self):
        return dict(self._gpu_instances)

    def add_loaded(self, gpu_id, model_id):
        key = f"{gpu_id}:{model_id}"
        self._gpu_instances[key] = True
        return key

    async def load_model(self, model_id, gpu_id="0"):
        key = f"{gpu_id}:{model_id}"
        self.load_calls.append((model_id, gpu_id))
        if key in self.fail_loads:
            raise RuntimeError(f"load failed: {key}")
        if key in self._gpu_instances:
            raise RuntimeError(f"already loaded: {key}")
        self._gpu_instances[key] = True
        return {"success": True, "model_id": model_id}

    async def unload_model(self, instance_key):
        self.unload_calls.append(instance_key)
        if instance_key in self.fail_unloads:
            raise RuntimeError(f"unload failed: {instance_key}")
        self._gpu_instances.pop(instance_key, None)
        return {"success": True, "message": "unloaded"}


@pytest.fixture
def fake_lifecycle():
    return FakeLifecycleManager()


# ---------------------------------------------------------------------------
# Frozen clock
# ---------------------------------------------------------------------------

class FrozenClock:
    """A controllable clock with the ``datetime.now()`` calling convention."""

    def __init__(self, start: datetime):
        self.now_dt = start

    def __call__(self) -> datetime:
        return self.now_dt

    def set(self, dt: datetime):
        self.now_dt = dt

    def advance(self, **kwargs):
        self.now_dt = self.now_dt + timedelta(**kwargs)


@pytest.fixture
def frozen_clock():
    return FrozenClock(datetime(2026, 12, 16, 10, 0, 0))


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

@pytest.fixture
def admin_user(db_session):
    return crud.create_user(db_session, "admin-test", "x", role="admin")


@pytest.fixture
def root_user(db_session):
    return crud.create_user(db_session, "root-test", "x", role="root")


@pytest.fixture
def non_admin_user(db_session):
    return crud.create_user(db_session, "user-test", "x", role="user")


# ---------------------------------------------------------------------------
# API client factory
# ---------------------------------------------------------------------------

@pytest.fixture
def api_client(db_session, monkeypatch):
    """Context-manager factory: TestClient with get_db + get_current_user overridden."""

    @contextlib.contextmanager
    def _make(user):
        _stub_lifespan(monkeypatch)

        async def fake_get_current_user():
            if user is None:
                raise HTTPException(status_code=401, detail="Authentication required")
            return user

        def fake_get_db():
            yield db_session

        main_module.app.dependency_overrides[get_db] = fake_get_db
        main_module.app.dependency_overrides[get_current_user] = fake_get_current_user
        try:
            with TestClient(main_module.app) as client:
                yield client
        finally:
            main_module.app.dependency_overrides.clear()

    return _make


# ---------------------------------------------------------------------------
# Web client factory (web routes use get_current_user_from_session)
# ---------------------------------------------------------------------------

@pytest.fixture
def web_client(db_session, monkeypatch):
    """Context-manager factory for the web routes."""
    from llamacontroller.auth.dependencies import get_current_user_from_session
    from llamacontroller.web import routes as web_routes

    @contextlib.contextmanager
    def _make(user):
        _stub_lifespan(monkeypatch)

        def fake_get_session_user():
            if user is None:
                raise HTTPException(status_code=401, detail="Authentication required")
            return user

        def fake_get_db():
            yield db_session

        main_module.app.dependency_overrides[web_routes.get_db] = fake_get_db
        main_module.app.dependency_overrides[get_current_user_from_session] = fake_get_session_user
        try:
            with TestClient(main_module.app) as client:
                yield client
        finally:
            main_module.app.dependency_overrides.clear()

    return _make
