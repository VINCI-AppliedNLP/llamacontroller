"""
Fake llama-server for testing without a GPU or real model files.

Launched through tests/mock/llama-server.bat (the same trick as the mock
nvidia-smi). It accepts and ignores llama-server's CLI flags, and simulates
realistic timing:

  * Loading: /health answers 503 "Loading model" for MOCK_LLAMA_LOAD_SECONDS
    (default 8), then 200 {"status": "ok"}.
  * Unloading: the controller terminates the .bat wrapper (cmd.exe). This
    process notices it is gone, then keeps holding its port for
    MOCK_LLAMA_UNLOAD_SECONDS (default 5) before exiting, like a real
    server releasing VRAM and sockets slowly.
  * MOCK_LLAMA_FAIL=1: exit with an error after the load delay.
  * GPU memory: with MOCK_GPU_STATE_DIR set, the process reports holding
    MOCK_LLAMA_MEMORY_MB (default 22528), split over CUDA_VISIBLE_DEVICES, until
    it exits. A --mock-memory-mb argument overrides it per model. The mock
    nvidia-smi adds this to its baseline output.
  * HTTP API: realistic llama.cpp / OpenAI-compatible responses for
    /completion, /v1/completions, /v1/chat/completions (JSON or SSE with
    "data: [DONE]" when stream=true), /v1/embeddings and /embedding (only with
    --embedding, else 501), /tokenize, /detokenize, /props, /slots,
    /v1/models. Replies echo the prompt prefixed with "[model@port]" so tests
    can tell which instance answered. --api-key is enforced (401) on every
    endpoint except /health and /models. MOCK_LLAMA_STREAM_DELAY (default
    0.05s) paces streamed tokens.
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _claim_gpu_memory(memory_mb: int, gpus: str):
    """Record the memory held per GPU; returns the state file, or None if disabled."""
    state_dir = os.environ.get("MOCK_GPU_STATE_DIR")
    if not state_dir:
        return None
    ids = [g.strip() for g in gpus.split(",") if g.strip().isdigit()] or ["0"]
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, f"{os.getpid()}.json")
    with open(path, "w") as f:
        json.dump({"pid": os.getpid(), "gpus": {g: memory_mb // len(ids) for g in ids}}, f)
    return path


def _release_gpu_memory(path) -> None:
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


PUBLIC_PATHS = ("/health", "/v1/health", "/models", "/v1/models")
BUILD = "b0000-mock"
STREAM_DELAY = float(os.environ.get("MOCK_LLAMA_STREAM_DELAY", "0.05"))


def _fake_embedding(text: str, dim: int = 8):
    """Deterministic unit-ish vector derived from the text."""
    seed = sum(ord(c) * (i + 1) for i, c in enumerate(text)) or 1
    return [round(((seed * (k + 3)) % 1000) / 1000.0, 4) for k in range(dim)]


def process_alive(ppid: int) -> bool:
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
    try:
        os.kill(ppid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _process_table() -> dict:
    """Map pid -> (parent pid, exe name) for all Windows processes."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_char * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel32.Process32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    entry = Entry(dwSize=ctypes.sizeof(Entry))
    table = {}
    found = kernel32.Process32First(snapshot, ctypes.byref(entry))
    while found:
        name = entry.szExeFile.decode(errors="replace").lower()
        table[entry.th32ProcessID] = (entry.th32ParentProcessID, name)
        found = kernel32.Process32Next(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return table


def launcher_chain() -> list:
    """
    PIDs whose death means "unload": the parent, plus on Windows everything up to the
    .bat's cmd.exe, because a venv python.exe is a launcher that outlives that cmd.exe.
    """
    parent = os.getppid()
    if os.name != "nt":
        return [parent]
    table = _process_table()
    chain, pid = [], parent
    while pid in table and len(chain) < 4:
        chain.append(pid)
        pid, name = table[pid]
        if name == "cmd.exe":
            return chain
    return [parent]


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-m", "--model", default="")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--api-key", default=None)
    parser.add_argument(
        "--mock-memory-mb", type=int, default=int(os.environ.get("MOCK_LLAMA_MEMORY_MB", "22528"))
    )
    parser.add_argument("--embedding", "--embeddings", action="store_true")
    args, _unknown = parser.parse_known_args()
    model_name = os.path.basename(args.model)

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

        def _error(self, code: int, message: str, err_type: str) -> None:
            self._send(code, {"error": {"code": code, "message": message, "type": err_type}})

        def _authorized(self, path: str) -> bool:
            # like llama-server: with --api-key everything but health/models needs a bearer key
            if not args.api_key or path in PUBLIC_PATHS:
                return True
            auth = self.headers.get("Authorization", "")
            key = auth[7:] if auth.startswith("Bearer ") else self.headers.get("X-Api-Key", "")
            if key == args.api_key:
                return True
            self._error(401, "Invalid API Key", "authentication_error")
            return False

        def _sse_start(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def _sse(self, payload) -> None:
            text = payload if isinstance(payload, str) else json.dumps(payload)
            self.wfile.write(f"data: {text}\n\n".encode())
            self.wfile.flush()

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/health", "/v1/health"):
                if is_ready():
                    self._send(200, {"status": "ok"})
                else:
                    self._error(503, "Loading model", "unavailable_error")
            elif not self._authorized(path):
                return
            elif not is_ready():
                self._error(503, "Loading model", "unavailable_error")
            elif path in ("/v1/models", "/models"):
                self._send(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {
                                "id": model_name,
                                "object": "model",
                                "created": int(started),
                                "owned_by": "llamacpp",
                                "meta": {"n_ctx_train": 4096, "n_params": 7000000000},
                            }
                        ],
                    },
                )
            elif path == "/props":
                self._send(
                    200,
                    {
                        "default_generation_settings": {"n_ctx": 4096, "params": {}},
                        "total_slots": 1,
                        "model_path": args.model,
                        "chat_template": "{{ messages }}",
                        "build_info": BUILD,
                    },
                )
            elif path == "/slots":
                self._send(200, [{"id": 0, "n_ctx": 4096, "is_processing": False}])
            elif path == "/metrics":
                self._send(501, {"error": {"code": 501, "message": "metrics disabled"}})
            else:
                self._error(404, "File Not Found", "not_found_error")

        def do_POST(self):
            path = self.path.split("?")[0]
            if not self._authorized(path):
                return
            if not is_ready():
                self._error(503, "Loading model", "unavailable_error")
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("body must be an object")
            except ValueError as exc:
                self._error(400, f"json parse error: {exc}", "invalid_request_error")
                return
            handler = {
                "/completion": self._completion,
                "/completions": self._completion,
                "/v1/completions": self._completion,
                "/v1/chat/completions": self._chat,
                "/chat/completions": self._chat,
                "/v1/embeddings": self._embeddings,
                "/embedding": self._embeddings,
                "/embeddings": self._embeddings,
                "/tokenize": self._tokenize,
                "/detokenize": self._detokenize,
            }.get(path)
            if handler is None:
                self._error(404, "File Not Found", "not_found_error")
            else:
                handler(path, body)

        def _words(self, text: str):
            reply = f"[{model_name}@{args.port}] echo: {text}".strip()
            return [w + " " for w in reply.split()[:-1]] + [reply.split()[-1]]

        def _timings(self, n_prompt: int, n_pred: int) -> dict:
            return {
                "prompt_n": n_prompt,
                "prompt_ms": 12.5,
                "prompt_per_token_ms": 12.5 / max(n_prompt, 1),
                "prompt_per_second": n_prompt / 0.0125,
                "predicted_n": n_pred,
                "predicted_ms": 40.0,
                "predicted_per_token_ms": 40.0 / max(n_pred, 1),
                "predicted_per_second": n_pred / 0.04,
            }

        def _completion(self, path: str, body: dict) -> None:
            prompt = body.get("prompt")
            if prompt is None:
                self._error(400, "\"prompt\" must be provided", "invalid_request_error")
                return
            if isinstance(prompt, list):
                prompt = " ".join(str(p) for p in prompt)
            n_prompt = len(str(prompt).split())
            max_tokens = body.get("n_predict", body.get("max_tokens", -1))
            pieces = self._words(str(prompt))
            if isinstance(max_tokens, int) and max_tokens > 0:
                pieces = pieces[:max_tokens]
            openai = path == "/v1/completions"
            if not body.get("stream"):
                text = "".join(pieces)
                if openai:
                    self._send(
                        200,
                        {
                            "id": "cmpl-mock",
                            "object": "text_completion",
                            "created": int(time.time()),
                            "model": model_name,
                            "choices": [
                                {"index": 0, "text": text, "finish_reason": "stop"}
                            ],
                            "usage": {
                                "prompt_tokens": n_prompt,
                                "completion_tokens": len(pieces),
                                "total_tokens": n_prompt + len(pieces),
                            },
                        },
                    )
                else:
                    self._send(
                        200,
                        {
                            "index": 0,
                            "content": text,
                            "id_slot": 0,
                            "stop": True,
                            "model": model_name,
                            "tokens_predicted": len(pieces),
                            "tokens_evaluated": n_prompt,
                            "generation_settings": {"n_ctx": 4096, "n_predict": -1},
                            "prompt": str(prompt),
                            "has_new_line": False,
                            "truncated": False,
                            "stop_type": "eos",
                            "stopping_word": "",
                            "tokens_cached": n_prompt + len(pieces),
                            "timings": self._timings(n_prompt, len(pieces)),
                        },
                    )
                return
            self._sse_start()
            try:
                for piece in pieces:
                    time.sleep(STREAM_DELAY)
                    if openai:
                        self._sse(
                            {
                                "id": "cmpl-mock",
                                "object": "text_completion",
                                "created": int(time.time()),
                                "model": model_name,
                                "choices": [{"index": 0, "text": piece, "finish_reason": None}],
                            }
                        )
                    else:
                        self._sse({"index": 0, "content": piece, "stop": False, "id_slot": 0})
                if openai:
                    self._sse(
                        {
                            "id": "cmpl-mock",
                            "object": "text_completion",
                            "created": int(time.time()),
                            "model": model_name,
                            "choices": [{"index": 0, "text": "", "finish_reason": "stop"}],
                        }
                    )
                    self._sse("[DONE]")
                else:
                    self._sse(
                        {
                            "index": 0,
                            "content": "",
                            "id_slot": 0,
                            "stop": True,
                            "model": model_name,
                            "tokens_predicted": len(pieces),
                            "tokens_evaluated": n_prompt,
                            "stop_type": "eos",
                            "stopping_word": "",
                            "truncated": False,
                            "tokens_cached": n_prompt + len(pieces),
                            "timings": self._timings(n_prompt, len(pieces)),
                        }
                    )
            except (BrokenPipeError, ConnectionError):
                pass

        def _chat(self, path: str, body: dict) -> None:
            messages = body.get("messages")
            if not isinstance(messages, list) or not messages:
                self._error(400, "\"messages\" must be a non-empty array", "invalid_request_error")
                return
            last = ""
            for msg in messages:
                content = msg.get("content") if isinstance(msg, dict) else None
                if isinstance(content, list):  # multimodal parts
                    content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
                if isinstance(msg, dict) and msg.get("role") == "user" and content:
                    last = content
            n_prompt = sum(len(str(m.get("content", "")).split()) for m in messages if isinstance(m, dict)) + 5
            pieces = self._words(last)
            max_tokens = body.get("max_tokens", body.get("n_predict", -1))
            finish = "stop"
            if isinstance(max_tokens, int) and 0 < max_tokens < len(pieces):
                pieces, finish = pieces[:max_tokens], "length"
            cid = f"chatcmpl-mock{int(time.time())}"
            created = int(time.time())
            base = {
                "id": cid,
                "created": created,
                "model": model_name,
                "system_fingerprint": BUILD,
            }
            if not body.get("stream"):
                self._send(
                    200,
                    dict(
                        base,
                        object="chat.completion",
                        choices=[
                            {
                                "finish_reason": finish,
                                "index": 0,
                                "message": {"role": "assistant", "content": "".join(pieces)},
                            }
                        ],
                        usage={
                            "completion_tokens": len(pieces),
                            "prompt_tokens": n_prompt,
                            "total_tokens": n_prompt + len(pieces),
                        },
                        timings=self._timings(n_prompt, len(pieces)),
                    ),
                )
                return
            chunk = dict(base, object="chat.completion.chunk")
            self._sse_start()
            try:
                self._sse(
                    dict(
                        chunk,
                        choices=[
                            {"finish_reason": None, "index": 0, "delta": {"role": "assistant", "content": None}}
                        ],
                    )
                )
                for piece in pieces:
                    time.sleep(STREAM_DELAY)
                    self._sse(
                        dict(
                            chunk,
                            choices=[{"finish_reason": None, "index": 0, "delta": {"content": piece}}],
                        )
                    )
                self._sse(
                    dict(
                        chunk,
                        choices=[{"finish_reason": finish, "index": 0, "delta": {}}],
                        usage={
                            "completion_tokens": len(pieces),
                            "prompt_tokens": n_prompt,
                            "total_tokens": n_prompt + len(pieces),
                        },
                        timings=self._timings(n_prompt, len(pieces)),
                    )
                )
                self._sse("[DONE]")
            except (BrokenPipeError, ConnectionError):
                pass

        def _embeddings(self, path: str, body: dict) -> None:
            if not args.embedding:
                self._error(
                    501,
                    "This server does not support embeddings. Start it with `--embeddings`",
                    "not_supported_error",
                )
                return
            raw = body.get("input", body.get("content"))
            if raw is None:
                self._error(400, "\"input\" or \"content\" must be provided", "invalid_request_error")
                return
            inputs = raw if isinstance(raw, list) else [raw]
            n_tokens = sum(len(str(i).split()) for i in inputs)
            vectors = [_fake_embedding(str(i)) for i in inputs]
            if path == "/v1/embeddings":
                self._send(
                    200,
                    {
                        "model": model_name,
                        "object": "list",
                        "usage": {"prompt_tokens": n_tokens, "total_tokens": n_tokens},
                        "data": [
                            {"embedding": v, "index": i, "object": "embedding"}
                            for i, v in enumerate(vectors)
                        ],
                    },
                )
            else:
                self._send(200, [{"index": i, "embedding": [v]} for i, v in enumerate(vectors)])

        def _tokenize(self, path: str, body: dict) -> None:
            content = body.get("content")
            if content is None:
                self._error(400, "\"content\" must be provided", "invalid_request_error")
                return
            self._send(200, {"tokens": [abs(hash(w)) % 32000 for w in str(content).split()]})

        def _detokenize(self, path: str, body: dict) -> None:
            self._send(200, {"content": " ".join(f"tok{t}" for t in body.get("tokens", []))})


    log(f"starting model={args.model} port={args.port} CUDA_VISIBLE_DEVICES={gpus}")
    log(f"simulating model load for {load_seconds:.0f}s")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    gpu_state = _claim_gpu_memory(args.mock_memory_mb, gpus)

    if should_fail:
        time.sleep(load_seconds)
        log("simulated load failure")
        _release_gpu_memory(gpu_state)
        server.shutdown()
        return 1

    watched = launcher_chain()
    ready_logged = False
    while all(process_alive(pid) for pid in watched):
        if not ready_logged and is_ready():
            log("model loaded, server ready")
            ready_logged = True
        time.sleep(0.25)

    log(f"parent gone, simulating unload for {unload_seconds:.0f}s")
    time.sleep(unload_seconds)
    _release_gpu_memory(gpu_state)
    server.shutdown()
    log("exited")
    return 0


if __name__ == "__main__":
    sys.exit(main())
