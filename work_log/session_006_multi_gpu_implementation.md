# LlamaController Implementation Log - Session 006: Multi-GPU Support Implementation

## Date
2025-11-12

## Goal
Implement the 2-GPU support enhancement, allowing users to choose to load a model on GPU 0, GPU 1, or both GPUs

## Completed Work

### 1. Configuration Model Updates ✅

#### File: `src/llamacontroller/models/config.py`

**New classes**:
- `GpuPortsConfig`: GPU port mapping configuration
  - `gpu0`: 8081 (port for GPU 0)
  - `gpu1`: 8088 (port for GPU 1)
  - `both`: 8081 (port when using both GPUs)

- `GpuConfig`: GPU configuration for a model
  - `mode`: "single" or "both"
  - `gpu_id`: GPU ID to use when mode is "single" (0 or 1)

**Updated classes**:
- `LlamaCppConfig`: 
  - Added the `gpu_ports: GpuPortsConfig` field
  - `default_port` is now marked as deprecated

- `ModelParameters`:
  - The `get_cli_arguments()` method now accepts a `gpu_id` parameter
  - Automatically adds the `--tensor-split` argument:
    - GPU 0: `--tensor-split 1,0`
    - GPU 1: `--tensor-split 0,1`
    - Both: `--tensor-split 0.5,0.5`

- `ModelConfig`:
  - Added the optional `gpu_config: Optional[GpuConfig]` field

### 2. Configuration File Updates ✅

#### File: `config/llamacpp-config.yaml`

Added GPU port mapping:
```yaml
gpu_ports:
  gpu0: 8081
  gpu1: 8088
  both: 8081
```

### 3. Adapter Updates ✅

#### File: `src/llamacontroller/core/adapter.py`

**Updated methods**:
- `start_server()`:
  - Added the `gpu_id: Optional[Union[int, str]]` parameter
  - Passes the GPU ID to `params.get_cli_arguments(gpu_id=gpu_id)`
  - Automatically handles the GPU-specific tensor-split argument

**Import updates**:
- Added `Union` to the typing imports

## Remaining Work

### Phase 1: Core Multi-Instance Support

#### 1.1 Update the Lifecycle Manager (High Priority)
**File**: `src/llamacontroller/core/lifecycle.py`

Major refactoring is needed to support multiple GPU instances:

```python
class GpuInstance:
    """State of a single GPU instance"""
    gpu_id: Union[int, str]  # 0, 1, or "both"
    port: int
    adapter: LlamaCppAdapter
    model_id: str
    model_config: ModelConfig
    load_time: datetime

class ModelLifecycleManager:
    def __init__(self, config_manager: ConfigManager):
        self.config_manager = config_manager
        self.gpu_instances: Dict[Union[int, str], GpuInstance] = {}
        # gpu_instances may contain:
        # {0: GpuInstance, 1: GpuInstance} or
        # {"both": GpuInstance}
    
    async def load_model(
        self, 
        model_id: str, 
        gpu_id: Union[int, str] = 0
    ) -> LoadModelResponse:
        """Load a model on the specified GPU"""
        # 1. Validate that gpu_id is valid (0, 1, or "both")
        # 2. Check whether that GPU already has a model loaded
        # 3. In "both" mode, check that GPU 0 and GPU 1 are both idle
        # 4. Determine the port (from config.llama_cpp.gpu_ports)
        # 5. Create a new LlamaCppAdapter instance
        # 6. Start the server, passing gpu_id
        # 7. Create and store the GpuInstance
        # 8. Return LoadModelResponse
    
    async def unload_model(
        self, 
        gpu_id: Union[int, str]
    ) -> UnloadModelResponse:
        """Unload the model from the specified GPU"""
        # 1. Check whether gpu_id has an instance
        # 2. Stop the adapter
        # 3. Remove it from gpu_instances
    
    async def get_status(self) -> ModelStatus:
        """Get the status of all GPUs"""
        # Return the status of all GPU instances
    
    async def get_gpu_status(
        self, 
        gpu_id: Union[int, str]
    ) -> Optional[GpuInstanceStatus]:
        """Get the status of a specific GPU"""
    
    async def get_all_gpu_statuses(self) -> Dict[str, GpuInstanceStatus]:
        """Get a dictionary of the statuses of all GPUs"""
    
    def get_port_for_gpu(self, gpu_id: Union[int, str]) -> int:
        """Get the port based on the GPU ID"""
        if gpu_id == 0:
            return self.config_manager.llama_cpp.gpu_ports.gpu0
        elif gpu_id == 1:
            return self.config_manager.llama_cpp.gpu_ports.gpu1
        elif gpu_id == "both":
            return self.config_manager.llama_cpp.gpu_ports.both
    
    def get_gpu_for_model(self, model_id: str) -> Optional[Union[int, str]]:
        """Find which GPU has the specified model loaded"""
        for gpu_id, instance in self.gpu_instances.items():
            if instance.model_id == model_id:
                return gpu_id
        return None
```

**Key changes**:
- Switch from a single adapter to a multi-adapter architecture
- Each GPU instance has its own adapter and HTTP client
- Need to track which GPU has which model loaded
- Support running multiple llama-server processes at the same time

#### 1.2 Update the Lifecycle Models
**File**: `src/llamacontroller/models/lifecycle.py`

Need to add:
```python
class GpuInstanceStatus(BaseModel):
    """State of a single GPU instance"""
    gpu_id: Union[int, str]
    port: int
    model_id: Optional[str]
    model_name: Optional[str]
    status: ProcessStatus
    loaded_at: Optional[datetime]
    uptime_seconds: Optional[int]
    pid: Optional[int]

class AllGpuStatus(BaseModel):
    """State of all GPUs"""
    gpu0: Optional[GpuInstanceStatus]
    gpu1: Optional[GpuInstanceStatus]
    both: Optional[GpuInstanceStatus]
```

### Phase 2: API Endpoint Updates

#### 2.1 Update the Management API
**File**: `src/llamacontroller/api/management.py`

**Endpoints to modify**:

```python
@router.post("/api/v1/models/load")
async def load_model(request: LoadModelRequest):
    # LoadModelRequest needs a gpu_id field added
    # Call lifecycle_manager.load_model(model_id, gpu_id)

@router.post("/api/v1/models/unload")
async def unload_model(request: UnloadModelRequest):
    # UnloadModelRequest needs a gpu_id field added
    # Call lifecycle_manager.unload_model(gpu_id)

@router.get("/api/v1/models/status")
async def get_model_status():
    # Return the status of all GPUs

# New endpoints
@router.get("/api/v1/gpu/status")
async def get_gpu_statuses():
    """Get the status of all GPUs"""
    return await lifecycle_manager.get_all_gpu_statuses()

@router.get("/api/v1/gpu/{gpu_id}/status")
async def get_gpu_status(gpu_id: Union[int, str]):
    """Get the status of a specific GPU"""
    return await lifecycle_manager.get_gpu_status(gpu_id)
```

#### 2.2 Update the API Models
**File**: `src/llamacontroller/models/api.py`

```python
class LoadModelRequest(BaseModel):
    model_id: str
    gpu_id: Union[int, str] = 0  # Default to GPU 0

class UnloadModelRequest(BaseModel):
    gpu_id: Union[int, str]  # The GPU to unload

class SwitchModelRequest(BaseModel):
    model_id: str
    gpu_id: Union[int, str] = 0  # The GPU to switch to
```

#### 2.3 Update the Ollama API Routing
**File**: `src/llamacontroller/api/ollama.py`

Need to implement request routing logic:
```python
async def route_to_correct_gpu(model_id: str) -> int:
    """Determine which GPU has this model and return its port"""
    gpu_id = lifecycle_manager.get_gpu_for_model(model_id)
    if gpu_id is None:
        raise HTTPException(404, "Model not loaded on any GPU")
    return lifecycle_manager.get_port_for_gpu(gpu_id)
```

### Phase 3: Web UI Updates

#### 3.1 Update the Dashboard Template
**File**: `src/llamacontroller/web/templates/dashboard.html`

Need to add a GPU selection control:
```html
<form hx-post="/dashboard/load-model" ...>
    <select name="model_id">...</select>
    <select name="gpu_id">
        <option value="0">GPU 0</option>
        <option value="1">GPU 1</option>
        <option value="both">Both GPUs</option>
    </select>
    <button type="submit">Load</button>
</form>
```

#### 3.2 Update the Model Status Display
**File**: `src/llamacontroller/web/templates/partials/model_status.html`

Show the status of each GPU:
```html
<div class="gpu-status">
    <h3>GPU 0 (Port 8081)</h3>
    {% if gpu0_status %}
        <p>Model: {{ gpu0_status.model_name }}</p>
        <p>Status: {{ gpu0_status.status }}</p>
        <button hx-post="/dashboard/unload-model" 
                hx-vals='{"gpu_id": 0}'>Unload</button>
    {% else %}
        <p>No model loaded</p>
    {% endif %}
</div>

<div class="gpu-status">
    <h3>GPU 1 (Port 8088)</h3>
    <!-- Similar content -->
</div>
```

#### 3.3 Update the Web Routes
**File**: `src/llamacontroller/web/routes.py`

```python
@router.post("/dashboard/load-model")
async def load_model(
    request: Request,
    model_id: str = Form(...),
    gpu_id: str = Form("0"),  # New
    current_user: User = Depends(get_current_user)
):
    # Convert gpu_id ("0", "1", "both")
    gpu_param = int(gpu_id) if gpu_id in ["0", "1"] else "both"
    await lifecycle_manager.load_model(model_id, gpu_param)
    # ...

@router.post("/dashboard/unload-model")
async def unload_model(
    request: Request,
    gpu_id: str = Form(...),  # New
    current_user: User = Depends(get_current_user)
):
    gpu_param = int(gpu_id) if gpu_id in ["0", "1"] else "both"
    await lifecycle_manager.unload_model(gpu_param)
    # ...
```

### Phase 4: Testing

#### 4.1 Unit Tests
- Test GPU config parsing
- Test port mapping logic
- Test tensor-split argument generation

#### 4.2 Integration Tests
- Test loading a model on GPU 0
- Test loading a model on GPU 1
- Test loading a model on both GPUs
- Test loading different models on different GPUs at the same time
- Test unloading a model from a specific GPU
- Test routing API requests to the correct GPU

#### 4.3 End-to-End Tests
- Test the complete Web UI workflow
- Test Ollama API compatibility

### Phase 5: Documentation Updates

#### 5.1 User Documentation
- Update QUICKSTART.md
- Add a GPU selection guide
- Add configuration examples

#### 5.2 API Documentation
- Update the API endpoint documentation
- Add GPU parameter descriptions

## Technical Notes

### Port Conflict Handling
- GPU 0: 8081
- GPU 1: 8088
- Both: 8081 (shared with GPU 0, because it is a single process)

### Process Management
- Each GPU instance needs its own LlamaCppAdapter
- Each adapter manages its own subprocess.Popen
- Each adapter has its own HTTP client pointing to a different port

### State Management
- The keys of the gpu_instances dictionary can be int or str
- "both" mode uses a single instance and occupies GPU 0's port
- GPU availability must be validated (GPU 0 and "both" cannot be loaded at the same time)

### HTTP Client
- Each adapter's httpx.AsyncClient points to a different port
- Proper cleanup and closing are required

## Implementation Priorities

1. **High priority** (core functionality):
   - [x] Configuration model updates
   - [ ] Lifecycle manager refactoring
   - [ ] API model updates
   - [ ] Management API endpoint updates

2. **Medium priority** (user interface):
   - [ ] Web UI updates
   - [ ] Ollama API routing

3. **Low priority** (enhancements):
   - [ ] Memory monitoring
   - [ ] GPU load balancing
   - [ ] Automatic GPU selection

## Current Status

**Completed**: 
- ✅ Configuration infrastructure (models, YAML)
- ✅ Adapter GPU parameter support

**In progress**:
- ⏳ Lifecycle manager refactoring (next step)

**Not started**:
- ⏳ API endpoint updates
- ⏳ Web UI updates
- ⏳ Testing
- ⏳ Documentation

**Overall project progress**: 
- Phase 1-5: 100%
- Multi-GPU Enhancement: 25%

---

**Session time**: 2025-11-12 21:01 - in progress  
**Key accomplishment**: Completed the GPU support foundation for the configuration models and adapter  
**Next step**: Refactor the lifecycle manager to support multiple GPU instances
