# Mock nvidia-smi for Testing

This directory contains a mock nvidia-smi script and test data for testing GPU detection.

## File Descriptions

### nvidia-smi.bat
A mock nvidia-smi command script for testing on machines without a real NVIDIA GPU.

### gpu_output.txt
Default nvidia-smi output data (four 48GB GPUs, i.e. 49152 MiB; GPUs 1 and 3 have a small amount of memory in use).

### mock_nvidia_smi.py (stateful mode, Windows only)
When `MOCK_GPU_STATE_DIR` is set, `nvidia-smi.bat` overlays the memory used by running mock
llama-server instances on top of the base output and lists them in the process table, so you can
observe how the WebUI reacts.

```powershell
$env:MOCK_GPU_STATE_DIR = "$env:TEMP\mock_gpu"   # Set before starting the app
$env:MOCK_LLAMA_MEMORY_MB = "22528"              # Memory used per model (MiB, default 22528 = 22GB)
```

An individual model can set `mock-memory-mb: 30000` in `cli_params` (mock server only; the real
llama-server does not support this parameter). When a model is loaded on multiple GPUs, memory is
split evenly. Memory is released automatically after the process exits (including when it is
force-killed). The process table and memory figures are unchanged when `MOCK_GPU_STATE_DIR` is
not set.

### CSV queries
Both fake `nvidia-smi.bat` files also answer the two queries the detector makes when `mock_mode`
is `false`, in the real `noheader,nounits` format (UUIDs are made up):

```powershell
nvidia-smi --query-gpu=index,uuid --format=csv,noheader,nounits
# 0, GPU-00000000-0000-0000-0000-000000000000
nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory --format=csv,noheader,nounits
# one line per row of the process table
```

Other `--query-...` arguments exit with an error.

### scenarios/
Data files for different test scenarios:

- **all_idle.txt** - All GPUs idle (memory usage < 30MB)
- **all_occupied.txt** - All GPUs occupied, with process information
- **mixed_status.txt** - Mixed state: GPU 0 idle, GPU 1 occupied
- **single_gpu.txt** - Single-GPU scenario, showing multiple processes using it

## Switching with `mock_mode` (Windows)

`gpu_detection.mock_mode` in `config/llamacpp-config.yaml` selects what the controller runs.

| `mock_mode` | llama-server | nvidia-smi |
|-------------|--------------|------------|
| `true` | `tests\mock\llama-server.bat` (`executable_path` is ignored) | `tests\mock\nvidia-smi.bat`, 4 GPUs |
| `false` | `executable_path` | the one found on `PATH` |

To exercise the `false` code path without a GPU, use the fakes under `scripts`. Set:

```yaml
llama_cpp:
  executable_path: "scripts\\fake_llama_server\\llama-server.bat"
  gpu_detection:
    mock_mode: false
```

Then start the app from the project root:

```powershell
$env:PATH = "$PWD\scripts\fake_nvidia_smi;$env:PATH"   # 3 GPUs
$env:MOCK_GPU_STATE_DIR = "$env:TEMP\mock_gpu"          # optional: show loaded-model memory
python run.py
```

On a real GPU machine, set `executable_path` back to the real `llama-server.exe` and leave
`scripts\fake_nvidia_smi` off `PATH`.

Model files: `mock_mode: true` accepts `.gguf` paths that don't exist. `mock_mode: false` requires
every path in `models-config.yaml` to exist, so without the real models point them at empty
`.gguf` files.

## Usage

### Method 1: Temporarily add to PATH (recommended for testing)

In a Windows Command Prompt or PowerShell:

```cmd
# Prepend the mock directory to PATH (effective for the current session)
set PATH=C:\Users\VHASLCShiJ\Projects\VSCodeProjects\llamacontroller\tests\mock;%PATH%

# Verify that the mock nvidia-smi is in effect
nvidia-smi

# Run the test
python scripts/test_gpu_detection.py
```

PowerShell:
```powershell
# Prepend the mock directory to PATH
$env:PATH = "C:\Users\VHASLCShiJ\Projects\VSCodeProjects\llamacontroller\tests\mock;$env:PATH"

# Verify
nvidia-smi

# Run the test
python scripts/test_gpu_detection.py
```

### Method 2: Switch test scenarios with an environment variable

```cmd
# Use a specific test scenario
set NVIDIA_SMI_MOCK_FILE=C:\Users\VHASLCShiJ\Projects\VSCodeProjects\llamacontroller\tests\mock\scenarios\all_idle.txt
nvidia-smi

# Switch to another scenario
set NVIDIA_SMI_MOCK_FILE=C:\Users\VHASLCShiJ\Projects\VSCodeProjects\llamacontroller\tests\mock\scenarios\all_occupied.txt
nvidia-smi
```

### Method 3: Use mock mode in code

The GpuDetector class itself supports mock mode:

```python
from llamacontroller.core.gpu_detector import GpuDetector

# Option 1: Use mock mode with a specified data file
detector = GpuDetector(
    memory_threshold_mb=30,
    mock_mode=True,
    mock_data_path="tests/mock/scenarios/all_idle.txt"
)

# Option 2: Use the real nvidia-smi (which will invoke our mock script)
# Requires tests/mock to have been added to PATH
detector = GpuDetector(memory_threshold_mb=30)

# Detect GPUs
statuses = detector.detect_gpus()
for status in statuses:
    print(f"GPU {status.index}: {status.state.value}")
```

## Test Scenario Descriptions

### 1. all_idle.txt
```
GPU 0: 1MiB used (idle)
GPU 1: 2MiB used (idle)
```
Expected result: both GPUs should show as IDLE and both can be selected.

### 2. all_occupied.txt
```
GPU 0: 8192MiB used (python.exe, PID 12345)
GPU 1: 12288MiB used (llama-server.exe, PID 23456)
```
Expected result: both GPUs should show as OCCUPIED_BY_OTHERS, cannot be selected, and show process information.

### 3. mixed_status.txt
```
GPU 0: 1MiB used (idle)
GPU 1: 363MiB used (occupied, no process information)
```
Expected result: GPU 0 is idle and selectable; GPU 1 is occupied and not selectable.

### 4. single_gpu.txt
```
GPU 0: 1024MiB used (dwm.exe + chrome.exe)
```
Expected result: the single GPU is occupied, with multiple processes shown.

## Quick Test Script Example

Create a test script to verify all scenarios:

```python
# test_all_scenarios.py
import os
from pathlib import Path
from llamacontroller.core.gpu_detector import GpuDetector

scenarios = [
    "all_idle.txt",
    "all_occupied.txt", 
    "mixed_status.txt",
    "single_gpu.txt"
]

base_path = Path("tests/mock/scenarios")

for scenario in scenarios:
    print(f"\n{'='*60}")
    print(f"Testing scenario: {scenario}")
    print('='*60)
    
    detector = GpuDetector(
        memory_threshold_mb=30,
        mock_mode=True,
        mock_data_path=str(base_path / scenario)
    )
    
    statuses = detector.detect_gpus()
    
    for status in statuses:
        print(f"\nGPU {status.index}:")
        print(f"  State: {status.state.value}")
        print(f"  Memory: {status.memory_used}/{status.memory_total} MiB")
        print(f"  Selectable: {status.select_enabled}")
        if status.model_name:
            print(f"  Model: {status.model_name}")
        if status.process_info:
            print(f"  Processes:")
            for proc in status.process_info:
                print(f"    - PID {proc.pid}: {proc.process_name} ({proc.used_memory} MiB)")
```

Run the test:
```bash
python test_all_scenarios.py
```

## Notes

1. **PATH precedence**: Make sure the mock directory comes before the system nvidia-smi, otherwise the real nvidia-smi will be called
2. **Temporary**: `set PATH=...` only takes effect in the current command window and is lost when the window is closed
3. **After testing**: Remember to remove the mock directory from PATH, or close the command window used for testing
4. **Verification**: Use `where nvidia-smi` (CMD) or `Get-Command nvidia-smi` (PowerShell) to see which version is actually being called

## Restoring the Real nvidia-smi

To go back to using the real nvidia-smi:

```cmd
# Close the current command window, or
# open a new command window (without the temporary PATH set)

# Or explicitly reset PATH (complicated, not recommended)
```

The simplest way is to close the test window and open a new one to return to normal.
