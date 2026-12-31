# Quick Start: Testing with the Mock nvidia-smi

## The Simplest Way to Test (3 Steps)

### 1️⃣ Open a command prompt and temporarily add the mock to PATH

```cmd
cd C:\Users\VHASLCShiJ\Projects\VSCodeProjects\llamacontroller
set PATH=%CD%\tests\mock;%PATH%
```

### 2️⃣ Verify the mock is active

```cmd
nvidia-smi
```

You should see simulated GPU output (2 NVIDIA A40s, one idle and one occupied).

### 3️⃣ Run the tests

```cmd
# Run the comprehensive test (covers all scenarios)
python tests/test_all_scenarios.py

# Or run the existing GPU detection test
python scripts/test_gpu_detection.py
```

## Testing Different Scenarios

### Switch scenarios using an environment variable:

```cmd
# Test the all-GPUs-idle scenario
set NVIDIA_SMI_MOCK_FILE=%CD%\tests\mock\scenarios\all_idle.txt
nvidia-smi
python scripts/test_gpu_detection.py

# Test the all-GPUs-occupied scenario
set NVIDIA_SMI_MOCK_FILE=%CD%\tests\mock\scenarios\all_occupied.txt
nvidia-smi
python scripts/test_gpu_detection.py

# Test the mixed-status scenario
set NVIDIA_SMI_MOCK_FILE=%CD%\tests\mock\scenarios\mixed_status.txt
nvidia-smi
python scripts/test_gpu_detection.py

# Clear the environment variable to restore the default scenario
set NVIDIA_SMI_MOCK_FILE=
```

## Using in Code

No need to modify PATH; use mock mode directly in code:

```python
from llamacontroller.core.gpu_detector import GpuDetector

# Create a detector that uses mock data
detector = GpuDetector(
    memory_threshold_mb=30,
    mock_mode=True,
    mock_data_path="tests/mock/scenarios/all_idle.txt"
)

# Detect GPUs
statuses = detector.detect_gpus()
for status in statuses:
    print(f"GPU {status.index}: {status.state.value}")
```

## Restoring After Testing

Close the current command window or open a new one to return to normal (the temporary PATH setting expires automatically).

## PowerShell Users

```powershell
# Set PATH
cd C:\Users\VHASLCShiJ\Projects\VSCodeProjects\llamacontroller
$env:PATH = "$PWD\tests\mock;$env:PATH"

# Verify
nvidia-smi

# Run the tests
python tests/test_all_scenarios.py

# Switch scenarios
$env:NVIDIA_SMI_MOCK_FILE = "$PWD\tests\mock\scenarios\all_idle.txt"
nvidia-smi
```

## FAQ

**Q: What if I see real GPU output after running nvidia-smi?**

A: The system's nvidia-smi has higher priority in PATH. Make sure to use the full command:

```cmd
set PATH=C:\Users\VHASLCShiJ\Projects\VSCodeProjects\llamacontroller\tests\mock;%PATH%
```

Note that the mock path comes **before** `%PATH%`.

**Q: How do I confirm which nvidia-smi is being used?**

A: Use the `where nvidia-smi` command:

```cmd
where nvidia-smi
```

The first line should show the path to the mock directory.

**Q: How do I restore things after testing?**

A: The simplest way is to close the current command window and open a new one. The temporary PATH setting does not carry over to new windows.

## More Information

See `tests/mock/README.md` for detailed documentation.
