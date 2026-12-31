# Multi-GPU Unload Button Design Fix

## Problem Description

### Problem 1: Multi-GPU Unload button missing (resolved)
After loading a model on multiple GPUs (e.g. "0,1"), the UI did not show an unload button.

### Problem 2: Single-GPU card display conflict (current problem)
After a model is loaded on multiple GPUs (e.g. "0,1"), the individual GPU 0 and GPU 1 cards still show an "Idle" status, which is incorrect. These GPUs are actually occupied by the multi-GPU model, so they should be hidden or shown as occupied.

**Example scenario**:
- Load a model on GPU "0,1"
- Expected: only one Multi-GPU (0,1) card is shown
- Actual: Multi-GPU (0,1) card + GPU 0 (Idle) + GPU 1 (Idle) ❌
- Correct: only the Multi-GPU (0,1) card ✅

### Root Cause Analysis

1. **Inconsistent data structures**:
   - In `lifecycle.py`, the keys of `gpu_instances` are normalized GPU ID strings: `"0"`, `"1"`, `"0,1"`, `"0,1,2"`, etc.
   - The dictionary keys returned by `get_all_gpu_statuses()` are `"gpu0"`, `"gpu1"`, but for multi-GPU they should be `"gpu0,1"`
   - The current implementation wrongly uses `f"gpu{gpu_id}"` as the key, so in multi-GPU scenarios the key is `"gpu0,1"` rather than the expected format

2. **Hardcoded template lookup**:
   - `dashboard_content.html` hardcodes a lookup of `gpu_statuses.both`
   - It should consistently use the `gpu_statuses['gpu0,1']` format

3. **Separated display logic**:
   - Single-GPU and multi-GPU statuses are shown in different areas
   - They should be shown together in the GPU status cards

## Design Solution

### Option A: Unified key format (recommended)

Use numeric-format keys for all GPU IDs:

**Backend changes**:
```python
async def get_all_gpu_statuses(self) -> Dict[str, Optional[GpuInstanceStatus]]:
    """Return the status of all loaded GPUs"""
    result = {}
    
    # Return the status for each loaded GPU instance
    for gpu_id in self.gpu_instances.keys():
        # Key format: "0", "1", "0,1", "0,1,2" (no "gpu" prefix)
        result[gpu_id] = await self.get_gpu_status(gpu_id)
    
    return result
```

**Frontend changes**:
```html
<!-- Dynamically generate all GPU cards, including multi-GPU combinations -->
{% for gpu_key, gpu_instance in gpu_statuses.items() %}
    {% if gpu_instance %}
    <div class="border rounded-lg p-4 bg-green-50 border-green-200">
        <div class="flex items-center justify-between mb-2">
            <h4 class="font-semibold text-gray-900">
                GPU {{ gpu_key }}
            </h4>
            <span class="px-2 py-1 bg-green-100 text-green-800 rounded text-xs font-medium">Running</span>
        </div>
        <p class="text-sm text-gray-600">Model: {{ gpu_instance.model_name }}</p>
        <p class="text-xs text-gray-500">Port: {{ gpu_instance.port }}</p>
        <form hx-post="/dashboard/unload-model" hx-target="#dashboard-content" hx-disabled-elt="button" class="mt-2">
            <input type="hidden" name="gpu_id" value="{{ gpu_key }}">
            <button type="submit" class="text-sm text-red-600 hover:text-red-800 font-medium">Unload Model</button>
        </form>
    </div>
    {% endif %}
{% endfor %}
```

### Option B: Keep the current format, fix the multi-GPU key

If the `gpu0`, `gpu1` format must be kept:

```python
async def get_all_gpu_statuses(self) -> Dict[str, Optional[GpuInstanceStatus]]:
    """Return the status of all loaded GPUs"""
    result = {}
    
    for gpu_id in self.gpu_instances.keys():
        # For single GPU: "gpu0", "gpu1"
        # For multi-GPU: "gpu0,1", "gpu0,1,2" (unchanged)
        if ',' in gpu_id:
            key = f"gpu{gpu_id}"  # "gpu0,1"
        else:
            key = f"gpu{gpu_id}"  # "gpu0", "gpu1"
        result[key] = await self.get_gpu_status(gpu_id)
    
    return result
```

## Single-GPU Card Hiding Logic

### Requirement
When a GPU is used by a multi-GPU combination, that GPU's individual card should be hidden to avoid showing an incorrect "Idle" status.

### Implementation

**Template logic**:
```jinja2
{% for gpu_idx in range(hardware_gpu_status.gpu_count) %}
    {# Check whether this GPU is used by any multi-GPU combination #}
    {% set is_in_multi_gpu = namespace(value=false) %}
    {% for gpu_key in gpu_statuses.keys() %}
        {% if ',' in gpu_key %}
            {# Parse the multi-GPU key and check whether it contains the current GPU #}
            {% set gpu_list = gpu_key.split(',') %}
            {% if gpu_idx|string in gpu_list %}
                {% set is_in_multi_gpu.value = true %}
            {% endif %}
        {% endif %}
    {% endfor %}
    
    {# Only show the individual card when the GPU is not in a multi-GPU combination #}
    {% if not is_in_multi_gpu.value %}
        <!-- Show single-GPU card -->
    {% endif %}
{% endfor %}
```

### Display Rules

1. **Single-GPU model**: show the corresponding single-GPU card
   - Model loaded on GPU 0 → show GPU 0 card ✅
   - Model loaded on GPU 1 → show GPU 1 card ✅

2. **Multi-GPU model**: hide the individual cards of the member GPUs and show only the multi-GPU card
   - Model loaded on GPU 0,1 → show only the Multi-GPU (0,1) card ✅
   - Do not show the individual GPU 0 and GPU 1 cards ✅

3. **Mixed scenarios**: handle coexisting single-GPU and multi-GPU models correctly
   - GPU 0 loaded alone + GPU 2,3 multi-GPU → show GPU 0, GPU 1 (idle), Multi-GPU (2,3) ✅
   - GPU 1 loaded alone + GPU 0,2 multi-GPU → show GPU 1, GPU 3 (idle), Multi-GPU (0,2) ✅

## UI Display Strategy

### Unified GPU status display

All GPU statuses (single-GPU and multi-GPU) should be shown in the same grid area:

```html
<div class="grid grid-cols-1 md:grid-cols-2 gap-4">
    <!-- 1. First show the individual GPUs detected by the hardware -->
    {% for gpu_idx in range(hardware_gpu_status.gpu_count) %}
        <!-- Check whether this GPU has a model loaded on it alone -->
        {% set gpu_instance = gpu_statuses.get(gpu_idx|string, none) %}
        <div class="border rounded-lg p-4 ...">
            <!-- GPU status display -->
        </div>
    {% endfor %}
    
    <!-- 2. Then show the multi-GPU combinations -->
    {% for gpu_key, gpu_instance in gpu_statuses.items() %}
        {% if ',' in gpu_key and gpu_instance %}
        <div class="border rounded-lg p-4 bg-blue-50 border-blue-200">
            <div class="flex items-center justify-between mb-2">
                <h4 class="font-semibold text-gray-900">Multi-GPU ({{ gpu_key }})</h4>
                <span class="px-2 py-1 bg-blue-100 text-blue-800 rounded text-xs">Running</span>
            </div>
            <p class="text-sm text-gray-600">Model: {{ gpu_instance.model_name }}</p>
            <p class="text-xs text-gray-500">Port: {{ gpu_instance.port }}</p>
            <form hx-post="/dashboard/unload-model" hx-target="#dashboard-content" class="mt-2">
                <input type="hidden" name="gpu_id" value="{{ gpu_key }}">
                <button type="submit" class="text-sm text-red-600 hover:text-red-800 font-medium">
                    Unload Model
                </button>
            </form>
        </div>
        {% endif %}
    {% endfor %}
</div>
```

## Implementation Priority

1. ✅ **High priority**: Fix the `get_all_gpu_statuses()` key format
2. ✅ **High priority**: Update `dashboard_content.html` to show all GPU statuses uniformly
3. ✅ **Medium priority**: Remove the hardcoded `gpu_statuses.both` check
4. ✅ **Low priority**: Polish the UI layout so multi-GPU cards are clearly displayed

## Test Scenarios

### Basic functionality tests
- [ ] Load a model on GPU 0 and verify the unload button is shown
- [ ] Load a model on GPU 1 and verify the unload button is shown
- [ ] Load a model on GPUs 0 and 1 ("0,1") and verify the unload button is shown in the Multi-GPU card
- [ ] Load different models on GPU 0 and GPU 1 separately and verify both unload buttons are shown
- [ ] Unload a single-GPU model and verify the button disappears and the GPU status becomes Idle
- [ ] Unload a multi-GPU model and verify the button disappears and the related GPU statuses become Idle

### UI display tests
- [ ] Verify single-GPU cards are shown in the left grid area
- [ ] Verify multi-GPU cards use the blue theme and show the "Multi-GPU (0,1)" title
- [ ] Verify all cards correctly show the model name, port, and status
- [ ] Verify the Unload button is visible immediately after a model is loaded
- [ ] Verify clicking the Unload button submits the gpu_id parameter correctly

### Edge case tests
- [ ] Verify state persists after refreshing the page
- [ ] Verify the unload button is not shown when a GPU is occupied by an external process (Occupied status is shown)
- [ ] Verify the display when single-GPU and multi-GPU models coexist
- [ ] Verify rapid consecutive load/unload operations do not cause inconsistent UI state

## Recommended Option

**Use Option A**: unified key format, without the "gpu" prefix, directly using the normalized GPU ID strings ("0", "1", "0,1", etc.).

**Reasons**:
1. Consistent with the backend `gpu_instances` key format
2. Simplifies frontend/backend data passing
3. Easier to extend to any number of GPU combinations
4. Reduces the complexity of string concatenation and parsing

---

**Document version**: 1.0  
**Created**: 2025-11-16  
**Status**: Pending implementation
