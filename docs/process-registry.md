# Process Registry Management

## Overview

The process registry system provides persistent tracking and management of llama-server processes. Process information is recovered even after LlamaController restarts, and orphaned processes can be detected and cleaned up.

## Features

### 1. Persistent Process Tracking

- Automatically records detailed information for each llama-server process (PID, model info, GPU ID, port, etc.)
- Persists registry information in a JSON file (`data/processes.json`)
- Supports atomic file writes to ensure data integrity

### 2. Crash Recovery

- Automatically recovers registered process information when LlamaController starts
- Verifies whether each process is still running
- Automatically cleans up invalid registry entries

### 3. Orphaned Process Detection

- Automatically detects llama-server processes not tracked by LlamaController
- Provides an API endpoint to clean up orphaned processes manually

### 4. Process Verification

- Verifies in real time whether a process is still running
- Confirms whether the process is a llama-server process

## API Endpoints

### Get Process Registry

**Endpoint**: `GET /api/v1/process-registry`

**Description**: Get information about all registered processes

**Example response**:
```json
{
  "processes": {
    "0": {
      "pid": 12345,
      "model_id": "llama-7b",
      "model_name": "Llama 2 7B",
      "model_path": "/path/to/model.gguf",
      "gpu_id": "0",
      "port": 8080,
      "started_at": "2025-11-16T15:00:00Z",
      "command_line": ["llama-server", "-m", "/path/to/model.gguf", ...],
      "status": "running"
    }
  }
}
```

### Clean Up Orphaned Processes

**Endpoint**: `POST /api/v1/cleanup-orphaned`

**Description**: Detect and clean up orphaned llama-server processes

**Parameters**:
- `force` (bool, optional): Whether to use SIGKILL immediately. Defaults to false (tries SIGTERM first)

**Example response**:
```json
{
  "success": true,
  "orphaned_pids": [12346, 12347],
  "killed_count": 2,
  "message": "Cleaned up 2 orphaned processes"
}
```

## Usage Examples

### Python Example

```python
import requests

# Set the API base URL and authentication
base_url = "http://localhost:8000"
headers = {"Authorization": "Bearer YOUR_TOKEN"}

# Get the process registry
response = requests.get(f"{base_url}/api/v1/process-registry", headers=headers)
processes = response.json()["processes"]

for gpu_id, process in processes.items():
    print(f"GPU {gpu_id}: PID {process['pid']}, Model {process['model_name']}")

# Clean up orphaned processes
response = requests.post(
    f"{base_url}/api/v1/cleanup-orphaned",
    params={"force": False},
    headers=headers
)
result = response.json()
print(f"Cleaned up {result['killed_count']} orphaned processes")
```

### cURL Examples

```bash
# Get the process registry
curl -X GET "http://localhost:8000/api/v1/process-registry" \
  -H "Authorization: Bearer YOUR_TOKEN"

# Clean up orphaned processes (graceful mode)
curl -X POST "http://localhost:8000/api/v1/cleanup-orphaned?force=false" \
  -H "Authorization: Bearer YOUR_TOKEN"

# Force cleanup of orphaned processes
curl -X POST "http://localhost:8000/api/v1/cleanup-orphaned?force=true" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

## Testing

Verify the functionality with automated tests (`scripts/test_process_registry.py` has been removed):

```bash
python -m pytest tests/test_lifecycle.py
```

Related test coverage: process registration and recovery, re-adopting already-running processes, and cleanup after load failures.

## How It Works

### Process Registration Flow

1. **When a model is loaded**:
   - LlamaController starts the llama-server process
   - Obtains the process PID
   - Creates a `ProcessRegistryEntry` object
   - Saves it to `data/processes.json`

2. **When a model is unloaded**:
   - Terminates the llama-server process
   - Removes the entry from the registry
   - Updates `data/processes.json`

3. **Recovery at startup**:
   - Reads `data/processes.json`
   - Verifies whether each process is still running (the process name or command line contains `llama`/`server`, to accommodate launcher wrapper processes)
   - Cleans up invalid registry entries
   - **Re-adopts** processes that are still running and whose model exists in `models-config.yaml`: rebuilds their GPU instances (`LlamaCppAdapter.attach_to_process`), after which they can be unloaded, switched, and monitored normally from the Web UI/API; output logs produced before re-adoption are not available
   - Processes running unknown models are not adopted (only a warning is logged; they cannot be managed from the UI)

### Load Failure Cleanup and Concurrency Protection

- When a load fails (the process exits during startup, the readiness check times out, or the load is cancelled), the started llama-server is terminated so no orphaned process is left behind; the error message includes the last few lines of the log
- Instances and ports that are being loaded are reserved, preventing concurrent loads of the same GPU/model and port conflicts

### Orphaned Process Detection

1. Scan all processes on the system
2. Identify processes named "llama-server"
3. Check whether each process is in the registry
4. Return the list of unregistered processes

### Process Termination Strategy

- **Graceful mode** (`force=False`):
  1. Send the SIGTERM signal
  2. Wait 5 seconds
  3. If the process is still running, send SIGKILL

- **Force mode** (`force=True`):
  - Send the SIGKILL signal directly

## Notes

1. **Permissions**: Cleaning up orphaned processes requires permission to terminate them
2. **Data integrity**: The process registry file uses atomic writes to prevent corruption
3. **Cross-platform compatibility**: The psutil library is used to ensure cross-platform compatibility
4. **Security**: All API endpoints require authentication

## Troubleshooting

### Problem: The process registry file is corrupted

If the `data/processes.json` file is corrupted:

```bash
# Back up the corrupted file
mv data/processes.json data/processes.json.backup

# Restart LlamaController; a new registry file will be created
python run.py
```

### Problem: Unable to clean up orphaned processes

If orphaned processes cannot be cleaned up, try:

1. Use force mode: `force=true`
2. Terminate the process manually:
   ```bash
   # Windows
   taskkill /PID <pid> /F
   
   # Linux/Mac
   kill -9 <pid>
   ```

### Problem: Process verification fails

If process verification keeps failing:

1. Check whether the llama-server process is running normally
2. Check the log files to identify the cause of the error
3. Try unloading and reloading the model

## Related Files

- **Implementation**: `src/llamacontroller/core/process_registry.py`
- **Integration**: `src/llamacontroller/core/lifecycle.py`
- **API**: `src/llamacontroller/api/management.py`
- **Data**: `data/processes.json`
- **Tests**: `tests/test_lifecycle.py`
- **Design document**: `design/09-process-registry-management.md`
