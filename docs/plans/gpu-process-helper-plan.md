# Plan: Least-Privilege GPU Process Inspection Helper (Option 1)

## 1. Goal & Motivation

On Windows Server 2019 with NVIDIA GPUs in **TCC** mode, a non-admin service account (`VHAMASTER\OITCDWVINCIETL`) cannot read other users' GPU process names (`nvidia-smi` returns `[Insufficient Permissions]`) or owners (`tasklist`, `quser`, and `WTSQuerySessionInformationW` return Access Denied / `err=5`). Running the entire LlamaController web server and `llama-server.exe` as `SYSTEM` resolves this, but gives the web server and spawned inference processes unrestricted local privileges.

**Solution:** Split privileged GPU inspection from the web server:
- Keep **`llamacontroller`** (and `llama-server.exe`) running under the non-admin service account (`VHAMASTER\OITCDWVINCIETL`).
- Run a minimal, read-only **`SYSTEM` helper script** (no network listener, stdlib-only Python) that polls `nvidia-smi` + Windows WTS every few seconds and atomically writes a small JSON snapshot file.
- Update `GpuDetector` to read that snapshot when configured and fresh, falling back to direct `nvidia-smi` inspection if the snapshot is missing or stale.

---

## 2. Architecture & Trust Boundary

```text
[SYSTEM Scheduled Task (At startup, no network input)]
  scripts/gpu_process_helper.py
    ├─ nvidia-smi --query-gpu=index,uuid
    ├─ nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory
    └─ wtsapi32.dll (WTSEnumerateProcessesW + LookupAccountSidW + WTSQuerySessionInformationW)
          │
          │  atomic write (*.tmp -> os.replace)
          ▼
  data/gpu_processes.json   (Write: SYSTEM only | Read: OITCDWVINCIETL)
          │
          ▼
[Non-Admin Scheduled Task (VHAMASTER\OITCDWVINCIETL)]
  llamacontroller -> GpuDetector._query_gpu_processes()
    ├─ Reads snapshot if configured & age <= process_snapshot_max_age_seconds
    └─ Falls back to live nvidia-smi query if missing, invalid, or stale
```

---

## 3. Snapshot JSON Schema

File path is configurable (recommended: `data/gpu_processes.json`).

```json
{
  "version": 1,
  "updated_at": "2027-01-01T22:00:00+00:00",
  "processes": [
    {
      "gpu_index": 0,
      "pid": 17956,
      "process_name": "D:\\conda_envs\\win_scale_gpu\\python.exe",
      "used_memory": 1244,
      "user_id": "VHA19\\VHASLCShiJ"
    }
  ]
}
```

**Atomicity & Windows file locking:**
- Write to `<output>.tmp` in the same directory, flush, then swap with `os.replace(tmp, output)`.
- On Windows, `os.replace()` can briefly raise `PermissionError` if the reader has the file open; retry up to 3 times with a short sleep (e.g., 50 ms).

---

## 4. Planned Code Changes

### 4.1 New Helper Script: `scripts/gpu_process_helper.py`
- **Dependencies:** Python standard library only (`argparse`, `csv`, `ctypes`, `datetime`, `io`, `json`, `os`, `pathlib`, `shutil`, `subprocess`, `sys`, `time`) to minimize attack surface and avoid package/import dependencies.
- **CLI flags:**
  - `--output <path>` (required): destination JSON file path.
  - `--interval <seconds>` (default `5`): polling interval in seconds.
  - `--once`: collect and write one snapshot, then exit (useful for testing and validation).
- **Collection logic:**
  1. Run `nvidia-smi --query-gpu=index,uuid --format=csv,noheader,nounits` to map GPU UUID → index.
  2. Run `nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory --format=csv,noheader,nounits`.
  3. Snapshot all Windows processes via `WTSEnumerateProcessesW` (`wtsapi32.dll`):
     - Primary owner lookup: `pUserSid` → `LookupAccountSidW` (`DOMAIN\username`).
     - Fallback owner lookup (when `SessionId > 0` and `pUserSid` is null): `WTSQuerySessionInformationW` (`WTSDomainName` + `WTSUserName`).
     - Fallback process name: `pProcessName` from WTS if `nvidia-smi` ever omits it.
  4. Write the JSON snapshot atomically with UTC ISO-8601 `updated_at`.
- **Resilience:** Catch `subprocess.TimeoutExpired` / `CalledProcessError` / `OSError` per iteration, log to stderr, and continue polling so a transient driver hiccup never kills the task.

### 4.2 Config Model: `src/llamacontroller/models/config.py`
Add two optional fields to `GpuDetectionConfig` (backward-compatible defaults so existing configs work unchanged):

```python
process_snapshot_path: Optional[str] = Field(
    default=None,
    description="Path to JSON process snapshot written by the elevated GPU process helper",
)
process_snapshot_max_age_seconds: int = Field(
    default=30,
    ge=1,
    description="Maximum age in seconds before the process snapshot is treated as stale",
)
```

Example snippet for `config/llamacpp-config.yaml` (manual server config update; do not commit live secrets):
```yaml
gpu_detection:
  enabled: true
  memory_threshold_mb: 30
  process_snapshot_path: "data/gpu_processes.json"
  process_snapshot_max_age_seconds: 30
```

### 4.3 Detector Update: `src/llamacontroller/core/gpu_detector.py`
1. Update `GpuDetector.__init__` to accept:
   - `process_snapshot_path: Optional[Union[str, Path]] = None`
   - `process_snapshot_max_age_seconds: int = 30`
2. Add `_read_process_snapshot(self) -> Optional[List[GpuProcessInfo]]`:
   - Return `None` if `self.process_snapshot_path` is not set or does not exist.
   - Parse JSON and verify `version == 1` and `updated_at` is a valid ISO timestamp.
   - Check freshness: `(now_utc - updated_at).total_seconds() <= self.process_snapshot_max_age_seconds`.
   - If stale or unreadable, log a warning (so operators notice if the `SYSTEM` helper stops) and return `None`.
   - Convert `processes` list directly into `List[GpuProcessInfo]` without invoking `tasklist` or `psutil`.
3. Update `_query_gpu_processes(self)`:
   - In `mock_mode`, keep returning `None` (mock tests stay isolated from any snapshot file).
   - Otherwise, try `_read_process_snapshot()` first; if it returns a list (including an empty list `[]` when no processes are running on the GPUs), return it immediately.
   - If it returns `None`, fall back to the existing live `nvidia-smi` CSV query (and existing `psutil`/WTS fallbacks).

### 4.4 Lifecycle Wiring: `src/llamacontroller/core/lifecycle.py`
Pass the two new config fields when constructing `GpuDetector`:
```python
self.gpu_detector = GpuDetector(
    memory_threshold_mb=gpu_config.memory_threshold_mb,
    mock_mode=gpu_config.mock_mode,
    process_snapshot_path=gpu_config.process_snapshot_path,
    process_snapshot_max_age_seconds=gpu_config.process_snapshot_max_age_seconds,
)
```

### 4.5 Documentation: `docs/gpu-status-detection.md`
- Document the least-privilege `SYSTEM` helper setup, config keys, snapshot schema, and Task Scheduler configuration.

---

## 5. Testing Plan

Add focused unit tests in `tests/test_gpu_detection.py`:
1. **Fresh snapshot used:** With a valid recent snapshot file, `_query_gpu_processes()` returns its `GpuProcessInfo` entries (including `user_id` and full `process_name`) without calling `_run_smi_query`.
2. **Empty fresh snapshot respected:** A fresh snapshot with `"processes": []` returns `[]` (does not fall through to `nvidia-smi`).
3. **Stale snapshot ignored:** A snapshot older than `process_snapshot_max_age_seconds` returns `None` from `_read_process_snapshot()` and falls back to live `nvidia-smi`.
4. **Malformed / missing snapshot handled gracefully:** Invalid JSON, wrong `version`, or missing file returns `None` without raising.
5. **Mock mode isolation:** `mock_mode=True` ignores `process_snapshot_path` so existing mock-mode tests stay isolated from any snapshot file on disk.
6. **Helper script `--once` unit test:** Running `scripts/gpu_process_helper.py` with mocked `nvidia-smi` output and mocked WTS lookup produces a valid v1 JSON snapshot atomically.
7. **End-to-end mock test (Windows, no GPU required):** Using `scripts/fake_nvidia_smi` on `PATH` + `MOCK_GPU_STATE_DIR` with a live PID (`os.getpid()`), run `gpu_process_helper.py --once --output <tmp>/gpu_processes.json`, then run `GpuDetector(mock_mode=False, process_snapshot_path=<tmp>/gpu_processes.json).detect_gpus()` and assert the GPU status includes the expected PID, process name, memory, and resolved current Windows user.

Run targeted suite first, then full suite:
```powershell
& <python> -m pytest tests/test_gpu_detection.py -q --no-cov
& <python> -m pytest -q --no-cov
```

### 5.1 Manual Mock Testing on a GPU-less Machine

`tests/mock/mock_nvidia_smi.py` (invoked via `scripts/fake_nvidia_smi/nvidia-smi.bat`) already supports `--query-gpu=index,uuid` and `--query-compute-apps=gpu_uuid,pid,process_name,used_memory`, so the entire helper + server pipeline can be exercised locally without a real GPU:

1. **Terminal 1 — run the helper against the fake `nvidia-smi`:**
   ```powershell
   $env:PATH = "$PWD\scripts\fake_nvidia_smi;$env:PATH"
   $env:MOCK_LLAMA_PYTHON = "<python>"
   $env:MOCK_GPU_STATE_DIR = "$env:TEMP\mock_gpu"
   & <python> scripts\gpu_process_helper.py --output data\gpu_processes.json --interval 2
   ```
   *(Optional: set `$env:NVIDIA_SMI_MOCK_FILE = "$PWD\tests\mock\scenarios\all_occupied.txt"` to test occupied-by-others scenarios, or write a fake `<pid>.json` using a live PID such as `$PID` to verify real WTS username resolution.)*
2. **Verify `data\gpu_processes.json`:** Confirm `version`, `updated_at` (refreshing every 2 s), and `processes` entries look right.
3. **Terminal 2 — test `GpuDetector` / Web UI reading the snapshot:**
   With `mock_mode: false`, `process_snapshot_path: "data/gpu_processes.json"`, and `scripts\fake_nvidia_smi` on `PATH`, start `python run.py` and verify the dashboard and `/api/v1/gpus/status` display the snapshot's process names and users.
4. **Test staleness fallback:** Stop Terminal 1 (`Ctrl+C`), wait > `process_snapshot_max_age_seconds`, refresh the dashboard, and confirm a staleness warning is logged and detection falls back cleanly to live `nvidia-smi`.

---

## 6. Windows Server 2019 Deployment & Hardening

> **Superseded:** follow [GPU status detection](../gpu-status-detection.md#deployment-and-hardening-windows-server-2019) to deploy. The snapshot belongs in an admin-only folder, not in `data\`, and permissions must be set on the folder.

1. **Place the helper in an admin-only directory** (separate from user-writable folders), e.g.:
   `C:\ProgramData\LlamaControllerHelper\gpu_process_helper.py`
2. **Lock down NTFS permissions:**
   - `C:\ProgramData\LlamaControllerHelper\` and the Python executable directory: **Write/Modify for `SYSTEM` and `Administrators` only** (no write access for regular RDP users or `OITCDWVINCIETL`).
   - Snapshot output path (`D:\software\llamacontroller\data\gpu_processes.json`): **Write for `SYSTEM`**, **Read for `VHAMASTER\OITCDWVINCIETL`**.
3. **Create Task Scheduler task `llamacontroller-gpu-helper`:**
   - **General:** User = `SYSTEM`, **Run with highest privileges**.
   - **Triggers:** **At startup**.
   - **Actions:**
     - Program/script: `D:\conda_envs_jianlins\win_webdev\python.exe`
     - Arguments: `C:\ProgramData\LlamaControllerHelper\gpu_process_helper.py --output D:\software\llamacontroller\data\gpu_processes.json --interval 5`
   - **Settings:** Uncheck **Stop the task if it runs longer than**; enable **If the task fails, restart every 1 minute** (up to 3 times).
4. **Keep `llamacontroller` task under `VHAMASTER\OITCDWVINCIETL`** (non-admin) and add `process_snapshot_path` to `config/llamacpp-config.yaml`.

---

## 7. Verification Checklist

- [ ] Unit tests pass locally (`pytest`).
- [ ] On GPU server, `gpu_process_helper.py --once` under `SYSTEM` writes valid `data/gpu_processes.json` containing real PIDs, full executable paths, VRAM usage, and `DOMAIN\username`.
- [ ] `llamacontroller-gpu-helper` scheduled task runs continuously as `SYSTEM` and refreshes `updated_at` every ~5 seconds.
- [ ] `llamacontroller` running as `VHAMASTER\OITCDWVINCIETL` displays GPU process names and user IDs in the dashboard and `/api/v1/gpus/status` with zero `[Insufficient Permissions]` entries.
- [ ] Stopping `llamacontroller-gpu-helper` causes `GpuDetector` to log a staleness warning after 30 s and fall back cleanly without errors.
