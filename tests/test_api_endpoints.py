"""
API endpoints integration tests.

End-to-end through the in-process app: real ModelLifecycleManager and
authentication, throwaway configuration and database. No running server needed.
"""

import pytest
from fastapi.testclient import TestClient

from llamacontroller.api import dependencies
from llamacontroller.core.config import ConfigManager
from llamacontroller.core.lifecycle import ModelLifecycleManager
from llamacontroller.db import crud
from llamacontroller.main import app

pytestmark = pytest.mark.integration


@pytest.fixture
def client(config_dir, tmp_path, monkeypatch, db_session):
    monkeypatch.chdir(tmp_path)  # process registry lives under ./data
    config_manager = ConfigManager(config_dir=config_dir)
    config_manager.load_config()
    monkeypatch.setattr(dependencies, "_config_manager", config_manager)
    monkeypatch.setattr(dependencies, "_lifecycle_manager",
                        ModelLifecycleManager(config_manager))

    user = crud.create_user(db_session, "apiuser", "x", role="admin")
    token = crud.create_api_token(db_session, user.id, "test")[1]

    app.dependency_overrides[dependencies.get_db] = lambda: db_session
    try:
        yield TestClient(app, headers={"Authorization": f"Bearer {token}"})
    finally:
        app.dependency_overrides.clear()


class TestAPIEndpoints:
    """Test essential API endpoints."""

    def test_health_endpoint(self, client):
        """Test health check endpoint."""
        response = client.get("/health")
        assert response.status_code == 200

    def test_list_models(self, client):
        """Test listing available models."""
        response = client.get("/api/v1/models")
        assert response.status_code == 200
        assert [m["id"] for m in response.json()["models"]] == [
            "phi-4-reasoning", "qwen3-coder-30b"
        ]

    def test_model_status(self, client):
        """Test getting current model status."""
        response = client.get("/api/v1/models/status")
        assert response.status_code == 200
        assert response.json()["status"] == "stopped"

    def test_ollama_tags(self, client):
        """Test Ollama-compatible tags endpoint."""
        response = client.get("/api/tags")
        assert response.status_code == 200
        assert len(response.json()["models"]) == 2

    def test_openapi_schema(self, client):
        """Test OpenAPI schema is valid."""
        response = client.get("/openapi.json")
        assert response.status_code == 200
        data = response.json()
        assert "openapi" in data
        assert len(data["paths"]) > 0
