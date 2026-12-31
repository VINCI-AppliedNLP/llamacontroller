"""Unit tests for the /api/v1/windows endpoints (admin-only)."""
from datetime import datetime, timedelta


def _create_daily(client):
    return client.post("/api/v1/windows", json={
        "name": "quiet hours",
        "recurrence": "daily",
        "start_time": "18:00",
        "end_time": "20:00",
    })


def _create_one_shot(client):
    return client.post("/api/v1/windows", json={
        "name": "one-shot",
        "recurrence": "none",
        "start_at": (datetime.now() + timedelta(days=1)).isoformat(),
        "end_at": (datetime.now() + timedelta(days=2)).isoformat(),
    })


# 401: unauthenticated
def test_list_unauthenticated(api_client):
    with api_client(None) as client:
        resp = client.get("/api/v1/windows")
        assert resp.status_code == 401


# 403: non-admin
def test_list_non_admin(api_client, non_admin_user):
    with api_client(non_admin_user) as client:
        resp = client.get("/api/v1/windows")
        assert resp.status_code == 403


def test_create_non_admin(api_client, non_admin_user):
    with api_client(non_admin_user) as client:
        resp = _create_daily(client)
        assert resp.status_code == 403


def test_admin_cannot_manage_windows(api_client, admin_user):
    with api_client(admin_user) as client:
        assert client.get("/api/v1/windows").status_code == 403
        assert _create_daily(client).status_code == 403


# 201: admin creates recurring window
def test_create_daily_window(api_client, root_user):
    with api_client(root_user) as client:
        resp = _create_daily(client)
        assert resp.status_code == 201
        body = resp.json()
        assert body["name"] == "quiet hours"
        assert body["recurrence"] == "daily"
        assert body["status"] == "pending"
        assert body["enabled"] is True
        assert body["id"] is not None
        assert body["next_fire_at"] is not None


def test_create_one_shot_window(api_client, root_user):
    with api_client(root_user) as client:
        resp = _create_one_shot(client)
        assert resp.status_code == 201
        body = resp.json()
        assert body["recurrence"] == "none"
        assert body["next_fire_at"] is not None


# 400: domain validation (one-shot not in the future)
def test_create_one_shot_past(api_client, root_user):
    with api_client(root_user) as client:
        resp = client.post("/api/v1/windows", json={
            "recurrence": "none",
            "start_at": (datetime.now() - timedelta(days=1)).isoformat(),
            "end_at": (datetime.now() + timedelta(days=1)).isoformat(),
        })
        assert resp.status_code == 400


def test_create_one_shot_timezone_aware_rejected(api_client, root_user):
    with api_client(root_user) as client:
        resp = client.post("/api/v1/windows", json={
            "recurrence": "none",
            "start_at": "2027-01-01T10:00:00Z",
            "end_at": "2027-01-01T11:00:00Z",
        })
        assert resp.status_code == 422


# 422: recurring with same start/end
def test_create_recurring_same_time(api_client, root_user):
    with api_client(root_user) as client:
        resp = client.post("/api/v1/windows", json={
            "recurrence": "daily",
            "start_time": "18:00",
            "end_time": "18:00",
        })
        assert resp.status_code == 422


# 422: malformed body (missing required fields)
def test_create_malformed(api_client, root_user):
    with api_client(root_user) as client:
        resp = client.post("/api/v1/windows", json={"name": "no recurrence"})
        assert resp.status_code == 422


# 409: duplicate
def test_create_duplicate(api_client, root_user):
    with api_client(root_user) as client:
        assert _create_daily(client).status_code == 201
        resp = _create_daily(client)
        assert resp.status_code == 409


# 404: unknown id
def test_get_unknown_window(api_client, root_user):
    with api_client(root_user) as client:
        resp = client.get("/api/v1/windows/999")
        assert resp.status_code == 404


def test_get_window_by_id(api_client, root_user):
    with api_client(root_user) as client:
        created = _create_daily(client).json()
        resp = client.get(f"/api/v1/windows/{created['id']}")
        assert resp.status_code == 200
        assert resp.json()["id"] == created["id"]


# 200: list (filters: status, enabled)
def test_list_windows_filters(api_client, root_user):
    with api_client(root_user) as client:
        _create_daily(client)
        resp = client.get("/api/v1/windows?status=pending")
        assert resp.status_code == 200
        assert len(resp.json()["windows"]) == 1
        resp = client.get("/api/v1/windows?status=cancelled")
        assert resp.json()["windows"] == []


# DELETE: cancel (pending) -> 200, window marked cancelled
def test_delete_pending_window_cancels(api_client, root_user):
    with api_client(root_user) as client:
        created = _create_daily(client).json()
        resp = client.delete(f"/api/v1/windows/{created['id']}")
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        resp = client.get(f"/api/v1/windows/{created['id']}")
        assert resp.json()["status"] == "cancelled"


def test_delete_unknown_window(api_client, root_user):
    with api_client(root_user) as client:
        resp = client.delete("/api/v1/windows/999")
        assert resp.status_code == 404


# cancelled window cannot be cancelled again (409)
def test_delete_cancelled_window_conflict(api_client, root_user):
    with api_client(root_user) as client:
        created = _create_daily(client).json()
        resp = client.delete(f"/api/v1/windows/{created['id']}")
        assert resp.status_code == 200
        resp2 = client.delete(f"/api/v1/windows/{created['id']}")
        assert resp2.status_code == 409


# PATCH: toggle enabled (pending)
def test_patch_toggle_enabled(api_client, root_user):
    with api_client(root_user) as client:
        created = _create_daily(client).json()
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={"enabled": False})
        assert resp.status_code == 200
        assert resp.json()["enabled"] is False
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={"enabled": True})
        assert resp.json()["enabled"] is True


def test_patch_disabled_window_conflict(api_client, root_user):
    # toggle a cancelled window -> 409
    with api_client(root_user) as client:
        created = _create_daily(client).json()
        client.delete(f"/api/v1/windows/{created['id']}")
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={"enabled": True})
        assert resp.status_code == 409


def _row(db_session, window_id):
    from llamacontroller.db import crud
    db_session.expire_all()
    return crud.get_window(db_session, window_id)


def test_reenable_recurring_skips_passed_occurrence(api_client, root_user, db_session):
    from llamacontroller.db import crud
    with api_client(root_user) as client:
        # today's occurrence started an hour ago but the window was created earlier
        start = (datetime.now() - timedelta(hours=1)).replace(second=0, microsecond=0)
        end = start + timedelta(hours=3)
        row = crud.create_window(
            db_session, name="r", recurrence="daily",
            start_time=start.strftime("%H:%M"), end_time=end.strftime("%H:%M"),
            enabled=False, created_by="admin",
        )
        crud.update_window(db_session, row, created_at=start - timedelta(days=2))
        resp = client.patch(f"/api/v1/windows/{row.id}", json={"enabled": True})
        assert resp.status_code == 200
        assert _row(db_session, row.id).last_start_date == start.date()


def test_reenable_passed_one_shot_conflict(api_client, root_user, db_session):
    from llamacontroller.db import crud
    with api_client(root_user) as client:
        row = crud.create_window(
            db_session, name="o", recurrence="none",
            start_at=datetime.now() - timedelta(hours=2),
            end_at=datetime.now() + timedelta(hours=2),
            enabled=False, created_by="admin",
        )
        resp = client.patch(f"/api/v1/windows/{row.id}", json={"enabled": True})
        assert resp.status_code == 409
        assert _row(db_session, row.id).enabled is False


def test_disabled_window_has_no_next_fire(api_client, root_user):
    with api_client(root_user) as client:
        created = _create_daily(client).json()
        assert created["next_fire_at"] is not None
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={"enabled": False})
        assert resp.json()["next_fire_at"] is None


def test_purge_by_status(api_client, root_user, db_session):
    from llamacontroller.db import crud
    with api_client(root_user) as client:
        pending = _create_daily(client).json()
        assert client.delete(f"/api/v1/windows/{pending['id']}?purge=true").status_code == 200
        assert _row(db_session, pending["id"]) is None

        cancelled = _create_daily(client).json()
        client.delete(f"/api/v1/windows/{cancelled['id']}")
        assert client.delete(f"/api/v1/windows/{cancelled['id']}?purge=true").status_code == 200

        expired = crud.create_window(db_session, name="e", recurrence="daily",
                                     start_time="01:00", end_time="02:00",
                                     status="expired", created_by="admin")
        assert client.delete(f"/api/v1/windows/{expired.id}?purge=true").status_code == 200

        active = crud.create_window(db_session, name="a", recurrence="daily",
                                    start_time="01:00", end_time="02:00",
                                    status="active", created_by="admin")
        assert client.delete(f"/api/v1/windows/{active.id}?purge=true").status_code == 409
        assert _row(db_session, active.id) is not None
        assert client.delete("/api/v1/windows/999?purge=true").status_code == 404


def test_purge_non_admin_forbidden(api_client, non_admin_user):
    with api_client(non_admin_user) as client:
        assert client.delete("/api/v1/windows/1?purge=true").status_code == 403


def test_delete_active_window_cancels_and_reloads(
        api_client, root_user, db_session, session_factory, fake_lifecycle, monkeypatch):
    from llamacontroller.core.scheduler import WindowScheduler
    from llamacontroller.db import crud
    from llamacontroller.models.schedule import serialize_snapshot

    sched = WindowScheduler(session_factory, fake_lifecycle)
    monkeypatch.setattr("llamacontroller.api.windows.get_window_scheduler", lambda: sched)
    row = crud.create_window(db_session, name="a", recurrence="daily",
                             start_time="01:00", end_time="02:00",
                             status="active", created_by="admin")
    crud.update_window_state(db_session, row, active_snapshot=serialize_snapshot(
        [{"gpu_id": "0", "model_id": "llama-3"}]))
    with api_client(root_user) as client:
        resp = client.delete(f"/api/v1/windows/{row.id}")
        assert resp.status_code == 200 and resp.json()["success"] is True
        assert fake_lifecycle.load_calls == [("llama-3", "0")]
        assert _row(db_session, row.id).status == "cancelled"

        # load failure: still cancelled, reported
        fake_lifecycle.fail_loads.add("0:qwen")
        row2 = crud.create_window(db_session, name="b", recurrence="daily",
                                  start_time="03:00", end_time="04:00",
                                  status="active", created_by="admin")
        crud.update_window_state(db_session, row2, active_snapshot=serialize_snapshot(
            [{"gpu_id": "0", "model_id": "qwen"}]))
        resp = client.delete(f"/api/v1/windows/{row2.id}")
        assert resp.status_code == 200 and resp.json()["success"] is False
        assert "qwen" in resp.json()["message"]
        assert _row(db_session, row2.id).status == "cancelled"


# PATCH: malformed body
def test_patch_malformed(api_client, root_user):
    with api_client(root_user) as client:
        created = _create_daily(client).json()
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={})
        assert resp.status_code == 422
