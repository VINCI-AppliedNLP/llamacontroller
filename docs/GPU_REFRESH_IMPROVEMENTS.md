{% raw %}
# GPU Refresh and Load Protection Improvements

## Overview

This document records improvements to the GPU status refresh and model load protection mechanisms.

## Implemented Improvements

### 1. Auto-Refresh Interval Adjustment

**Changed from 5 seconds to 5 minutes**

- **File**: `src/llamacontroller/web/templates/dashboard.html`
- **Changes**:
  - HTMX trigger: `hx-trigger="every 5s"` → `hx-trigger="every 300s"`
  - Display label: `Active (5s)` → `Active (5m)`
- **Reason**: Reduce server load and avoid unnecessary frequent refreshes

### 2. GPU Status Check Before Loading a Model

**Implemented pre-load GPU status validation**

- **File**: `src/llamacontroller/web/routes.py`
- **Function**: `load_model_ui()`
- **Implementation**:
  ```python
  # Refresh GPU status before loading
  hardware_gpu_status = await lifecycle_manager.detect_gpu_hardware()
  
  # Verify the selected GPUs are not occupied
  selected_gpus = [int(g.strip()) for g in gpu_id.split(',') if g.strip().isdigit()]
  for gpu_idx in selected_gpus:
      if gpu_idx < len(hardware_gpu_status.gpus):
          gpu_info = hardware_gpu_status.gpus[gpu_idx]
          if gpu_info.state == 'occupied_by_others':
              raise Exception(f"GPU {gpu_idx} is occupied by another process...")
  ```
- **Effect**: Prevents loading a model while the GPU is occupied by an external process

### 3. Enhanced GPU Button Disabling Logic

**Dynamically disable GPU selection buttons for GPUs that are occupied or running a model**

- **File**: `src/llamacontroller/web/templates/partials/model_list.html`
- **Implementation**:
  ```jinja2
  {% set gpu_occupied = hw_gpu and hw_gpu.state == 'occupied_by_others' %}
  {% set gpu_running = gpu_statuses and gpu_statuses.get('gpu' ~ gpu_idx) %}
  {% set gpu_used_in_multi = gpu_statuses and gpu_statuses.get('both') and (gpu_idx == 0 or gpu_idx == 1) %}
  {% set is_disabled = gpu_occupied or gpu_running or gpu_used_in_multi %}
  
  <button type="button" {% if is_disabled %}disabled{% endif %}>
      GPU {{ gpu_idx }}{% if gpu_occupied %} 🔒{% elif gpu_running or gpu_used_in_multi %} ⚡{% endif %}
  </button>
  ```
- **Status indicators**:
  - 🔒 = Occupied by an external process
  - ⚡ = Running a model
- **Disable conditions**:
  - GPU occupied by an external process (`occupied_by_others`)
  - GPU running a model (`model_loaded`)
  - GPU used in multi-GPU mode (GPU 0 or 1 in the `both` state)

### 4. Buttons Automatically Re-enabled After Model Unload

**Status refreshes automatically after unloading**

- **File**: `src/llamacontroller/web/routes.py`
- **Function**: `unload_model_ui()`
- **Mechanism**: 
  - Automatically calls `detect_gpu_hardware()` after unloading the model
  - Returns the updated `dashboard_content.html` template
  - HTMX automatically updates the entire dashboard content
  - GPU button states automatically reflect the new idle state

## Design Document Update

**File**: `design/07-gpu-status-detection.md`

New section:

### 5. Model Load Protection

Describes in detail:
- Pre-load GPU status check flow
- Dynamic button state management
- Button disabling logic in multi-GPU scenarios
- Button re-enabling mechanism after model unload

## User Experience Improvements

### Before
- Auto-refresh every 5 seconds, which could cause excessive server load
- Users could still select a GPU after it became occupied
- Button state updates could be out of sync

### After
- Auto-refresh every 5 minutes, reducing server load
- GPU availability is automatically verified before loading
- GPU occupancy status is shown in real time:
  - External occupation shows 🔒
  - Running model shows ⚡
- Buttons are enabled/disabled automatically based on actual state
- Availability is reflected immediately after unloading

## Testing

Created a test script: `scripts/test_gpu_refresh_improvements.py`

Test coverage:
1. GPU hardware detection (simulating pre-load refresh)
2. GPU status check for model loading
3. Model loading with pre-check
4. GPU status verification after loading
5. GPU button state verification (should be disabled)
6. Model unload (buttons should be re-enabled)

## Technical Details

### Refresh Mechanism
- **Auto-refresh**: HTMX polls `GET /dashboard/refresh` (every 300 seconds)
- **Manual refresh**: Triggered by user actions (loading/unloading models)
- **Pre-load refresh**: Calls `detect_gpu_hardware()` in `load_model_ui()`

### State Synchronization
- GPU hardware status (nvidia-smi)
- Loaded model status (lifecycle_manager.gpu_instances)
- Template variable passing (gpu_statuses, hardware_gpu_status)

### Frontend State Management
- Alpine.js manages the `selectedGpus` array
- Jinja2 template logic computes button disabled state
- Dynamic CSS classes control visual feedback

## Compatibility

All changes are backward compatible and do not affect existing APIs or functionality.

## Suggested Next Improvements

1. Add a user-configurable auto-refresh interval
2. Implement WebSocket real-time push of GPU status updates
3. Add GPU memory usage trend charts
4. Support custom GPU memory threshold configuration

## Related Files

### Modified Files
- `src/llamacontroller/web/templates/dashboard.html`
- `src/llamacontroller/web/routes.py`
- `src/llamacontroller/web/templates/partials/model_list.html`
- `design/07-gpu-status-detection.md`

### New Files
- `scripts/test_gpu_refresh_improvements.py`
- `docs/GPU_REFRESH_IMPROVEMENTS.md` (this document)

## Version Information

- Implementation date: 2025-11-14
- Scope: Web UI, GPU management, model lifecycle management

{% endraw %}
