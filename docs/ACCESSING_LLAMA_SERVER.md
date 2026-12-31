# Accessing the llama-server Web Interface

After you load a model, llama-server starts automatically and provides a built-in web chat interface.

## Quick Start

### 1. Start LlamaController

```bash
python run.py
```

The server will start at `http://localhost:3000`.

### 2. Check the llama-server status

Visit the root endpoint to see the current status:

```bash
curl http://localhost:3000/
```

**Response when no model is loaded**:
```json
{
  "name": "LlamaController",
  "version": "0.1.0",
  "description": "llama.cpp model lifecycle management with Ollama API compatibility",
  "endpoints": {
    "management": "/api/v1",
    "ollama_compatible": "/api",
    "docs": "/docs",
    "openapi": "/openapi.json"
  },
  "llama_server": {
    "status": "stopped",
    "message": "Load a model to start llama-server"
  }
}
```

### 3. Load a model

Load a model using the management API:

```bash
curl -X POST http://localhost:3000/api/v1/models/load \
  -H "Content-Type: application/json" \
  -d '{"model_id": "phi-4-reasoning"}'
```

Or use PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:3000/api/v1/models/load `
  -ContentType "application/json" `
  -Body '{"model_id":"phi-4-reasoning"}'
```

### 4. Get the llama-server URL

After the model is loaded, check the root endpoint again:

```bash
curl http://localhost:3000/
```

**Response after the model is loaded**:
```json
{
  "name": "LlamaController",
  "version": "0.1.0",
  "description": "llama.cpp model lifecycle management with Ollama API compatibility",
  "endpoints": {
    "management": "/api/v1",
    "ollama_compatible": "/api",
    "docs": "/docs",
    "openapi": "/openapi.json"
  },
  "llama_server": {
    "status": "running",
    "url": "http://127.0.0.1:8080",
    "web_interface": "http://127.0.0.1:8080",
    "model": "Phi-4 Reasoning Plus"
  }
}
```

### 5. Access the web interface

Open the displayed URL in your browser:

```
http://127.0.0.1:8080
```

This opens llama.cpp's built-in chat interface, where you can interact with the model directly!

---

## Other Ways to Get the URL

### Option 1: Check the model status endpoint

```bash
curl http://localhost:3000/api/v1/models/status
```

Example response:
```json
{
  "model_id": "phi-4-reasoning",
  "model_name": "Phi-4 Reasoning Plus",
  "status": "running",
  "loaded_at": "2025-11-12T18:30:00.000000",
  "memory_usage_mb": null,
  "uptime_seconds": 45.5,
  "pid": 12345,
  "host": "127.0.0.1",
  "port": 8080,
  "server_url": "http://127.0.0.1:8080"
}
```

### Option 2: Use Swagger UI

1. Visit `http://localhost:3000/docs`
2. Find the `GET /` endpoint
3. Click "Try it out" and "Execute"
4. Look at `llama_server.web_interface` in the response

### Option 3: Use a Python script

```python
import requests

response = requests.get("http://localhost:3000/")
data = response.json()

if data["llama_server"]["status"] == "running":
    url = data["llama_server"]["web_interface"]
    print(f"llama-server is running: {url}")
    print(f"Current model: {data['llama_server']['model']}")
else:
    print("llama-server is not running")
    print(data["llama_server"]["message"])
```

---

## llama-server Web Interface Features

When you visit the llama-server web interface, you can:

- ✅ **Real-time chat**: Talk directly with the loaded model
- ✅ **Adjust parameters**: Change temperature, top-p, top-k, and more
- ✅ **View tokens**: See the number of generated tokens in real time
- ✅ **Performance metrics**: View inference speed and latency
- ✅ **Context management**: View and manage the conversation context

---

## Port Configuration

The default port is `8080`. To change it, edit `config/llamacpp-config.yaml`:

```yaml
default_host: "127.0.0.1"
default_port: 8080  # Change to another port
```

---

## Troubleshooting

### Problem: The URL is shown but cannot be accessed

**Possible causes**:
- The model is still loading
- A firewall is blocking the connection
- The port is in use by another program

**Solutions**:
1. Wait a few seconds for the model to finish loading
2. Check your firewall settings
3. Verify with the health check: `curl http://127.0.0.1:8080/health`

### Problem: llama_server status is stopped

**Solutions**:
1. Confirm the model is loaded: `curl http://localhost:3000/api/v1/models/status`
2. Check that the model file path is correct
3. Check the LlamaController log: `logs/app.log`

### Problem: Want to change the model

**Solution**:
```bash
# Switch to another model
curl -X POST http://localhost:3000/api/v1/models/switch \
  -H "Content-Type: application/json" \
  -d '{"model_id": "qwen3-coder-30b"}'
```

---

## Complete Workflow Example

```bash
# 1. Start LlamaController
python run.py

# 2. In another terminal, load a model
curl -X POST http://localhost:3000/api/v1/models/load \
  -H "Content-Type: application/json" \
  -d '{"model_id": "phi-4-reasoning"}'

# 3. Get the llama-server URL
curl http://localhost:3000/ | grep web_interface

# 4. Open http://127.0.0.1:8080 in your browser

# 5. Start chatting!
```

---

## Related Documents

- [API Test Report](./API_TEST_REPORT.md) - Complete API endpoint documentation
- [Quick Start Guide](./QUICKSTART.md) - Project setup and configuration
- [Testing Guide](../TESTING.md) - Complete integration tests

---

**Document updated**: 2025-11-12  
**Version**: 1.0
