"""API token web UI and token verification behaviours."""
import pytest

from llamacontroller.db import crud


def _create(client, **data):
    data.setdefault("token_name", "t1")
    return client.post("/tokens/create", data=data)


def test_created_token_is_shown_once_with_copy_button(web_client, non_admin_user):
    with web_client(non_admin_user) as client:
        resp = _create(client, token_value="custom-value-123")
    assert 'id="new-token-value"' in resp.text
    assert 'value="custom-value-123"' in resp.text
    assert "copy-token-btn" in resp.text


@pytest.mark.parametrize(
    "data,fragment",
    [
        ({"token_name": "   "}, "name is required"),
        ({"token_name": "x" * 101}, "at most 100"),
        ({"expires_days": "0"}, "between 1 and 365"),
        ({"expires_days": "abc"}, "whole number"),
        ({"token_value": "short"}, "8-256"),
    ],
)
def test_invalid_input_shows_error_and_creates_nothing(web_client, non_admin_user, db_session, data, fragment):
    with web_client(non_admin_user) as client:
        resp = _create(client, **data)
    assert fragment in resp.text
    assert crud.get_user_api_tokens(db_session, non_admin_user.id) == []


def test_duplicate_token_value_is_rejected_cleanly(web_client, non_admin_user, admin_user, db_session):
    crud.create_api_token(db_session, admin_user.id, "other", custom_token="shared-value-1")
    with web_client(non_admin_user) as client:
        resp = _create(client, token_value="shared-value-1")
    assert resp.status_code == 200
    assert "already in use" in resp.text
    assert crud.get_user_api_tokens(db_session, non_admin_user.id) == []


def test_name_is_html_escaped(web_client, non_admin_user):
    with web_client(non_admin_user) as client:
        resp = _create(client, token_name="<img src=x onerror=alert(1)>")
    assert "<img src=x" not in resp.text


def test_token_of_disabled_user_is_rejected_and_not_marked_used(db_session, non_admin_user):
    token, raw = crud.create_api_token(db_session, non_admin_user.id, "t")
    non_admin_user.is_active = False
    db_session.commit()
    assert crud.verify_api_token(db_session, raw) is None
    db_session.refresh(token)
    assert token.last_used_at is None
