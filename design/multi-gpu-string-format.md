# Multi-GPU String Format Design

## Overview
Change the GPU ID from the special value "both" to a comma-separated string format, to support future expansion to more GPUs.

## Current Design (to be changed)
- GPU 0: `gpu_id = 0`
- GPU 1: `gpu_id = 1`
- Both GPUs: `gpu_id = "both"`

## New Design (proposed)
- GPU 0: `gpu_id = "0"` or `gpu_id = 0` (compatible)
- GPU 1: `gpu_id = "1"` or `gpu_id = 1` (compatible)
- GPUs 0 and 1: `gpu_id = "0,1"`
- Future GPUs 0,2,3: `gpu_id = "0,2,3"`

## Type Definition Changes

### Union[int, str] → str
```python
# Old: gpu_id: Union[int, str]  # 0, 1, or "both"
# New: gpu_id: str  # "0", "1", "0,1", "0,1,2", etc.
```

## Implementation Changes

### 1. Validation Function
```python
def _validate_gpu_id(self, gpu_id: str) -> List[int]:
    """
    Validate and parse a GPU ID string
    
    Args:
        gpu_id: GPU ID string (e.g. "0", "1", "0,1", "0,1,2")
        
    Returns:
        List of GPU IDs [0], [1], [0, 1], etc.
        
    Raises:
        LifecycleError: Invalid GPU ID
    """
    # Support backward compatibility
    if isinstance(gpu_id, int):
        gpu_id = str(gpu_id)
    
    try:
        # Parse comma-separated IDs
        gpu_ids = [int(x.strip()) for x in gpu_id.split(',')]
        
        # Validate range (currently only 0-1 supported, extensible in the future)
        for gid in gpu_ids:
            if gid < 0 or gid > 7:  # Reserved for up to 8 GPUs
                raise ValueError(f"GPU ID {gid} out of range (0-7)")
        
        # Check for duplicates
        if len(gpu_ids) != len(set(gpu_ids)):
            raise ValueError("Duplicate GPU IDs")
        
        return sorted(gpu_ids)
    except ValueError as e:
        raise LifecycleError(f"Invalid gpu_id '{gpu_id}': {e}")
```

### 2. Port Mapping Strategy

**Option A: Based on the primary GPU (recommended)**
```python
def get_port_for_gpu(self, gpu_id: str) -> int:
    """Get the port for a GPU ID, using the port of the primary (first) GPU"""
    gpu_list = self._validate_gpu_id(gpu_id)
    primary_gpu = gpu_list[0]
    
    # Port mapping: GPU 0->8081, GPU 1->8088, etc.
    return 8081 + (primary_gpu * 7)  # 7 ports between each GPU
```

**Option B: Predefined multi-GPU ports**
```python
class GpuPortsConfig(BaseModel):
    """GPU port mapping"""
    default_ports: Dict[int, int] = {
        0: 8081,
        1: 8088,
        2: 8095,
        # ...
    }
    multi_gpu_port: int = 8081  # Multi-GPU uses the port of the first GPU
```

### 3. tensor-split Generation
```python
def get_tensor_split(self, gpu_ids: List[int]) -> str:
    """
    Generate the tensor-split parameter
    
    Args:
        gpu_ids: List of GPU IDs [0, 1] or [0, 2, 3]
        
    Returns:
        tensor-split string "0.5,0.5" or "0.33,0,0.33,0.34"
    """
    max_gpu = max(gpu_ids)
    splits = [0.0] * (max_gpu + 1)
    
    # Distribute evenly
    split_value = 1.0 / len(gpu_ids)
    for gid in gpu_ids:
        splits[gid] = split_value
    
    return ','.join(f"{s:.2f}" for s in splits)

# Examples:
# [0, 1] → "0.50,0.50"
# [0, 2] → "0.50,0.00,0.50"
# [0, 1, 2] → "0.33,0.33,0.34"
```

### 4. Dictionary Key Strategy
```python
# Old: gpu_instances: Dict[Union[int, str], GpuInstance]
# New: gpu_instances: Dict[str, GpuInstance]

# Key format: "0", "1", "0,1", "0,1,2"
gpu_instances = {
    "0": GpuInstance(...),      # GPU 0 alone
    "1": GpuInstance(...),      # GPU 1 alone
    "0,1": GpuInstance(...),    # GPUs 0 and 1
}
```

### 5. Conflict Detection
```python
def _check_gpu_conflicts(self, gpu_id: str) -> None:
    """Check for GPU conflicts"""
    requested_gpus = set(self._validate_gpu_id(gpu_id))
    
    for existing_key, instance in self.gpu_instances.items():
        existing_gpus = set(self._validate_gpu_id(existing_key))
        
        # Check for overlap
        if requested_gpus & existing_gpus:
            conflict_gpus = requested_gpus & existing_gpus
            raise LifecycleError(
                f"GPU conflict: GPU(s) {conflict_gpus} already in use by '{existing_key}'"
            )
```

## API Examples

```json
// Load onto GPU 0
{
  "model_id": "phi-4",
  "gpu_id": "0"
}

// Load onto GPU 1
{
  "model_id": "qwen-coder",
  "gpu_id": "1"
}

// Load onto GPUs 0 and 1
{
  "model_id": "large-model",
  "gpu_id": "0,1"
}

// Future: load onto GPUs 0,2,3
{
  "model_id": "huge-model",
  "gpu_id": "0,2,3"
}
```

## Configuration File Changes

```yaml
# Old format
gpu_ports:
  gpu0: 8081
  gpu1: 8088
  both: 8081

# New format (Option A - simple)
gpu_ports:
  base_port: 8081
  port_offset: 7  # +7 per GPU

# Or (Option B - flexible)
gpu_ports:
  "0": 8081
  "1": 8088
  "2": 8095
  "3": 8102
```

## Migration Path

### Phase 1: Backward Compatibility
- Support both `Union[int, str]`
- "both" → "0,1" automatic conversion
- Integers automatically converted to strings

### Phase 2: String Only
- Remove integer support
- Deprecate "both"
- Update documentation

## Advantages

✅ **Extensible**: Easily supports 8+ GPUs  
✅ **Flexible**: Any GPU combination (0,2 / 1,3 / 0,1,2,3)  
✅ **Intuitive**: "0,1,2" is clearer than "triple"  
✅ **Backward compatible**: Supports gradual migration  
✅ **Standardized**: Comma-separated is a common format

## Implementation Priority

1. **High**: Core types and validation function
2. **High**: Lifecycle manager update
3. **Medium**: API endpoint update
4. **Medium**: Configuration file update
5. **Low**: Web UI update
6. **Low**: Documentation and examples

---

**Recommendation**: Implement this design immediately, replacing the current "both" approach
