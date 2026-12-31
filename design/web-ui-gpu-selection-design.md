# Web UI GPU Selection Design

## Overview
Design a GPU selection interface for the model loading feature, using a checkbox/toggle button group instead of a dropdown menu.

## UI Design Options

### Option A: Checkbox Group (Recommended)

**Advantages**:
- ✅ Shows all available GPUs at a glance
- ✅ Any combination can be selected
- ✅ Clearly shows the selected GPUs
- ✅ Supports future expansion to more GPUs

**UI Example**:
```
┌─────────────────────────────────────────┐
│ Load Model                               │
├─────────────────────────────────────────┤
│ Model:  [Phi-4 Reasoning ▼]             │
│                                          │
│ Select GPU(s):                           │
│ ☐ GPU 0 (GeForce RTX 3090)              │
│ ☐ GPU 1 (GeForce RTX 3090)              │
│                                          │
│           [Load Model]                   │
└─────────────────────────────────────────┘
```

**HTML Implementation**:
```html
<form hx-post="/dashboard/load-model" hx-target="#model-status">
    <div class="mb-4">
        <label class="block text-sm font-medium mb-2">Model</label>
        <select name="model_id" class="w-full border rounded p-2">
            <option value="phi-4">Phi-4 Reasoning Plus</option>
            <option value="qwen-coder">Qwen3 Coder 30B</option>
        </select>
    </div>
    
    <div class="mb-4">
        <label class="block text-sm font-medium mb-2">Select GPU(s)</label>
        <div class="space-y-2">
            <label class="flex items-center">
                <input type="checkbox" name="gpu" value="0" 
                       class="mr-2 h-4 w-4 text-blue-600">
                <span>GPU 0 (GeForce RTX 3090)</span>
            </label>
            <label class="flex items-center">
                <input type="checkbox" name="gpu" value="1" 
                       class="mr-2 h-4 w-4 text-blue-600">
                <span>GPU 1 (GeForce RTX 3090)</span>
            </label>
        </div>
        <p class="text-xs text-gray-500 mt-1">
            Select one or more GPUs for model loading
        </p>
    </div>
    
    <button type="submit" 
            class="bg-blue-500 text-white px-4 py-2 rounded hover:bg-blue-600">
        Load Model
    </button>
</form>
```

### Option B: Toggle Button Group

**Advantages**:
- ✅ More modern look
- ✅ Clear selected/unselected states
- ✅ Touch-friendly

**UI Example**:
```
┌─────────────────────────────────────────┐
│ Load Model                               │
├─────────────────────────────────────────┤
│ Model:  [Phi-4 Reasoning ▼]             │
│                                          │
│ Select GPU(s):                           │
│  ┌────────┐  ┌────────┐                 │
│  │ GPU 0  │  │ GPU 1  │                 │
│  └────────┘  └────────┘                 │
│ (unselected)  (selected)                 │
│                                          │
│           [Load Model]                   │
└─────────────────────────────────────────┘
```

**HTML Implementation** (using Alpine.js):
```html
<form hx-post="/dashboard/load-model" 
      hx-target="#model-status"
      x-data="{ selectedGpus: [] }">
    <div class="mb-4">
        <label class="block text-sm font-medium mb-2">Model</label>
        <select name="model_id" class="w-full border rounded p-2">
            <option value="phi-4">Phi-4 Reasoning Plus</option>
            <option value="qwen-coder">Qwen3 Coder 30B</option>
        </select>
    </div>
    
    <div class="mb-4">
        <label class="block text-sm font-medium mb-2">Select GPU(s)</label>
        <div class="flex gap-2">
            <!-- GPU 0 Toggle -->
            <button type="button"
                    @click="selectedGpus.includes('0') 
                            ? selectedGpus = selectedGpus.filter(g => g !== '0')
                            : selectedGpus.push('0')"
                    :class="selectedGpus.includes('0') 
                            ? 'bg-blue-500 text-white' 
                            : 'bg-gray-200 text-gray-700'"
                    class="px-4 py-2 rounded-lg font-medium transition">
                GPU 0
            </button>
            
            <!-- GPU 1 Toggle -->
            <button type="button"
                    @click="selectedGpus.includes('1') 
                            ? selectedGpus = selectedGpus.filter(g => g !== '1')
                            : selectedGpus.push('1')"
                    :class="selectedGpus.includes('1') 
                            ? 'bg-blue-500 text-white' 
                            : 'bg-gray-200 text-gray-700'"
                    class="px-4 py-2 rounded-lg font-medium transition">
                GPU 1
            </button>
        </div>
        
        <!-- Hidden input for form submission -->
        <input type="hidden" 
               name="gpu_id" 
               :value="selectedGpus.join(',')">
        
        <p class="text-xs text-gray-500 mt-2">
            Selected: <span x-text="selectedGpus.length > 0 ? selectedGpus.join(', ') : 'None'"></span>
        </p>
    </div>
    
    <button type="submit" 
            :disabled="selectedGpus.length === 0"
            :class="selectedGpus.length === 0 ? 'bg-gray-300' : 'bg-blue-500 hover:bg-blue-600'"
            class="text-white px-4 py-2 rounded transition">
        Load Model
    </button>
</form>
```

### Option C: Quick Button Group (Hybrid)

**Advantages**:
- ✅ Common combinations selectable in one click
- ✅ Also supports custom selection
- ✅ Fastest user experience

**UI Example**:
```
┌─────────────────────────────────────────┐
│ Load Model                               │
├─────────────────────────────────────────┤
│ Model:  [Phi-4 Reasoning ▼]             │
│                                          │
│ Quick Select:                            │
│  [GPU 0]  [GPU 1]  [Both GPUs]          │
│                                          │
│ Or select manually:                      │
│ ☐ GPU 0  ☐ GPU 1                        │
│                                          │
│           [Load Model]                   │
└─────────────────────────────────────────┘
```

## Recommended Option

**Recommended: Option B (Toggle Button Group)**

**Reasons**:
1. **Visually intuitive**: Button state is clear at a glance
2. **Friendly interaction**: Click to toggle, no need to understand checkbox semantics
3. **Modern**: Matches modern web application trends
4. **Touch-friendly**: Suitable for touchscreen devices
5. **Extensible**: More GPU buttons can be added easily

## Backend Handling

The server side needs to handle a checkbox group or comma-separated values:

```python
@router.post("/dashboard/load-model")
async def load_model(
    request: Request,
    model_id: str = Form(...),
    gpu_id: str = Form(...),  # "0", "1", or "0,1"
    current_user: User = Depends(get_current_user)
):
    # gpu_id is already in the correct format: "0", "1", "0,1", etc.
    await lifecycle_manager.load_model(model_id, gpu_id)
    # ...
```

For the checkbox group (Option A), JavaScript handling is required:
```javascript
// Merge multiple checkbox values into a comma-separated string
document.querySelector('form').addEventListener('submit', function(e) {
    const checkboxes = document.querySelectorAll('input[name="gpu"]:checked');
    const gpuIds = Array.from(checkboxes).map(cb => cb.value).sort().join(',');
    
    // Create hidden field
    const hiddenField = document.createElement('input');
    hiddenField.type = 'hidden';
    hiddenField.name = 'gpu_id';
    hiddenField.value = gpuIds || '0'; // Default to GPU 0
    this.appendChild(hiddenField);
});
```

## Status Display

GPU status display for the currently loaded model:

```html
<div class="grid grid-cols-2 gap-4">
    <!-- GPU 0 Status -->
    <div class="border rounded-lg p-4">
        <div class="flex items-center justify-between mb-2">
            <h3 class="font-semibold">GPU 0</h3>
            <span class="px-2 py-1 bg-green-100 text-green-800 rounded text-xs">
                Running
            </span>
        </div>
        <p class="text-sm text-gray-600">Model: Phi-4 Reasoning Plus</p>
        <p class="text-sm text-gray-600">Port: 8081</p>
        <button class="mt-2 text-sm text-red-600 hover:underline"
                hx-post="/dashboard/unload-model"
                hx-vals='{"gpu_id": "0"}'>
            Unload
        </button>
    </div>
    
    <!-- GPU 1 Status -->
    <div class="border rounded-lg p-4">
        <div class="flex items-center justify-between mb-2">
            <h3 class="font-semibold">GPU 1</h3>
            <span class="px-2 py-1 bg-gray-100 text-gray-600 rounded text-xs">
                Idle
            </span>
        </div>
        <p class="text-sm text-gray-400">No model loaded</p>
    </div>
</div>
```

## Validation

Client-side validation (using Alpine.js):
```html
<button type="submit" 
        :disabled="selectedGpus.length === 0"
        x-text="selectedGpus.length === 0 
                ? 'Select at least one GPU' 
                : 'Load Model'"
        class="...">
</button>
```

## Mobile Adaptation

```css
/* Mobile: stack buttons vertically */
@media (max-width: 640px) {
    .gpu-toggle-group {
        flex-direction: column;
    }
    
    .gpu-toggle-btn {
        width: 100%;
    }
}
```

## Accessibility

```html
<div role="group" aria-labelledby="gpu-selection-label">
    <label id="gpu-selection-label" class="block text-sm font-medium mb-2">
        Select GPU(s)
    </label>
    <button type="button"
            role="switch"
            :aria-checked="selectedGpus.includes('0')"
            aria-label="Toggle GPU 0">
        GPU 0
    </button>
</div>
```

---

**Recommendation**: Use Option B (Toggle Button Group) + Alpine.js implementation
- Best user experience
- Concise code
- Easy to extend
