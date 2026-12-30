"""Tests for the shared server launch config (utils/server.py)."""
import pytest

from llamacontroller.utils.server import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    get_server_config,
)


def test_defaults(monkeypatch):
    monkeypatch.delenv("LLAMACONTROLLER_HOST", raising=False)
    monkeypatch.delenv("LLAMACONTROLLER_PORT", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    assert get_server_config() == (DEFAULT_HOST, DEFAULT_PORT)


def test_env_override(monkeypatch):
    monkeypatch.setenv("LLAMACONTROLLER_HOST", "127.0.0.1")
    monkeypatch.setenv("LLAMACONTROLLER_PORT", "8080")
    assert get_server_config() == ("127.0.0.1", 8080)


def test_port_env_fallback(monkeypatch):
    monkeypatch.delenv("LLAMACONTROLLER_PORT", raising=False)
    monkeypatch.setenv("PORT", "9001")
    host, port = get_server_config()
    assert host == DEFAULT_HOST
    assert port == 9001


def test_llamacpp_port_wins_over_port(monkeypatch):
    monkeypatch.setenv("LLAMACONTROLLER_PORT", "8080")
    monkeypatch.setenv("PORT", "9001")
    assert get_server_config()[1] == 8080


def test_invalid_port_raises(monkeypatch):
    monkeypatch.setenv("LLAMACONTROLLER_PORT", "not-a-number")
    with pytest.raises(SystemExit):
        get_server_config()


def test_out_of_range_port_raises(monkeypatch):
    monkeypatch.setenv("LLAMACONTROLLER_PORT", "70000")
    with pytest.raises(SystemExit):
        get_server_config()


def test_empty_host_falls_back(monkeypatch):
    monkeypatch.setenv("LLAMACONTROLLER_HOST", "   ")
    assert get_server_config()[0] == DEFAULT_HOST
