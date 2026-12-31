"""Ollama API -> llama-server proxying against the realistic fake llama-server."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llamacontroller.api import ollama
from llamacontroller.api.dependencies import get_config_manager, get_lifecycle_manager
from llamacontroller.auth.dependencies import get_current_user
from llamacontroller.models.lifecycle import ProcessStatus

FAKE = Path(__file__).resolve().parents[1] / "mock" / "fake_llama_server.py"
API_KEY = "test-key"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def servers():
    procs, ports = [], {}
    env = dict(os.environ, MOCK_LLAMA_LOAD_SECONDS="0", MOCK_LLAMA_STREAM_DELAY="0")
    env.pop("MOCK_GPU_STATE_DIR", None)
    for model in ("alpha", "beta"):
        port = _free_port()
        procs.append(
            subprocess.Popen(
                [sys.executable, str(FAKE), "-m", f"{model}.gguf", "--port", str(port),
                 "--api-key", API_KEY],
                env=env,
            )
        )
        ports[model] = port
    deadline = time.time() + 15
    for port in ports.values():
        while time.time() < deadline:
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
    yield ports
    for p in procs:
        p.terminate()
    for p in procs:
        p.wait(timeout=10)


@pytest.fixture
def client(servers):
    def instance(model, port):
        return SimpleNamespace(
            model_id=model,
            port=port,
            adapter=SimpleNamespace(get_status=lambda: ProcessStatus.RUNNING),
        )

    known = {"alpha", "beta", "idle"}
    lifecycle = SimpleNamespace(
        gpu_instances={f"{i}:{m}": instance(m, p) for i, (m, p) in enumerate(servers.items())},
        config_manager=SimpleNamespace(
            models=SimpleNamespace(get_model=lambda mid: object() if mid in known else None)
        ),
    )
    config = SimpleNamespace(
        llama_cpp=SimpleNamespace(default_host="127.0.0.1", api_key=API_KEY)
    )
    app = FastAPI()
    app.include_router(ollama.router)
    app.dependency_overrides[get_lifecycle_manager] = lambda: lifecycle
    app.dependency_overrides[get_config_manager] = lambda: config
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(username="t")
    ollama._round_robin.clear()
    return TestClient(app)


def test_chat_routes_to_requested_model_and_forwards_api_key(client):
    for model in ("alpha", "beta"):
        r = client.post(
            "/api/chat",
            json={"model": model, "stream": False, "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["done"] and body["message"]["role"] == "assistant"
        assert body["message"]["content"].startswith(f"[{model}.gguf@")
        assert body["eval_count"] > 0 and body["done_reason"] == "stop"


def test_generate_non_stream_maps_llama_cpp_response(client):
    r = client.post("/api/generate", json={"model": "beta:latest", "stream": False, "prompt": "yo"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["response"].startswith("[beta.gguf@") and body["response"].endswith("yo")
    assert body["done"] and body["prompt_eval_count"] == 1 and body["eval_duration"] > 0


def test_generate_stream_is_ndjson(client):
    r = client.post("/api/generate", json={"model": "alpha", "prompt": "one two"})
    assert r.status_code == 200
    lines = [json.loads(line) for line in r.text.splitlines()]
    assert all(not line["done"] for line in lines[:-1]) and lines[-1]["done"]
    assert "".join(line["response"] for line in lines).endswith("one two")
    assert lines[-1]["eval_count"] > 0


def test_chat_stream_is_ndjson(client):
    r = client.post(
        "/api/chat",
        json={"model": "beta", "messages": [{"role": "user", "content": "ping"}],
              "options": {"num_predict": 2}},
    )
    lines = [json.loads(line) for line in r.text.splitlines()]
    assert lines[-1]["done"] and lines[-1]["done_reason"] == "length"
    text = "".join(line["message"]["content"] for line in lines)
    assert text.startswith("[beta.gguf@") and len(lines) == 3


def test_unknown_and_unloaded_models(client):
    unknown = client.post("/api/generate", json={"model": "nope", "stream": False, "prompt": "x"})
    assert unknown.status_code == 404
    unloaded = client.post("/api/generate", json={"model": "idle", "stream": False, "prompt": "x"})
    assert unloaded.status_code == 503


def test_wrong_api_key_surfaces_upstream_401(client):
    client.app.dependency_overrides[get_config_manager] = lambda: SimpleNamespace(
        llama_cpp=SimpleNamespace(default_host="127.0.0.1", api_key="wrong")
    )
    r = client.post("/api/generate", json={"model": "alpha", "stream": False, "prompt": "x"})
    assert r.status_code == 401 and "Invalid API Key" in r.json()["detail"]
    s = client.post("/api/generate", json={"model": "alpha", "prompt": "x"})
    assert s.status_code == 401


def test_show_accepts_model_field(client):
    client.app.dependency_overrides[get_lifecycle_manager] = lambda: SimpleNamespace(
        config_manager=SimpleNamespace(models=SimpleNamespace(get_model=lambda m: None))
    )
    assert client.post("/api/show", json={"model": "zzz"}).status_code == 404
    assert client.post("/api/show", json={}).status_code == 400
