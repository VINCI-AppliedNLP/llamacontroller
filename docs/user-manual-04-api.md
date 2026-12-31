# 4. API Reference

LlamaController provides Ollama-compatible REST API endpoints for model inference and management. All API requests require authentication via Bearer token.

## Authentication

- Include your API token in the `Authorization` header:
  ```
  Authorization: Bearer <your_token>
  ```

## Endpoints

### How inference requests are routed

`/api/generate` and `/api/chat` are proxied to the llama-server instance that has the requested model **loaded** (load it first with `POST /api/v1/models/load`; it is not loaded automatically).

- A trailing `:latest` on the model name is ignored (`phi-4-reasoning:latest` = `phi-4-reasoning`).
- If the same model runs on several GPUs, requests are distributed round-robin across the running instances.
- `/api/generate` is sent to llama.cpp `/completion`; `/api/chat` to its OpenAI-compatible `/v1/chat/completions`.
- `stream` defaults to `true` (Ollama behavior): the response is newline-delimited JSON (`application/x-ndjson`) with a final `"done": true` object. Set `"stream": false` for a single JSON response.
- Supported `options`: `num_predict` (mapped to `n_predict` / `max_tokens`), `temperature`, `top_p`, `top_k`, `seed`, `repeat_penalty`, `stop`, `presence_penalty`, `frequency_penalty`. Other options are ignored.
- Final objects include Ollama-style statistics: `total_duration`, `load_duration` (always 0), `prompt_eval_count`, `prompt_eval_duration`, `eval_count`, `eval_duration` (nanoseconds), and `done_reason` (`stop` or `length`).

### 1. Generate Completion

**POST /api/generate**

Request:
```json
{
  "model": "phi-4-reasoning",
  "prompt": "Hello, world!",
  "system": "Optional system prompt",
  "stream": false,
  "options": {"temperature": 0.7, "num_predict": 128}
}
```
Response (`stream: false`):
```json
{
  "model": "phi-4-reasoning",
  "created_at": "2026-01-01T12:00:00Z",
  "response": "Hi! How can I help you today?",
  "done": true,
  "done_reason": "stop",
  "total_duration": 1200000000,
  "prompt_eval_count": 5,
  "eval_count": 9
}
```

### 2. Chat Completion

**POST /api/chat**

Request:
```json
{
  "model": "phi-4-reasoning",
  "messages": [
    {"role": "user", "content": "Tell me a joke."}
  ],
  "stream": false
}
```
Response (`stream: false`):
```json
{
  "model": "phi-4-reasoning",
  "created_at": "2026-01-01T12:00:00Z",
  "message": {"role": "assistant", "content": "Why did the llama cross the road? To get to the other side!"},
  "done": true,
  "done_reason": "stop"
}
```
When streaming, each line is `{"message": {"role": "assistant", "content": "<chunk>"}, "done": false}` followed by the final `done: true` line. A failure mid-stream is reported as a line `{"error": "..."}`.

### 3. List Models

**GET /api/tags** — lists all configured models (loaded or not).

Response:
```json
{
  "models": [
    {
      "name": "phi-4-reasoning",
      "model": "phi-4-reasoning",
      "size": 9053116192,
      "digest": "sha256:phi-4-reasoning",
      "details": {"format": "gguf", "family": "phi", "parameter_size": "14B", "quantization_level": "Q4_K_M"}
    }
  ]
}
```

### 4. Show Model Details

**POST /api/show** — accepts `model` or `name`; a trailing `:latest` is ignored.

Request:
```json
{
  "model": "phi-4-reasoning"
}
```
Response: `modelfile`, `parameters`, `template` (always empty) and `details` (`format`, `family`, `parameter_size`, `quantization_level`). Returns 400 if neither `model` nor `name` is given and 404 for an unknown model.

### 5. List Running Models

**GET /api/ps** — lists every loaded model instance (one entry per GPU instance).

Response:
```json
{
  "models": [
    {"name": "phi-4-reasoning", "model": "phi-4-reasoning", "size": 9053116192, "size_vram": 9663676416, "details": {...}}
  ]
}
```

### 6. Version

**GET /api/version** — Ollama-compatible version information (does not require authentication).

### 7. Delete Model

**DELETE /api/delete** — not supported. Always returns `501 Not Implemented`, because LlamaController manages model configurations, not model files.

## Error Handling

- Errors return an HTTP status code and a JSON message in `detail`:
  ```json
  {
    "detail": "Model 'phi-4-reasoning' is not loaded. Load it first via /api/v1/models/load"
  }
  ```
- Status codes: `404` unknown model, `503` model known but not loaded, `502` llama-server unreachable, `501` delete. Errors returned by llama-server keep their status code, with the message prefixed `llama.cpp error:`.

## Shutdown Window API (root only)

Scheduled shutdown windows are managed under `/api/v1/windows` and require the **root** role (see [Web UI](user-manual-06-web-ui.md#scheduled-shutdown-windows)):

- `GET /api/v1/windows`, `POST /api/v1/windows`
- `GET /api/v1/windows/{id}`, `PATCH /api/v1/windows/{id}` (enable/disable), `DELETE /api/v1/windows/{id}` (cancel or delete)

While a window is active, `POST /api/v1/models/load` and model switching return `409`.

## API Token Management

- Generate and manage tokens in the Web UI under "Tokens".

## Advanced Features

- Multi-GPU: Use the `gpu_id` parameter when loading models via API (see Multi-GPU section).
- All endpoints support JSON requests and responses.

---
