"""The fake llama-server must exit when the .bat wrapper is killed, even behind a python launcher."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

FAKE = Path(__file__).resolve().parents[1] / "mock" / "fake_llama_server.py"


def _listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _wait_until(condition, timeout: float = 15) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return False


@pytest.mark.skipif(os.name != "nt", reason="the .bat wrapper is Windows only")
def test_killing_wrapper_stops_server_behind_launcher(tmp_path):
    # Like a venv python.exe: a launcher that starts the real interpreter and waits
    launcher = tmp_path / "launcher.py"
    launcher.write_text("import subprocess, sys\nsubprocess.call([sys.executable] + sys.argv[1:])\n")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    wrapper = tmp_path / "llama-server.bat"
    wrapper.write_text(f'@"{sys.executable}" "{launcher}" "{FAKE}" --port {port}\n')

    process = subprocess.Popen(
        [str(wrapper)], env={**os.environ, "MOCK_LLAMA_UNLOAD_SECONDS": "0"}
    )
    try:
        assert _wait_until(lambda: _listening(port))
        process.terminate()
        assert _wait_until(lambda: not _listening(port))
    finally:
        process.kill()
