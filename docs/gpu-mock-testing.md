# GPU Mock Testing Guide

This guide explains how to test GPU status detection on a machine without a real GPU.

> **Important**: The `gpu_detection.mock_mode` / `mock_data_path` config keys are currently **not** read by the detector. The mock only takes effect when `tests/mock/nvidia-smi.bat` exists—`GpuDetector` prepends `tests/mock/` to `PATH`, so the fake `nvidia-smi` is invoked. To test with a real GPU, move/rename that file. To switch scenarios, use the environment variable `NVIDIA_SMI_MOCK_FILE` (pointing to a file under `tests/mock/scenarios/`); see `tests/mock/README.md` for details. The steps below that enable the mock via the `mock_mode` config are outdated.

## Stateful Mock (Simulating llama-server GPU Memory Usage)

`tests/mock/fake_llama_server.py` and `tests/mock/llama-server.bat` provide a fake llama-server. When `MOCK_GPU_STATE_DIR` is set, the fake `nvidia-smi` overlays the memory used by running fake llama-server processes on top of the base output (`gpu_output.txt`: four 48GB GPUs) and lists them in the process table, so you can see the GPU status change as models are loaded/unloaded in the Web UI:

```powershell
$env:MOCK_GPU_STATE_DIR = "$env:TEMP\mock_gpu"   # Set before starting the app
$env:MOCK_LLAMA_MEMORY_MB = "22528"              # Memory used per model (MiB, default 22528)
```

An individual model can set `mock-memory-mb` in `cli_params` (fake server only). When loaded across multiple GPUs, memory is split evenly; memory is released automatically when the process exits.

`scripts/check_gpu_process_ids.py` can be used to inspect detected GPU process IDs. nvidia-smi parsing handles `N/A` in the GI/CI columns (non-MIG mode) and the `C+G` type.

## Configuration

### Enabling Mock Mode

Set in `config/llamacpp-config.yaml`:

```yaml
gpu_detection:
  enabled: true
  memory_threshold_mb: 30  # Memory threshold (MB) above which a GPU is considered occupied
  mock_mode: true  # Enable mock mode, using simulated data instead of the real nvidia-smi
  mock_data_path: "tests/mock/gpu_output.txt"  # Path to the mock data file
```

### Mock Data File

The system uses `tests/mock/gpu_output.txt` as the default mock data. This file contains simulated nvidia-smi output:

- **GPU 0**: 1MiB memory used (below the 30MB threshold) → shown as **Idle**
- **GPU 1**: 363MiB memory used (above the 30MB threshold) → shown as **Occupied**

## Testing Different Scenarios

The `tests/mock/scenarios/` directory contains various test scenarios:

### 1. mixed_status.txt
- GPU 0: Idle (1MiB)
- GPU 1: Occupied (363MiB)

### 2. all_idle.txt
- GPU 0: Idle (1MiB)
- GPU 1: Idle (2MiB)

### 3. all_occupied.txt
- GPU 0: Occupied (20480MiB)
- GPU 1: Occupied (18432MiB)

### 4. single_gpu.txt
- GPU 0: Idle (1MiB)
- Only one GPU

## Switching Test Scenarios

To use a different scenario, edit `config/llamacpp-config.yaml`:

```yaml
mock_data_path: "tests/mock/scenarios/all_occupied.txt"
```

Then restart the server.

## Starting the Server

### Method 1: Start directly (recommended for mock mode)
```powershell
python run.py
```

### Method 2: Use the PowerShell start script (recommended for Windows)
```powershell
.\start_with_mock_gpu.ps1
```

This script automatically adds the mock directory to PATH and starts the app.

### Method 3: Manually add the mock to PATH (advanced users)

If you want to control the PATH setup manually, you can do this:

**Windows Command Prompt:**
```cmd
set PATH=%cd%\tests\mock;%PATH%
python run.py
```

**PowerShell:**
```powershell
$env:PATH = "$(Get-Location)\tests\mock;$env:PATH"
python run.py
```

**Linux/macOS:**
```bash
export PATH="$(pwd)/tests/mock:$PATH"
python run.py
```

This method temporarily modifies PATH for the duration of the run, so the system finds the mock `nvidia-smi.bat` instead of the real nvidia-smi.

## Verifying GPU Status

1. After starting the server, visit http://localhost:3000
2. Log in to the dashboard
3. Look at the "GPU Status" section

### Expected Display (using the default gpu_output.txt)

- **GPU 0**: 
  - Status: gray background
  - Label: "Idle"
  - Memory: 1MiB / 46068MiB

- **GPU 1**: 
  - Status: yellow background ⚠️
  - Label: "Occupied"
  - Info: "Occupied by someone else"
  - Memory: 363MiB / 46068MiB

## Log Verification

On startup you should see the following logs:

```
GPU Detector initialized: threshold=30MB, mock_mode=True
ModelLifecycleManager initialized with multi-GPU support
```

When accessing the dashboard, you should no longer see the "nvidia-smi not found" error.

## Switching Back to Real GPU Mode

On a machine with a real GPU, change the config back:

```yaml
gpu_detection:
  enabled: true
  memory_threshold_mb: 30
  mock_mode: false  # Disable mock mode
  mock_data_path: "tests/mock/gpu_output.txt"
```

## Troubleshooting

### Problem: "nvidia-smi not found" is still shown

**Cause**: With `mock_mode: false`, the system tries to run the real nvidia-smi

**Solution**: Make sure `mock_mode: true` is set in the config file

### Problem: GPU 1 is not shown as Occupied

**Cause**: The wrong mock data file may be in use

**Solution**: 
1. Check that the `mock_data_path` path is correct
2. Check that the file contains high memory usage data for GPU 1
3. Confirm the `memory_threshold_mb` setting (default 30MB)

### Problem: All GPUs are shown as Idle

**Cause**: `memory_threshold_mb` is set too high

**Solution**: Lower the threshold, for example to 30MB
