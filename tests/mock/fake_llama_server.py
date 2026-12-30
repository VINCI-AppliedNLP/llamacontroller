"""
Fake llama-server for testing without a GPU or real model files.

Launched through tests/mock/llama-server.bat (the same trick as the mock
nvidia-smi). It accepts and ignores llama-server's CLI flags, and simulates
realistic timing:

  * Loading: /health answers 503 "Loading model" for MOCK_LLAMA_LOAD_SECONDS
    (default 8), then 200 {"status": "ok"}.
  * Unloading: the controller terminates the .bat wrapper (cmd.exe). This
    process notices its parent is gone, then keeps holding its port for
    MOCK_LLAMA_UNLOAD_SECONDS (default 5) before exiting, like a real
    server releasing VRAM and sockets slowly.
  * MOCK_LLAMA_FAIL=1: exit with an error after the load delay.
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _parent_alive(ppid: int) -> bool:
    if os.name == "nt":
        import ctypes

        synchronize = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, ppid)
        if not handle:
            return False
        try:
            # WAIT_TIMEOUT (0x102) means the process is still running
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    return os.getppid() == ppid


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-m", "--model", default="")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--api-key", default=None)
    args, _unknown = parser.parse_known_args()

    load_seconds = float(os.environ.get("MOCK_LLAMA_LOAD_SECONDS", "8"))
    unload_seconds = float(os.environ.get("MOCK_LLAMA_UNLOAD_SECONDS", "5"))
    should_fail = os.environ.get("MOCK_LLAMA_FAIL") == "1"
    gpus = os.environ.get("CUDA_VISIBLE_DEVICES", "?")
    started = time.time()

    def log(msg: str) -> None:
        print(f"[fake-llama-server pid={os.getpid()}] {msg}", flush=True)

    def is_ready() -> bool:
        return time.time() - started >= load_seconds

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.startswith("/health"):
                if is_ready():
                    self._send(200, {"status": "ok"})
                else:
                    self._send(503, {"error": {"code": 503, "message": "Loading model"}})
            elif self.path.startswith("/v1/models"):
                self._send(200, {"data": [{"id": os.path.basename(args.model)}]})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            self._send(200 if is_ready() else 503, {"content": "mock"})

    log(f"starting model={args.model} port={args.port} CUDA_VISIBLE_DEVICES={gpus}")
    log(f"simulating model load for {load_seconds:.0f}s")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    if should_fail:
        time.sleep(load_seconds)
        log("simulated load failure")
        server.shutdown()
        return 1

    ppid = os.getppid()
    ready_logged = False
    while _parent_alive(ppid):
        if not ready_logged and is_ready():
            log("model loaded, server ready")
            ready_logged = True
        time.sleep(0.25)

    log(f"parent gone, simulating unload for {unload_seconds:.0f}s")
    time.sleep(unload_seconds)
    server.shutdown()
    log("exited")
    return 0


if __name__ == "__main__":
    sys.exit(main())
