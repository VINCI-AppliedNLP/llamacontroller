"""Unit tests for the /windows web page (root configures) and dashboard widget."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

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


# unauthenticated: redirected to the login page (like the other web pages)
def test_windows_page_unauthenticated(web_client):
    with web_client(None) as client:
        resp = client.get("/windows", follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"].startswith("/login")


@pytest.mark.parametrize("user_fixture", ["non_admin_user", "admin_user"])
def test_windows_page_non_root_sees_only_live_schedules(
        request, web_client, db_session, user_fixture):
    _daily_row(db_session, name="live-pending")
    _daily_row(db_session, name="live-active", status="active",
               last_start_date=datetime.now().date())
    _daily_row(db_session, name="hidden-disabled", enabled=False)
    _daily_row(db_session, name="hidden-cancelled", status="cancelled", enabled=False)
    _daily_row(db_session, name="hidden-expired", status="expired")
    crud.create_window(
        db_session, name="hidden-missed", recurrence="none", created_by="admin",
        start_at=datetime.now() - timedelta(hours=2), end_at=datetime.now() - timedelta(hours=1),
    )
    with web_client(request.getfixturevalue(user_fixture)) as client:
        resp = client.get("/windows")
        assert resp.status_code == 200
        assert "live-pending" in resp.text and "live-active" in resp.text
        assert "hidden-" not in resp.text
        assert "href=\"/windows\"" in resp.text
        for control in ("hx-post", "hx-delete", "window-create-form"):
            assert control not in resp.text


def test_windows_page_admin(web_client, root_user):
    with web_client(root_user) as client:
        resp = client.get("/windows")
        assert resp.status_code == 200
        assert "Schedule Shutdown Period" in resp.text
        assert "Pending (" in resp.text
        assert "href=\"/windows\"" in resp.text  # admin nav link
        assert "hx-swap-oob" not in resp.text  # would duplicate the header ids


# Create a recurring window via the form
def test_create_daily_window_via_form(web_client, root_user, db_session):
    with web_client(root_user) as client:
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
def test_create_one_shot_window_via_form(web_client, root_user, db_session):
    start = datetime.now() + timedelta(days=1)
    end = datetime.now() + timedelta(days=2)

    def _dt_local(dt):
        return dt.strftime("%Y-%m-%dT%H:%M")

    with web_client(root_user) as client:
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
def test_create_invalid_window_shows_error(web_client, root_user):
    with web_client(root_user) as client:
        resp = client.post("/windows", data={
            "recurrence": "daily",
            "start_time": "18:00",
            "end_time": "18:00",
        })
        assert resp.status_code == 200
        assert "differ" in resp.text.lower()


# Duplicate creation -> error message
def test_create_duplicate_window_shows_error(web_client, root_user):
    with web_client(root_user) as client:
        data = {"recurrence": "daily", "start_time": "18:00", "end_time": "20:00"}
        assert "created" in client.post("/windows", data=data).text.lower()
        resp = client.post("/windows", data=data)
        assert resp.status_code == 200
        assert "already exists" in resp.text.lower()


# Cancel via HTMX
def test_cancel_window_via_htmx(web_client, root_user, db_session):
    with web_client(root_user) as client:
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


def test_cancel_unknown_window_shows_error(web_client, root_user):
    with web_client(root_user) as client:
        resp = client.delete("/windows/999")
        assert resp.status_code == 200
        assert "not found" in resp.text.lower()


def test_cancel_cancelled_window_shows_error(web_client, root_user, db_session):
    with web_client(root_user) as client:
        resp = client.post("/windows", data={"recurrence": "daily", "start_time": "18:00", "end_time": "20:00"})
        db_session.expire_all()
        row = crud.list_windows(db_session)[0]
        client.delete(f"/windows/{row.id}")
        resp = client.delete(f"/windows/{row.id}")
        assert resp.status_code == 200
        assert "cannot be cancelled" in resp.text.lower()


def _daily_row(db_session, **kw):
    fields = dict(name="quiet", recurrence="daily", start_time="18:00",
                  end_time="20:00", created_by="admin")
    fields.update(kw)
    last_start_date = fields.pop("last_start_date", None)
    row = crud.create_window(db_session, **fields)
    if last_start_date is not None:
        crud.update_window_state(db_session, row, last_start_date=last_start_date)
    return row


def test_toggle_window_via_htmx(web_client, root_user, db_session):
    row = _daily_row(db_session)
    with web_client(root_user) as client:
        resp = client.post(f"/windows/{row.id}/toggle")
        assert resp.status_code == 200 and "disabled" in resp.text.lower()
        db_session.expire_all()
        assert crud.get_window(db_session, row.id).enabled is False
        client.post(f"/windows/{row.id}/toggle")
        db_session.expire_all()
        assert crud.get_window(db_session, row.id).enabled is True


def test_toggle_active_window_refused(web_client, root_user, db_session):
    row = _daily_row(db_session, status="active")
    with web_client(root_user) as client:
        resp = client.post(f"/windows/{row.id}/toggle")
        assert "cannot be toggled" in resp.text.lower()
        db_session.expire_all()
        assert crud.get_window(db_session, row.id).enabled is True


def test_reenable_passed_one_shot_shows_error(web_client, root_user, db_session):
    row = crud.create_window(
        db_session, name="o", recurrence="none", enabled=False, created_by="admin",
        start_at=datetime.now() - timedelta(hours=1), end_at=datetime.now() + timedelta(hours=1),
    )
    with web_client(root_user) as client:
        resp = client.post(f"/windows/{row.id}/toggle")
        assert "cannot be re-enabled" in resp.text
        db_session.expire_all()
        assert crud.get_window(db_session, row.id).enabled is False


def test_purge_window_via_htmx(web_client, root_user, db_session):
    cancelled = _daily_row(db_session, status="cancelled", enabled=False)
    active = _daily_row(db_session, name="act", status="active")
    with web_client(root_user) as client:
        resp = client.delete(f"/windows/{cancelled.id}/purge")
        assert resp.status_code == 200 and "deleted" in resp.text.lower()
        db_session.expire_all()
        assert crud.get_window(db_session, cancelled.id) is None
        resp = client.delete(f"/windows/{active.id}/purge")
        assert "cancel it before deleting" in resp.text
        db_session.expire_all()
        assert crud.get_window(db_session, active.id) is not None


def test_configure_non_root_forbidden(web_client, admin_user):
    with web_client(admin_user) as client:
        data = {"recurrence": "daily", "start_time": "18:00", "end_time": "20:00"}
        assert client.post("/windows", data=data).status_code == 403
        assert client.delete("/windows/1").status_code == 403
        assert client.post("/windows/1/toggle").status_code == 403
        assert client.delete("/windows/1/purge").status_code == 403


def test_cancel_active_window_via_htmx(web_client, root_user, db_session,
                                       session_factory, fake_lifecycle, monkeypatch):
    from llamacontroller.core.scheduler import WindowScheduler
    from llamacontroller.models.schedule import serialize_snapshot

    sched = WindowScheduler(session_factory, fake_lifecycle)
    monkeypatch.setattr("llamacontroller.web.routes.get_window_scheduler", lambda: sched)
    fake_lifecycle.fail_loads.add("0:qwen")
    row = _daily_row(db_session, status="active")
    crud.update_window_state(db_session, row, active_snapshot=serialize_snapshot([
        {"gpu_id": "0", "model_id": "llama-3"}, {"gpu_id": "0", "model_id": "qwen"}]))
    with web_client(root_user) as client:
        resp = client.delete(f"/windows/{row.id}")
        assert resp.status_code == 200
        assert "failed to reload" in resp.text and "qwen" in resp.text
        assert fake_lifecycle.load_calls == [("llama-3", "0"), ("qwen", "0")]
        db_session.expire_all()
        got = crud.get_window(db_session, row.id)
        assert got.status == "cancelled" and "qwen" in got.last_error


# Dashboard widget: admin sees it, non-admin doesn't
def test_dashboard_widget_admin(web_client, root_user, db_session):
    crud.create_window(
        db_session, name="quiet hours", recurrence="daily",
        weekday=None, start_time="18:00", end_time="20:00",
        start_at=None, end_at=None, enabled=True, status="pending",
        created_by="admin-test",
    )
    with web_client(root_user) as client:
        fake = _FakeDashboardLifecycle()
        main_module.app.dependency_overrides[get_lifecycle_manager] = lambda: fake
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "Next Scheduled Shutdown" in resp.text
        assert "data-shutdown-seconds" in resp.text


def test_dashboard_next_shutdown_non_root(web_client, non_admin_user, db_session):
    now = datetime.now()
    for name, hours, enabled in (("disabled-one", 1, False), ("soonest", 2, True),
                                 ("later-one", 3, True)):
        crud.create_window(
            db_session, name=name, recurrence="none", enabled=enabled, created_by="admin",
            start_at=now + timedelta(hours=hours), end_at=now + timedelta(hours=hours + 1),
        )
    with web_client(non_admin_user) as client:
        fake = _FakeDashboardLifecycle()
        main_module.app.dependency_overrides[get_lifecycle_manager] = lambda: fake
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "soonest" in resp.text
        assert "later-one" not in resp.text and "disabled-one" not in resp.text
        seconds = int(resp.text.split('data-shutdown-seconds="')[1].split('"')[0])
        assert 7100 < seconds <= 7200


def test_dashboard_next_shutdown_includes_active_recurring(web_client, non_admin_user, db_session):
    _daily_row(db_session, name="running", status="active", last_start_date=datetime.now().date())
    with web_client(non_admin_user) as client:
        fake = _FakeDashboardLifecycle()
        main_module.app.dependency_overrides[get_lifecycle_manager] = lambda: fake
        resp = client.get("/dashboard")
        assert "data-shutdown-seconds" in resp.text
