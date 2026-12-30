# AGENTS.md -- LlamaController

FastAPI web app for managing llama.cpp model lifecycle (load/unload/switch) with Ollama-compatible REST API + Jinja2/HTMX web UI. Windows-first, src layout, package name `llamacontroller`.

## Test & debug env (use this)

This package is developed on two machines. **Use whichever of these pythons exists on the current machine** (check with `Test-Path`) for all testing and debugging:

1. `D:\conda_envs_jianlins\win_webdev\python.exe` -- conda env `win_webdev` (referenced by `run.bat`). Project installed editable plus full dev toolchain (bcrypt, pytest, pytest-asyncio, pytest-cov, ruff, black, mypy). Python 3.14.
2. `C:\Users\VHASLCShiJ\software\miniforge3\envs\opencode\python.exe` -- conda env `opencode` (Python 3.12). Has pytest, pytest-asyncio, pytest-cov, fastapi; the project may not be installed editable -- if `import llamacontroller` fails, run `<python> -m pip install -e .` or run via `run.py`. Install missing dev tools (bcrypt, ruff, black, mypy) before use.

Below, `<python>` means whichever one is available. pyproject targets >=3.8 / black/ruff py38, so expect version-skew issues.

Do NOT use `D:\conda_envs\win_scale_gpu` for this repo -- it is a GPU/ML env (bitsandbytes, accelerate, etc.) with no app toolchain: llamacontroller not installed, missing bcrypt/pytest-asyncio/pytest-cov, and no network access to install packages (pip install fails against pypi.org). Do NOT use the system python either (nothing installed).

Conda env `llamacontroller` (via `environment.yml`, documented in SETUP.md) is NOT the env in use.

```powershell
& <python> -m pytest
& <python> scripts/test_multi_gpu_unload.py
```

## Layout

- `src/llamacontroller/` -- all app code (src layout; installed editable in the dev env, or run via `run.py` which inserts `src/` into `sys.path`).
  - `main.py` -- FastAPI app, lifespan (init managers + sync users from auth-config), exception handlers, static/docs routes.
  - `core/` -- business logic, no FastAPI imports: `config.py` (loads/validates 3 YAML files via Pydantic), `lifecycle.py` (`ModelLifecycleManager`, multi-GPU via `gpu_instances` dict, gpu_id strings like `"0"`, `"0,1"`), `adapter.py` (llama-server subprocess), `gpu_detector.py` (nvidia-smi parsing), `process_registry.py` (persists `data/processes.json`, recovers on startup).
  - `api/` -- FastAPI routers + `dependencies.py` (module-level globals set by `initialize_managers()`; `get_db()`). `management.py` (/api/v1), `ollama.py` (/api Ollama-compat), `auth.py`, `tokens.py`, `users.py`, `gpu.py`.
  - `auth/` -- bcrypt hashing, session + API-token auth. `db/` -- SQLAlchemy models/crud/`base.py` (SQLite at `data/llamacontroller.db`). `web/` -- routes + templates. `models/` -- Pydantic models. `utils/logging.py`.
- `config/` -- YAML configs (`llamacpp-config.yaml`, `models-config.yaml`, `auth-config.yaml`). **Contains real secrets/local paths -- do not edit unless asked.**
- `scripts/` -- manual smoke scripts + `init_db.py`. Not pytest tests.
- `docs/` (incl. user manuals) -- read before architectural changes.
- `bk/` -- stale full backup of the project. Do not edit or treat as current. `build/` -- setuptools output. `data/`, `logs/` -- runtime artifacts (do not edit).

## Setup & run

1. `<python> scripts/init_db.py` -- creates `data/llamacontroller.db`, syncs users from `auth-config.yaml` (already installed editable; no reinstall needed)
2. Run: `python run.py` or `& <python> run.py` (from project root; uvicorn `0.0.0.0:3000`, reload=True)

Entry point alternatives: `llamacontroller` script or `python -m llamacontroller.main` (need the editable install). `run.bat` is machine-specific (hardcoded conda python path).

**Must run from the project root** -- paths are relative (`./config`, `./data/llamacontroller.db`, `./logs`, `data/processes.json`).

## Verification

- `<python> -m pytest` runs `tests/`; config (including coverage) lives only in `pyproject.toml [tool.pytest.ini_options]`. Tests are hermetic (generated config, in-memory DB, no server/GPU). README's test commands are stale.
- `scripts/test_*.py` (e.g. `test_multi_gpu_unload.py`, `test_process_registry.py`) are manual asyncio smoke scripts, not pytest tests -- they init `ConfigManager()` + `ModelLifecycleManager` and print/assert. Run with the available python, e.g. `& <python> scripts/test_multi_gpu_unload.py`.
- Lint/format/typecheck: `ruff check src/ tests/`, `black src/ tests/`, `mypy src/` (configs in pyproject.toml). Black/ruff target py38 even though the dev env runs 3.14.
- No CI exists (README badge is stale). No pre-commit config.

## Quirks & gotchas

- **GPU detection has a mock path and a real path.** `gpu_detector.py` (`_run_nvidia_smi`) prepends `tests/mock/` to `PATH` when `tests/mock/nvidia-smi.bat` exists, so a fake `nvidia-smi` is used -- this allows mock testing on machines without an NVIDIA GPU. Without that file it calls the real `nvidia-smi` (real testing, only on a machine with an NVIDIA GPU; otherwise it raises `RuntimeError`). The `gpu_detection.mock_mode` / `mock_data_path` config keys are defined in `models/config.py` but not read by the detector -- the mock is triggered only by the `tests/mock/nvidia-smi.bat` file. `tests/mock/` is not currently present in the working tree; recreate it (with a `nvidia-smi.bat` emitting sample output) to mock-test on a GPU-less machine, and remove/rename it for real GPU tests.
- Multi-GPU (Phase 6) is only ~40% done: lifecycle manager has per-GPU instances but API/routing support is incomplete -- don't assume multi-GPU endpoints work.
- `config/llamacpp-config.yaml` hardcodes a local `llama-server.exe` path, GPU port mapping (gpu0: 8081, gpu1: 8088), and an internal `api_key`.
- **Secrets are committed in the repo**: `auth-config.yaml` has a plaintext password (README's `admin/admin123` is wrong) and `llamacpp-config.yaml` has an internal `api_key`. Never print, quote, or commit them; don't "fix" them without being asked.
- `.gitignore` ignores `config/*.yaml` (only `*.example.yaml` un-ignored) -- the present configs are untracked-by-design; this isn't a git repo here anyway.
- `run.py` / `main.py` bind `0.0.0.0:3000` with reload=True; CORS is `allow_origins=["*"]` + `allow_credentials=True` (permissive).
- `main.py` has a debug endpoint `/test-gpu-detection` with unauthenticated `print()` calls (leftover).
- First-run user sync: `main.py` lifespan syncs `auth-config.yaml` users into the SQLite DB; `scripts/init_db.py` does the same at setup time. Password changes in the DB are not overwritten by config sync (config only creates missing users).
- `data/processes.json` is the process registry (llama-server PIDs + recovery on startup) -- do not delete while models are running.
- README/SETUP docs overlap and disagree (env name, deps install path, stale test commands). Trust executable config over docs; verify against `pyproject.toml` and the actual `scripts/` directory.

## Task-safety rules for this repo

- Do not edit `bk/`, `build/`, `data/`, `logs/`, `llamacontroller.zip`, `opencode.lnk`, `*.bat` (machine-specific), `run.bat`, `queryid*.ps1/bat` -- artifacts/personal scripts.
- Do not edit `config/*.yaml` unless asked (contains secrets/machine-specific paths).
- Before claiming tests pass, run them.