"""Loading is refused, and the dashboard says so, while a shutdown window is active."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from llamacontroller import main as main_module
from llamacontroller.api.dependencies import get_lifecycle_manager
from llamacontroller.core.scheduler import get_active_blackout
from llamacontroller.db import crud


class _FakeDashboardLifecycle:
    config_manager = SimpleNamespace(models=SimpleNamespace(models=[]))

    async def get_status(self):
        return {}

    async def get_all_gpu_statuses(self):
        return {}

    async def detect_gpu_hardware(self):
        return SimpleNamespace(gpu_count=0, gpus=[])

    def get_model_memory_estimates(self):
        return {}


def _window(db, status="active", **kwargs):
    window = crud.create_window(db, name="maintenance", **kwargs)
    crud.update_window_state(
        db, window, status=status,
        last_start_date=kwargs.get("last_start_date", date(2026, 12, 16)),
    )
    return window


def test_blackout_spans_overnight_occurrence(db_session):
    _window(db_session, recurrence="daily", start_time="22:00", end_time="06:00")

    blackout = get_active_blackout(db_session, datetime(2026, 12, 17, 5, 0))

    assert blackout["start"] == datetime(2026, 12, 16, 22, 0)
    assert blackout["end"] == datetime(2026, 12, 17, 6, 0)
    assert blackout["seconds_remaining"] == 3600
    assert blackout["restoring"] is False
    # past the end but not yet reloaded: still blocked
    late = get_active_blackout(db_session, datetime(2026, 12, 17, 6, 1))
    assert late["restoring"] is True and late["seconds_remaining"] == 0


def test_pending_window_does_not_block(db_session):
    _window(db_session, status="pending", recurrence="daily",
            start_time="22:00", end_time="06:00")

    assert get_active_blackout(db_session, datetime(2026, 12, 16, 23, 0)) is None


def _active_one_shot(db):
    now = datetime.now()
    _window(db, recurrence="none",
            start_at=now - timedelta(minutes=5), end_at=now + timedelta(hours=1))


def test_api_load_and_switch_rejected(api_client, admin_user, db_session, fake_lifecycle):
    _active_one_shot(db_session)
    with api_client(admin_user) as client:
        main_module.app.dependency_overrides[get_lifecycle_manager] = lambda: fake_lifecycle
        for path in ("/api/v1/models/load", "/api/v1/models/switch"):
            resp = client.post(path, json={"model_id": "m", "gpu_id": "0"})
            assert resp.status_code == 409
            assert "maintenance" in resp.json()["detail"]
    assert fake_lifecycle.load_calls == []


def test_dashboard_shows_banner_and_refuses_load(web_client, non_admin_user, db_session):
    _active_one_shot(db_session)
    with web_client(non_admin_user) as client:
        main_module.app.dependency_overrides[get_lifecycle_manager] = _FakeDashboardLifecycle
        resp = client.post("/dashboard/load-model",
                           data={"selected_model": "m", "gpu_id": "0"})
    assert "model loading is disabled" in resp.text
    assert "data-blackout-seconds=" in resp.text
    assert "Failed to load model: Model loading is disabled" in resp.text
    assert "Cancel the window" not in resp.text  # admin-only hint
