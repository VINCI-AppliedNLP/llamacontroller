"""Unit tests for the /windows web page and dashboard widget (admin-only)."""
from datetime import datetime, timedelta
from types import SimpleNamespace

from llamacontroller import main as main_module
from llamacontroller.api.dependencies import get_lifecycle_manager
from llamacontroller.db import crud


class _FakeDashboardLifecycle:
    """Minimal stand-in for ModelLifecycleManager used by the dashboard route."""

    def __init__(self):
        self.config_manager = SimpleNamespace(models=SimpleNamespace(models=[]))
        self._gpu_instances = {}

    async def get_status(self):
        return {}

    async def get_all_gpu_statuses(self):
        return {}

    async def detect_gpu_hardware(self):
        return SimpleNamespace(gpu_count=0, gpus=[])

    def get_model_memory_estimates(self):
        return {}


# 401: unauthenticated
def test_windows_page_unauthenticated(web_client):
    with web_client(None) as client:
        resp = client.get("/windows")
        assert resp.status_code == 401


# 403: non-admin
def test_windows_page_non_admin(web_client, non_admin_user):
    with web_client(non_admin_user) as client:
        resp = client.get("/windows")
        assert resp.status_code == 403


def test_windows_page_admin(web_client, admin_user):
    with web_client(admin_user) as client:
        resp = client.get("/windows")
        assert resp.status_code == 200
        assert "Scheduled Shutdown Windows" in resp.text
        assert "Pending (" in resp.text
        assert "href=\"/windows\"" in resp.text  # admin nav link
        assert "hx-swap-oob" not in resp.text  # would duplicate the header ids


def test_windows_nav_link_non_admin(web_client, non_admin_user):
    with web_client(non_admin_user) as client:
        resp = client.get("/windows")
        assert resp.status_code == 403


# Create a recurring window via the form
def test_create_daily_window_via_form(web_client, admin_user, db_session):
    with web_client(admin_user) as client:
        resp = client.post("/windows", data={
            "name": "quiet hours",
            "recurrence": "daily",
            "start_time": "18:00",
            "end_time": "20:00",
        })
        assert resp.status_code == 200
        assert "created" in resp.text.lower()
        assert "quiet hours" in resp.text
        assert 'id="count-pending" hx-swap-oob="true" class="text-2xl font-bold text-gray-900">1<' in resp.text
        db_session.expire_all()
        assert len(crud.list_windows(db_session)) == 1
        assert crud.list_windows(db_session)[0].status == "pending"


# One-shot creation via the form
def test_create_one_shot_window_via_form(web_client, admin_user, db_session):
    start = datetime.now() + timedelta(days=1)
    end = datetime.now() + timedelta(days=2)

    def _dt_local(dt):
        return dt.strftime("%Y-%m-%dT%H:%M")

    with web_client(admin_user) as client:
        resp = client.post("/windows", data={
            "name": "one-shot test",
            "recurrence": "none",
            "start_at": _dt_local(start),
            "end_at": _dt_local(end),
        })
        assert resp.status_code == 200
        assert "created" in resp.text.lower()
        db_session.expire_all()
        assert len(crud.list_windows(db_session)) == 1


# Invalid form (same start/end time) -> error message in the partial
def test_create_invalid_window_shows_error(web_client, admin_user):
    with web_client(admin_user) as client:
        resp = client.post("/windows", data={
            "recurrence": "daily",
            "start_time": "18:00",
            "end_time": "18:00",
        })
        assert resp.status_code == 200
        assert "differ" in resp.text.lower()


# Duplicate creation -> error message
def test_create_duplicate_window_shows_error(web_client, admin_user):
    with web_client(admin_user) as client:
        data = {"recurrence": "daily", "start_time": "18:00", "end_time": "20:00"}
        assert "created" in client.post("/windows", data=data).text.lower()
        resp = client.post("/windows", data=data)
        assert resp.status_code == 200
        assert "already exists" in resp.text.lower()


# Cancel via HTMX
def test_cancel_window_via_htmx(web_client, admin_user, db_session):
    with web_client(admin_user) as client:
        resp = client.post("/windows", data={
            "recurrence": "daily", "start_time": "18:00", "end_time": "20:00",
        })
        assert resp.status_code == 200
        db_session.expire_all()
        row = crud.list_windows(db_session)[0]
        resp = client.delete(f"/windows/{row.id}")
        assert resp.status_code == 200
        assert "cancelled" in resp.text.lower()
        db_session.expire_all()
        assert crud.get_window(db_session, row.id).status == "cancelled"


def test_cancel_unknown_window_shows_error(web_client, admin_user):
    with web_client(admin_user) as client:
        resp = client.delete("/windows/999")
        assert resp.status_code == 200
        assert "not found" in resp.text.lower()


def test_cancel_cancelled_window_shows_error(web_client, admin_user, db_session):
    with web_client(admin_user) as client:
        resp = client.post("/windows", data={"recurrence": "daily", "start_time": "18:00", "end_time": "20:00"})
        db_session.expire_all()
        row = crud.list_windows(db_session)[0]
        client.delete(f"/windows/{row.id}")
        resp = client.delete(f"/windows/{row.id}")
        assert resp.status_code == 200
        assert "cannot be cancelled" in resp.text.lower()


# Dashboard widget: admin sees it, non-admin doesn't
def test_dashboard_widget_admin(web_client, admin_user, db_session):
    crud.create_window(
        db_session, name="quiet hours", recurrence="daily",
        weekday=None, start_time="18:00", end_time="20:00",
        start_at=None, end_at=None, enabled=True, status="pending",
        created_by="admin-test",
    )
    with web_client(admin_user) as client:
        fake = _FakeDashboardLifecycle()
        main_module.app.dependency_overrides[get_lifecycle_manager] = lambda: fake
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "Upcoming Windows" in resp.text


def test_dashboard_widget_non_admin(web_client, non_admin_user, db_session):
    crud.create_window(
        db_session, name="quiet hours", recurrence="daily",
        weekday=None, start_time="18:00", end_time="20:00",
        start_at=None, end_at=None, enabled=True, status="pending",
        created_by="admin-test",
    )
    with web_client(non_admin_user) as client:
        fake = _FakeDashboardLifecycle()
        main_module.app.dependency_overrides[get_lifecycle_manager] = lambda: fake
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "Upcoming Windows" not in resp.text
