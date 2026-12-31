"""Auth behaviours: lockout settings, login redirect safety, web redirects."""
from datetime import datetime, timedelta

import pytest

from llamacontroller.auth.service import AuthService
from llamacontroller.auth.utils import hash_password
from llamacontroller.db import crud


@pytest.fixture
def login_user(db_session):
    return crud.create_user(db_session, "lockme", hash_password("right-pass-1"), role="user")


def test_lockout_uses_configured_limits(db_session, login_user):
    svc = AuthService(db_session, max_login_attempts=2, lockout_duration=60)
    for _ in range(2):
        ok, _, _ = svc.authenticate_user("lockme", "wrong")
        assert not ok
    db_session.refresh(login_user)
    assert login_user.is_locked()
    remaining = login_user.locked_until - datetime.utcnow()
    assert timedelta(seconds=50) < remaining <= timedelta(seconds=60)

    ok, msg, _ = svc.authenticate_user("lockme", "right-pass-1")
    assert not ok and "locked" in msg


def test_expired_lockout_starts_fresh_count(db_session, login_user):
    svc = AuthService(db_session, max_login_attempts=2, lockout_duration=60)
    login_user.failed_login_attempts = 2
    login_user.locked_until = datetime.utcnow() - timedelta(seconds=1)
    db_session.commit()

    ok, _, _ = svc.authenticate_user("lockme", "wrong")
    assert not ok
    db_session.refresh(login_user)
    assert login_user.failed_login_attempts == 1
    assert not login_user.is_locked()


@pytest.mark.parametrize(
    "next_url,expected",
    [
        ("/tokens", "/tokens"),
        ("//evil.example", "/dashboard"),
        ("/\\evil.example", "/dashboard"),
        ("https://evil.example", "/dashboard"),
    ],
)
def test_login_next_redirect_is_same_site_only(web_client, login_user, next_url, expected):
    with web_client(None) as client:
        resp = client.post(
            "/login",
            data={"username": "lockme", "password": "right-pass-1", "next": next_url},
            follow_redirects=False,
        )
    assert resp.status_code == 302
    assert resp.headers["location"] == expected


@pytest.mark.parametrize("path", ["/api-ui"])
def test_unauthenticated_web_pages_redirect_to_login(web_client, path):
    with web_client(None) as client:
        resp = client.get(path, follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"].startswith("/login")


def test_gpu_status_without_model_is_404(api_client, non_admin_user):
    from llamacontroller.api.dependencies import get_lifecycle_manager
    from llamacontroller.main import app

    class _Lifecycle:
        async def get_gpu_status(self, gpu_id):
            return None

    with api_client(non_admin_user) as client:
        app.dependency_overrides[get_lifecycle_manager] = lambda: _Lifecycle()
        resp = client.get("/api/v1/gpu/0/status")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "No model loaded on GPU 0"


def test_gpu_status_lists_loaded_instances(api_client, non_admin_user):
    from llamacontroller.api.dependencies import get_lifecycle_manager
    from llamacontroller.main import app
    from llamacontroller.models.lifecycle import GpuInstanceStatus

    status = GpuInstanceStatus(
        gpu_id="0", model_id="alpha", model_name="Alpha", status="running", port=18081
    )

    class _Lifecycle:
        async def get_all_gpu_statuses(self):
            return {"0:alpha": status}

    with api_client(non_admin_user) as client:
        app.dependency_overrides[get_lifecycle_manager] = lambda: _Lifecycle()
        resp = client.get("/api/v1/gpu/status")
    assert resp.status_code == 200
    assert resp.json()["0:alpha"]["model_id"] == "alpha"


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
def test_api_docs_load_no_external_assets(api_client, non_admin_user, path):
    with api_client(non_admin_user) as client:
        html = client.get(path).text
    assert "http://" not in html and "https://" not in html

def test_html_pages_are_not_cached(web_client):
    with web_client(None) as client:
        resp = client.get("/login")
    assert resp.headers["cache-control"] == "no-store"
