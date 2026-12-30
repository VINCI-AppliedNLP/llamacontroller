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


# 201: admin creates recurring window
def test_create_daily_window(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = _create_daily(client)
        assert resp.status_code == 201
        body = resp.json()
        assert body["name"] == "quiet hours"
        assert body["recurrence"] == "daily"
        assert body["status"] == "pending"
        assert body["enabled"] is True
        assert body["id"] is not None
        assert body["next_fire_at"] is not None


def test_create_one_shot_window(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = _create_one_shot(client)
        assert resp.status_code == 201
        body = resp.json()
        assert body["recurrence"] == "none"
        assert body["next_fire_at"] is not None


# 400: domain validation (one-shot not in the future)
def test_create_one_shot_past(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = client.post("/api/v1/windows", json={
            "recurrence": "none",
            "start_at": (datetime.now() - timedelta(days=1)).isoformat(),
            "end_at": (datetime.now() + timedelta(days=1)).isoformat(),
        })
        assert resp.status_code == 400


def test_create_one_shot_timezone_aware_rejected(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = client.post("/api/v1/windows", json={
            "recurrence": "none",
            "start_at": "2027-01-01T10:00:00Z",
            "end_at": "2027-01-01T11:00:00Z",
        })
        assert resp.status_code == 422


# 422: recurring with same start/end
def test_create_recurring_same_time(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = client.post("/api/v1/windows", json={
            "recurrence": "daily",
            "start_time": "18:00",
            "end_time": "18:00",
        })
        assert resp.status_code == 422


# 422: malformed body (missing required fields)
def test_create_malformed(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = client.post("/api/v1/windows", json={"name": "no recurrence"})
        assert resp.status_code == 422


# 409: duplicate
def test_create_duplicate(api_client, admin_user):
    with api_client(admin_user) as client:
        assert _create_daily(client).status_code == 201
        resp = _create_daily(client)
        assert resp.status_code == 409


# 404: unknown id
def test_get_unknown_window(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = client.get("/api/v1/windows/999")
        assert resp.status_code == 404


def test_get_window_by_id(api_client, admin_user):
    with api_client(admin_user) as client:
        created = _create_daily(client).json()
        resp = client.get(f"/api/v1/windows/{created['id']}")
        assert resp.status_code == 200
        assert resp.json()["id"] == created["id"]


# 200: list (filters: status, enabled)
def test_list_windows_filters(api_client, admin_user):
    with api_client(admin_user) as client:
        _create_daily(client)
        resp = client.get("/api/v1/windows?status=pending")
        assert resp.status_code == 200
        assert len(resp.json()["windows"]) == 1
        resp = client.get("/api/v1/windows?status=cancelled")
        assert resp.json()["windows"] == []


# DELETE: cancel (pending) -> 200, window marked cancelled
def test_delete_pending_window_cancels(api_client, admin_user):
    with api_client(admin_user) as client:
        created = _create_daily(client).json()
        resp = client.delete(f"/api/v1/windows/{created['id']}")
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        resp = client.get(f"/api/v1/windows/{created['id']}")
        assert resp.json()["status"] == "cancelled"


def test_delete_unknown_window(api_client, admin_user):
    with api_client(admin_user) as client:
        resp = client.delete("/api/v1/windows/999")
        assert resp.status_code == 404


# cancelled window cannot be cancelled again (409)
def test_delete_cancelled_window_conflict(api_client, admin_user):
    with api_client(admin_user) as client:
        created = _create_daily(client).json()
        resp = client.delete(f"/api/v1/windows/{created['id']}")
        assert resp.status_code == 200
        resp2 = client.delete(f"/api/v1/windows/{created['id']}")
        assert resp2.status_code == 409


# PATCH: toggle enabled (pending)
def test_patch_toggle_enabled(api_client, admin_user):
    with api_client(admin_user) as client:
        created = _create_daily(client).json()
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={"enabled": False})
        assert resp.status_code == 200
        assert resp.json()["enabled"] is False
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={"enabled": True})
        assert resp.json()["enabled"] is True


def test_patch_disabled_window_conflict(api_client, admin_user):
    # toggle a cancelled window -> 409
    with api_client(admin_user) as client:
        created = _create_daily(client).json()
        client.delete(f"/api/v1/windows/{created['id']}")
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={"enabled": True})
        assert resp.status_code == 409


# PATCH: malformed body
def test_patch_malformed(api_client, admin_user):
    with api_client(admin_user) as client:
        created = _create_daily(client).json()
        resp = client.patch(f"/api/v1/windows/{created['id']}", json={})
        assert resp.status_code == 422
