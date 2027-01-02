# GPU Status Detection Documentation

## Overview

The GPU status detection feature lets LlamaController monitor the usage state of NVIDIA GPUs in real time, helping users see which GPUs are available for loading models and which are occupied by other processes.

## Features

### 1. GPU State Classification

The system classifies each GPU into one of three states:

- **IDLE**: GPU memory usage is below the threshold (default 30MB); safe to use for loading a new model
- **MODEL_LOADED**: The GPU is used by a model loaded by the controller; memory usage exceeds the threshold
- **OCCUPIED_BY_OTHERS**: The GPU is used by other programs; memory usage exceeds the threshold

### 2. State Determination Logic

```
If GPU memory usage > threshold:
    If the controller has a model mapping for this GPU:
        state = MODEL_LOADED
    Otherwise:
        state = OCCUPIED_BY_OTHERS
Otherwise:
    state = IDLE
```

### 3. Configuration Options

Configure in `config/llamacpp-config.yaml`:

```yaml
gpu_detection:
  enabled: true                    # Enable GPU detection
  memory_threshold_mb: 30          # Memory threshold (MB)
  mock_mode: false                 # Test mode
  mock_data_path: "data/gpu.txt"   # Test data path
  process_snapshot_path: null      # Snapshot from the GPU process helper (optional)
  process_snapshot_max_age_seconds: 30  # Older snapshots are ignored
```

### 4. Mock Mode

Used to test the feature in environments without an NVIDIA GPU or nvidia-smi:

```yaml
gpu_detection:
  enabled: true
  mock_mode: true
  mock_data_path: "data/gpu.txt"
```

## Architecture

### Core Modules

#### 1. GpuDetector (`src/llamacontroller/core/gpu_detector.py`)

The core detection module, responsible for:
- Running the nvidia-smi command to get GPU information
- Parsing GPU memory usage and process information. Per-process info is read from `nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory` (with `--query-gpu=index,uuid` to map UUIDs to indexes); rows with unreported memory (`[N/A]`) are kept with 0 MiB. If the CSV query fails, or in mock mode, it falls back to parsing the nvidia-smi table.
- Permissions: when nvidia-smi reports `[Insufficient Permissions]` for a process name, the name is read with `psutil` instead. When `tasklist` hides the owner, the user logged on to the process's Windows session is shown (a `runas` process is attributed to the session's user; session 0 services stay unknown). Exact owners of other users' processes need an elevated server: "Run as administrator", or a scheduled task with "Run with highest privileges". Membership in Administrators alone is not enough under UAC. To keep the server non-admin, use the [GPU process helper](#gpu-process-helper-least-privilege) instead.
- Maintaining the GPU-to-model mapping
- Determining GPU state from the memory threshold

Key methods:
```python
# Detect the state of all GPUs
detect_gpus() -> List[GpuStatus]

# Set a model mapping
set_model_mapping(gpu_id, model_name)

# Clear a model mapping
clear_model_mapping(gpu_id)

# Get the GPU count
get_gpu_count() -> int
```

#### 2. Data Models (`src/llamacontroller/models/gpu.py`)

Defines the API response models:
- `GpuState`: GPU state enum
- `GpuStatusResponse`: Status of a single GPU
- `AllGpuStatusResponse`: Status of all GPUs
- `GpuProcessInfoResponse`: GPU process information
- `GpuDetectionConfigResponse`: Detection configuration information

#### 3. Lifecycle Manager Integration (`src/llamacontroller/core/lifecycle.py`)

Added methods:
```python
# Detect GPU hardware state
detect_gpu_hardware() -> List[GpuStatus]

# Get the GPU detection configuration
get_gpu_detection_config() -> GpuDetectionConfigResponse
```

## GPU Process Helper (Least Privilege)

On a Windows server with GPUs in TCC mode, a non-admin account cannot see other users' process names or owners. Rather than running LlamaController and `llama-server.exe` elevated, run [`scripts/gpu_process_helper.py`](../scripts/gpu_process_helper.py) as `SYSTEM`. It is a standard-library-only script with no network listener that polls `nvidia-smi` and Windows WTS and atomically writes a JSON file, which the non-admin server reads.

```text
--output <path>       destination JSON file (required)
--interval <seconds>  polling interval (default 5)
--once                write one snapshot and exit (non-zero exit code on failure)
```

### Server configuration

```yaml
gpu_detection:
  process_snapshot_path: "C:/ProgramData/LlamaControllerHelper/snapshot/gpu_processes.json"
  process_snapshot_max_age_seconds: 90
```

Keep the maximum age at about three times the helper's `--interval` (30 seconds in the task below). If it is not longer than the interval, snapshots regularly count as stale. A longer interval also means a new process can take that long to appear.

Restart the server after changing it. While the snapshot is fresh it is the only source of process information; an empty `processes` list means no GPU processes. If it is missing, invalid, or older than the maximum age, a warning is logged and the server queries `nvidia-smi` itself. GPU memory and utilization always come from the server's own `nvidia-smi` call, and `mock_mode: true` ignores the snapshot.

### Snapshot format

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
      "user_id": "DOMAIN\\username"
    }
  ]
}
```

`used_memory` is in MiB (0 if unreported) and `user_id` is `null` if unknown.

### Deployment and hardening (Windows Server 2019)

Anything `SYSTEM` executes or writes must not be modifiable by other accounts.

1. From an elevated PowerShell, create an admin-only directory and a snapshot subfolder the service account can only read:
   ```powershell
   $dir = "C:\ProgramData\LlamaControllerHelper"
   New-Item -ItemType Directory -Force "$dir\snapshot"
   icacls $dir /inheritance:r /grant:r "SYSTEM:(OI)(CI)F" "BUILTIN\Administrators:(OI)(CI)F"
   icacls "$dir\snapshot" /grant "<DOMAIN\service-account>:(OI)(CI)RX"
   Copy-Item scripts\gpu_process_helper.py $dir
   icacls "$dir\*"   # review: no write access for anyone else
   ```
   If `$dir` already existed, check its owner and remove any other explicit permissions. Set permissions on the folder, not the JSON file: each update replaces the file, which then takes the folder's permissions. Do not write the snapshot into LlamaController's `data` directory on a server: the service account can modify it, so it could redirect the `SYSTEM` writes elsewhere.
2. Make sure the Python installation used by the task is writable only by `SYSTEM` and `Administrators` (review with `icacls <python-folder>`), and that `nvidia-smi` is on the system `PATH`, not just your user `PATH`. Repeat the copy step after updating the script.
3. [Set up the scheduled task](#set-up-the-scheduled-task).
4. Add `process_snapshot_path` to the [server configuration](#server-configuration) and keep the LlamaController task under the non-admin service account.

### Set up the scheduled task

Create `llamacontroller-gpu-helper` with **either** PowerShell or the Task Scheduler window.

#### Option A: PowerShell (elevated)

Set `$python` to the full path of `python.exe` on the server:

```powershell
$python = "D:\conda_envs_jianlins\win_webdev\python.exe"
$dir = "C:\ProgramData\LlamaControllerHelper"

$action = New-ScheduledTaskAction -Execute $python -WorkingDirectory $dir `
    -Argument "-I $dir\gpu_process_helper.py --output $dir\snapshot\gpu_processes.json --interval 30"
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName "llamacontroller-gpu-helper" -Action $action `
    -Trigger $trigger -Principal $principal -Settings $settings
Start-ScheduledTask -TaskName "llamacontroller-gpu-helper"
```

`-ExecutionTimeLimit 0` matters: by default Task Scheduler stops a task after 3 days.

#### Option B: Task Scheduler window

Run `taskschd.msc` as administrator, choose **Create Task** (not *Create Basic Task*), and set:

| Tab | Setting | Value |
|---|---|---|
| General | Name | `llamacontroller-gpu-helper` |
| General | Change User or Group | `SYSTEM` |
| General | Run with highest privileges | checked |
| Triggers | New, Begin the task | **At startup** |
| Actions | Program/script | full path to `python.exe` |
| Actions | Add arguments | `-I C:\ProgramData\LlamaControllerHelper\gpu_process_helper.py --output C:\ProgramData\LlamaControllerHelper\snapshot\gpu_processes.json --interval 30` |
| Actions | Start in | `C:\ProgramData\LlamaControllerHelper` (no quotes) |
| Conditions | Start the task only if the computer is on AC power | unchecked |
| Settings | If the task fails, restart every | 1 minute, up to 3 times |
| Settings | Stop the task if it runs longer than | **unchecked** |
| Settings | If the task is already running | Do not start a new instance |

Click **OK**, then right-click the task and choose **Run**. The trigger only fires at the next boot.

`-I` makes Python ignore `PYTHON*` environment variables and user packages.

#### Verify

```powershell
Get-ScheduledTask -TaskName "llamacontroller-gpu-helper" | Select-Object State   # Running
$json = "C:\ProgramData\LlamaControllerHelper\snapshot\gpu_processes.json"
Get-Content $json
Start-Sleep 35; Get-Content $json   # updated_at has advanced
```

Restart the LlamaController task, then check that the dashboard and `/api/v1/gpus/status` show process names and users for occupied GPUs. Stopping the helper should produce a staleness warning in the server log once the maximum age (90 seconds) has passed.

#### Troubleshooting and maintenance

The task discards the helper's error output. To see errors, stop the task and run one poll from an elevated PowerShell (this runs as you, not as `SYSTEM`):

```powershell
& $python -I "$dir\gpu_process_helper.py" --output "$dir\snapshot\gpu_processes.json" --once
```

| Symptom | Check |
|---|---|
| Task is `Ready`, not `Running` | `Get-ScheduledTaskInfo llamacontroller-gpu-helper` shows `LastTaskResult`; check the Python and script paths |
| Task is `Running` but no JSON file | `nvidia-smi` is on the system `PATH`; run the command above |
| Server logs `Cannot read GPU process snapshot` | `process_snapshot_path` matches `--output`; the service account has read access to `snapshot` |
| Server logs `is stale` | The helper task is running |

After updating the script, or to remove the helper:

```powershell
# Update (from the project root)
Stop-ScheduledTask -TaskName "llamacontroller-gpu-helper"
Copy-Item scripts\gpu_process_helper.py C:\ProgramData\LlamaControllerHelper -Force
Start-ScheduledTask -TaskName "llamacontroller-gpu-helper"

# Remove (also delete process_snapshot_path from the server config)
Unregister-ScheduledTask -TaskName "llamacontroller-gpu-helper"
```

Task Scheduler's restart-on-failure setting does not reliably react to a program that exits with an error, so check the task state if snapshots go stale. The helper itself keeps polling after `nvidia-smi` errors.

#### If LlamaController currently runs as `SYSTEM`

In the server's task, change the user to the service account, select **Run whether user is logged on or not**, and uncheck **Run with highest privileges**. The account needs the *Log on as a batch job* right, and write access to the project's `data` and `logs` folders, including files previously created by `SYSTEM`. Stop the task and its `llama-server.exe` processes before switching.

### Local testing without a GPU

From the project root, run the helper against the fake `nvidia-smi`:

```powershell
$env:PATH = "$PWD\scripts\fake_nvidia_smi;$env:PATH"
$env:MOCK_LLAMA_PYTHON = "<python>"
$env:MOCK_GPU_STATE_DIR = "$env:TEMP\mock_gpu"
& <python> scripts\gpu_process_helper.py --output data\gpu_processes.json --interval 2
```

Then start the server with the same `PATH`, `mock_mode: false`, and `process_snapshot_path: "data/gpu_processes.json"`.

## API Endpoints

### 1. Get GPU Status

```
GET /gpu/status
```

Returns the current status of all GPUs.

**Example response:**
```json
{
  "gpus": [
    {
      "index": 0,
      "state": "idle",
      "model_name": null,
      "process_info": null,
      "select_enabled": true,
      "memory_used": 1,
      "memory_total": 46068
    },
    {
      "index": 1,
      "state": "model_loaded",
      "model_name": "llama-2-7b",
      "process_info": null,
      "select_enabled": true,
      "memory_used": 7500,
      "memory_total": 46068
    }
  ]
}
```

### 2. Get GPU Count

```
GET /gpu/count
```

Returns the number of available GPUs.

**Example response:**
```json
{
  "count": 2
}
```

### 3. Get Detection Configuration

```
GET /gpu/config
```

Returns the GPU detection configuration.

**Example response:**
```json
{
  "enabled": true,
  "memory_threshold_mb": 30,
  "mock_mode": false,
  "gpu_count": 2,
  "detection_available": true
}
```

## Usage Examples

### Calling from a Python Script

```python
from llamacontroller.core.gpu_detector import GpuDetector

# Initialize the detector
detector = GpuDetector(
    memory_threshold_mb=30,
    mock_mode=False
)

# Detect GPU status
gpu_statuses = detector.detect_gpus()

for status in gpu_statuses:
    print(f"GPU {status.index}: {status.state.value}")
    print(f"  Memory: {status.memory_used}/{status.memory_total}MiB")
    if status.model_name:
        print(f"  Model: {status.model_name}")
```

### Calling the API

```bash
# Log in to get a session
curl -X POST http://localhost:3000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "admin"}' \
  -c cookies.txt

# Get GPU status
curl -X GET http://localhost:3000/gpu/status \
  -b cookies.txt
```

## Testing

### 1. Unit Tests

Run the GPU detector test:
```bash
python scripts/test_gpu_detection.py
```

### 2. API Tests

Run the GPU API endpoint test:
```bash
python scripts/test_gpu_api.py
```

**Note:** The API test requires the server to be running.

## Troubleshooting

### nvidia-smi Not Found

If the system reports that nvidia-smi cannot be found:

1. Check that the NVIDIA driver is installed
2. Confirm that nvidia-smi is in the system PATH
3. Or enable mock mode for testing

### GPU Detection Fails

The system automatically falls back to CPU mode:
```json
{
  "gpus": [
    {
      "index": -1,
      "state": "idle",
      "model_name": null,
      "select_enabled": true,
      "memory_used": 0,
      "memory_total": 0
    }
  ]
}
```

### Mock Data Format

`data/gpu.txt` should contain the complete output of nvidia-smi. You can get it with the following command:

```bash
nvidia-smi > data/gpu.txt
```

## Integration Notes

### Update the Mapping When a Model Loads

When a model is loaded through the controller, call:
```python
lifecycle.gpu_detector.set_model_mapping(gpu_id, model_name)
```

### Clear the Mapping When a Model Unloads

When a model is unloaded, call:
```python
lifecycle.gpu_detector.clear_model_mapping(gpu_id)
```

### Web UI Integration

The Web UI can poll the `/gpu/status` endpoint periodically to update the GPU status display; a polling interval of 2-5 seconds is recommended.

## Performance Considerations

- nvidia-smi typically runs in < 100ms
- Limit the API call frequency to avoid overly frequent detection
- Mock mode performs better and suits development and test environments

## Future Enhancements

1. **Real-time updates**: Push GPU state changes over WebSocket
2. **History**: Record GPU usage history for analysis and optimization
3. **Alerts**: Raise alerts when GPU temperature is too high or memory is low
4. **Multi-GPU scheduling**: Intelligently pick the best GPU for loading a model
5. **AMD GPU support**: Extend support to AMD GPUs (rocm-smi)

## Related Documents

- [Design Document](../design/07-gpu-status-detection.md)
- [Multi-GPU Support](./user-manual-05-multi-gpu.md)
- [API Documentation](./user-manual-04-api.md)

## Version History

- **v0.1.0** (2024-11): Initial implementation
  - NVIDIA GPU status detection
  - Mock mode support
  - REST API endpoints
  - Basic state determination logic
