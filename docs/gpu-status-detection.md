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
