# llama-serve Parameter Configuration Guide

This document explains how to configure llama-serve startup parameters.

## Overview

LlamaController supports two ways of configuring parameters:

1. **New-style `cli_params`** (recommended) - a flexible parameter system that uses llama-serve's native parameter names directly
2. **Legacy structured parameters** (deprecated) - backward compatible, but with limited functionality

## Recommended Approach: `cli_params`

### Basic Usage

Use the `cli_params` field in `config/models-config.yaml`:

```yaml
models:
  - id: "my-model"
    name: "My Model"
    path: "/path/to/model.gguf"
    parameters:
      cli_params:
        c: 24000              # Context size
        ngl: 33               # Number of GPU layers
        t: 8                  # Number of threads
        temp: 0.7             # Sampling temperature
        top-p: 0.9            # Top-p sampling
```

### Parameter Types

#### 1. Key-Value Parameters

Most parameters take the key-value form:

```yaml
cli_params:
  c: 24000                    # Integer
  temp: 0.7                   # Float
  model-draft: "/path/to/draft.gguf"  # String
```

Generated command line:
```bash
--c 24000 --temp 0.7 --model-draft /path/to/draft.gguf
```

#### 2. Boolean Flag Parameters

For switch parameters that take no value, use `null`:

```yaml
cli_params:
  context-shift: null         # Enable context shift
  no-mmap: null               # Disable memory mapping
  mlock: null                 # Lock the model in RAM
```

Generated command line:
```bash
--context-shift --no-mmap --mlock
```

**Note**: A `null` value in YAML denotes a boolean flag. An empty list `[]` has the same effect.

#### 3. Multi-Value Parameters

Some parameters can take multiple values (such as LoRA adapters):

```yaml
cli_params:
  lora: ["adapter1.bin", "adapter2.bin"]
```

Generated command line:
```bash
--lora adapter1.bin --lora adapter2.bin
```

### Complete Example

```yaml
models:
  - id: "phi-4-advanced"
    name: "Phi-4 Advanced Configuration"
    path: "C:\\models\\phi-4.gguf"
    parameters:
      cli_params:
        # Basic parameters
        c: 32768              # Context size
        ngl: 40               # Number of GPU layers
        t: 16                 # Number of CPU threads
        
        # Sampling parameters
        temp: 0.8
        top-p: 0.95
        top-k: 50
        repeat-penalty: 1.15
        
        # Performance optimization
        context-shift: null   # Enable context shift
        flash-attn: null      # Flash attention
        mlock: null           # Lock memory
        
        # Advanced parameters
        rope-freq-base: 10000
        rope-freq-scale: 1.0
        yarn-ext-factor: 1.0
```

## Common Parameter Reference

### Core Parameters

| Parameter | Short | Type | Description | Example |
|------|------|------|------|------|
| `ctx-size` | `c` | Integer | Context window size | `c: 16384` |
| `n-gpu-layers` | `ngl` | Integer | Number of layers loaded onto the GPU | `ngl: 35` |
| `threads` | `t` | Integer | Number of CPU threads | `t: 8` |
| `predict` | `n` | Integer | Maximum number of tokens to generate | `n: 512` |

### Sampling Parameters

| Parameter | Type | Range | Description | Example |
|------|------|------|------|------|
| `temp` | Float | 0.0-2.0 | Sampling temperature; higher is more random | `temp: 0.7` |
| `top-p` | Float | 0.0-1.0 | Nucleus sampling | `top-p: 0.9` |
| `top-k` | Integer | ≥0 | Top-k sampling | `top-k: 40` |
| `repeat-penalty` | Float | ≥0.0 | Repetition penalty | `repeat-penalty: 1.1` |
| `min-p` | Float | 0.0-1.0 | Minimum probability threshold | `min-p: 0.05` |

### Performance Optimization

| Parameter | Type | Description | Example |
|------|------|------|------|
| `context-shift` | Flag | Enable context shift (KV cache rolling) | `context-shift: null` |
| `flash-attn` | Flag | Use Flash Attention | `flash-attn: null` |
| `no-mmap` | Flag | Disable memory mapping | `no-mmap: null` |
| `mlock` | Flag | Lock the model in RAM | `mlock: null` |
| `numa` | Flag | NUMA support | `numa: null` |

### RoPE Scaling Parameters

| Parameter | Type | Description | Example |
|------|------|------|------|
| `rope-freq-base` | Float | RoPE frequency base | `rope-freq-base: 10000` |
| `rope-freq-scale` | Float | RoPE frequency scale | `rope-freq-scale: 1.0` |
| `yarn-ext-factor` | Float | YaRN extrapolation factor | `yarn-ext-factor: 1.0` |
| `yarn-attn-factor` | Float | YaRN attention factor | `yarn-attn-factor: 1.0` |

## Legacy Parameters (Deprecated)

For backward compatibility, legacy parameters are still supported:

```yaml
parameters:
  n_ctx: 8192
  n_gpu_layers: 0
  n_threads: 8
  temperature: 0.8
  top_p: 0.95
  top_k: 40
  repeat_penalty: 1.1
```

**Not recommended**, because:
- Limited functionality; not all llama-serve parameters are supported
- Boolean flags cannot be used
- Parameter names are inconsistent with llama-serve

## Mixed Usage

The two approaches can be mixed; `cli_params` takes precedence:

```yaml
parameters:
  # Legacy parameters as a fallback
  n_ctx: 8192
  n_threads: 8
  
  # cli_params overrides legacy parameters
  cli_params:
    c: 16384              # Overrides n_ctx
    context-shift: null   # New feature
```

## Verifying the Configuration

After starting a model, check the command line in the logs:

```
Starting llama-server: llama-server -m /path/to/model.gguf --host 127.0.0.1 --port 8080 --c 24000 --ngl 33 --t 8 --temp 0.7 --top-p 0.9 --context-shift
```

## Best Practices

1. **Use short parameter names**: `c` instead of `ctx-size`, which is more concise
2. **Use `null` for boolean flags**: clearly indicates a parameter without a value
3. **Add comments**: helps explain what each parameter does
4. **Adjust to your hardware**: 
   - Plenty of GPU memory: increase `ngl`
   - Limited RAM: use `no-mmap`
   - Many CPU cores: increase `t`
5. **Context size**: set `c` according to model support and task requirements

## Troubleshooting

### Model Fails to Load
- Check whether `ngl` exceeds the GPU VRAM capacity
- Try reducing `c` (context size)
- Use `no-mmap` if memory mapping causes problems

### Performance Issues
- Enable `context-shift` to handle long contexts
- Increase `ngl` to use more of the GPU
- Adjust `t` (number of threads) to match your CPU cores

### Parameters Not Taking Effect
- Check that the YAML format is correct
- Confirm that the `cli_params` field is used
- Check the full command line in the startup log

## References

- [llama.cpp Official Documentation](https://github.com/ggerganov/llama.cpp)
- [llama-server Parameter Documentation](https://github.com/ggerganov/llama.cpp/blob/master/examples/server/README.md)
