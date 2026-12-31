# LlamaController Quick Start Guide

This guide helps you quickly start and test the LlamaController API.

## Prerequisites

1. **Python environment**
   ```bash
   conda activate llama.cpp
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configuration files**
   Make sure the following configuration files exist:
   - `config/llamacpp-config.yaml`
   - `config/models-config.yaml`
   - `config/auth-config.yaml`

## Start the Server

### Method 1: Use the Python module
```bash
python -m src.llamacontroller.main
```

### Method 2: Run directly with uvicorn
```bash
uvicorn src.llamacontroller.main:app --host 0.0.0.0 --port 3000 --reload
```

The server will start at http://localhost:3000

## Access the API Documentation

After starting the server, visit the following URLs:

- **Swagger UI**: http://localhost:3000/docs
- **ReDoc**: http://localhost:3000/redoc
- **OpenAPI JSON**: http://localhost:3000/openapi.json

## Test API Endpoints

### 1. Basic health check

```bash
# Application health check
curl http://localhost:3000/health

# Model health check
curl http://localhost:3000/api/v1/health
```

### 2. List available models

```bash
# LlamaController API
curl http://localhost:3000/api/v1/models

# Ollama-compatible API
curl http://localhost:3000/api/tags
```

### 3. Load a model

```bash
curl -X POST http://localhost:3000/api/v1/models/load \
  -H "Content-Type: application/json" \
  -d '{"model_id": "phi-4-reasoning"}'
```

### 4. Get model status

```bash
curl http://localhost:3000/api/v1/models/status
```

### 5. Switch models

```bash
curl -X POST http://localhost:3000/api/v1/models/switch \
  -H "Content-Type: application/json" \
  -d '{"model_id": "qwen3-coder-30b"}'
```

### 6. Text generation (Ollama-compatible)

```bash
# Non-streaming
curl -X POST http://localhost:3000/api/generate \
  -H "Content-Type: application/json" \
  -d '{
    "model": "phi-4-reasoning",
    "prompt": "What is the capital of France?",
    "stream": false
  }'

# Streaming
curl -X POST http://localhost:3000/api/generate \
  -H "Content-Type: application/json" \
  -d '{
    "model": "phi-4-reasoning",
    "prompt": "Write a short story",
    "stream": true
  }'
```

### 7. Chat completion (Ollama-compatible)

```bash
curl -X POST http://localhost:3000/api/chat \
  -H "Content-Type: application/json" \
  -d '{
    "model": "phi-4-reasoning",
    "messages": [
      {"role": "user", "content": "Hello, how are you?"}
    ],
    "stream": false
  }'
```

### 8. View running models

```bash
# Ollama-compatible
curl http://localhost:3000/api/ps
```

### 9. Unload a model

```bash
curl -X POST http://localhost:3000/api/v1/models/unload
```

### 10. Get server logs

```bash
curl http://localhost:3000/api/v1/logs?lines=50
```

## Using the Python Client

### Basic example

```python
import requests

BASE_URL = "http://localhost:3000"

# List models
response = requests.get(f"{BASE_URL}/api/v1/models")
print(response.json())

# Load a model
response = requests.post(
    f"{BASE_URL}/api/v1/models/load",
    json={"model_id": "phi-4-reasoning"}
)
print(response.json())

# Get status
response = requests.get(f"{BASE_URL}/api/v1/models/status")
print(response.json())
```

### Ollama-compatible example

```python
import requests

BASE_URL = "http://localhost:3000"

# Text generation
response = requests.post(
    f"{BASE_URL}/api/generate",
    json={
        "model": "phi-4-reasoning",
        "prompt": "Explain quantum computing",
        "stream": False
    }
)
print(response.json())

# Chat
response = requests.post(
    f"{BASE_URL}/api/chat",
    json={
        "model": "phi-4-reasoning",
        "messages": [
            {"role": "user", "content": "What is Python?"}
        ],
        "stream": False
    }
)
print(response.json())
```

### Streaming response example

```python
import requests

response = requests.post(
    "http://localhost:3000/api/generate",
    json={
        "model": "phi-4-reasoning",
        "prompt": "Write a poem about AI",
        "stream": True
    },
    stream=True
)

for line in response.iter_lines():
    if line:
        print(line.decode('utf-8'))
```

## Run Tests

```bash
# Run all tests
pytest

# Run API tests
pytest tests/test_api.py -v

# Run a specific test
pytest tests/test_api.py::TestManagementAPI::test_list_models_empty -v

# View test coverage
pytest --cov=src/llamacontroller --cov-report=html
```

## FAQ

### 1. Server fails to start

**Problem**: `Failed to initialize managers`

**Solution**:
- Check that the configuration files exist in the `./config/` directory
- Verify the YAML files are correctly formatted
- Make sure the llama.cpp executable path is correct

### 2. Model fails to load

**Problem**: `Model not found`

**Solution**:
- Check that the model ID is defined in `models-config.yaml`
- Verify the model file path is correct
- Make sure the model file exists

### 3. llama.cpp connection failure

**Problem**: `llama.cpp error: Connection refused`

**Solution**:
- Confirm llama-server is running
- Check the port configuration (default 8080)
- Check the llama-server logs

### 4. CORS errors

**Problem**: CORS errors appear in the browser

**Solution**:
- The current CORS configuration allows all origins
- To restrict it, modify the CORS configuration in `src/llamacontroller/main.py`

## Next Steps

1. **Explore the API docs**: Visit http://localhost:3000/docs
2. **Test model switching**: Try switching between different models
3. **Integrate into your application**: Use the Ollama-compatible API to integrate with existing applications
4. **Configure authentication**: Prepare for the Phase 4 authentication feature (coming soon)

## Production Deployment Recommendations

1. **Use a reverse proxy** (Nginx/Caddy)
2. **Enable HTTPS**
3. **Configure environment variables**
4. **Restrict CORS origins**
5. **Enable authentication** (Phase 4)
6. **Set up log rotation**
7. **Configure monitoring and alerting**

## Support

Having problems? See:
- [Architecture documentation](../design/04-architecture.md)
- [Implementation guide](../design/05-implementation-guide.md)
- [Testing best practices](../design/06-testing-best-practices.md)
- [Work log](../work_log/)
