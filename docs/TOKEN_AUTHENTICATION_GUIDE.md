# Token Authentication Guide

## Overview

LlamaController implements a complete token authentication system that lets multiple users securely access the llama.cpp service through API tokens.

## Architecture

```
Client application
  ↓
Authorization: Bearer llc_xxx (user token)
  ↓
LlamaController (localhost:3000)
  ├─ Token validation ✓
  ├─ Permission check ✓
  └─ Proxy request
      ↓
  Authorization: Bearer <internal-key> (optional)
      ↓
llama.cpp server (localhost:8080)
  └─ Listens on localhost only
```

## Configure the llama.cpp API Key (Optional)

### 1. Edit the configuration file

Edit `config/llamacpp-config.yaml`:

```yaml
llama_cpp:
  executable_path: "C:\\path\\to\\llama-server.exe"
  default_host: "127.0.0.1"
  default_port: 8080
  
  # Enable llama-server internal authentication (optional, recommended for production)
  api_key: "your-secure-internal-key-2024"
  
  # Or leave it disabled (development)
  # api_key: null
  
  log_level: "info"
  restart_on_crash: true
  max_restart_attempts: 3
  timeout_seconds: 300
```

### 2. When to use the llama.cpp API Key

**Recommended (set api_key):**
- ✅ Production environments
- ✅ Multi-tenant deployments
- ✅ When an extra security layer is needed

**Can be left disabled (api_key: null):**
- ✅ Development and test environments
- ✅ llama-server listens on localhost only
- ✅ A firewall is already in place

### 3. Security notes

- **llama.cpp API key**: used only for internal communication between LlamaController and llama-server
- **Users do not need to know it**: the key is transparent to users
- **Users use LlamaController tokens**: the format is `llc_xxx`

## Creating and Using API Tokens

### Method 1: Create via the Web UI

1. Log in to the Web UI: `http://localhost:3000/login`
   ```
   Username: admin
   Password: admin123
   ```

2. Open the token management page: `http://localhost:3000/tokens`

3. Click the "Create New Token" button

4. Fill in the details:
   - **Name**: token name (for example: my-app-token)
   - **Expires Days**: number of days until expiry (1-365); leave empty for no expiry

5. Copy the generated token (it is shown only once!)
   ```
   llc_a7f3e9d2c1b4f8e6d5a3c9b7e4f2d8c6a1b5c9
   ```

### Method 2: Create via the API

```bash
# First log in to get a session
curl -X POST http://localhost:3000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin123"}'

# Create a token using the session
curl -X POST http://localhost:3000/api/v1/tokens \
  -H "Cookie: session_id=YOUR_SESSION_ID" \
  -H "Content-Type: application/json" \
  -d '{"name":"my-api-token","expires_days":30}'
```

## Accessing the API with a Token

### Ollama-Compatible API

All Ollama API endpoints require token authentication:

```bash
# Text generation
curl -X POST http://localhost:3000/api/generate \
  -H "Authorization: Bearer llc_your_token_here" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "phi-4-reasoning",
    "prompt": "Hello, how are you?",
    "stream": false
  }'

# Chat completion
curl -X POST http://localhost:3000/api/chat \
  -H "Authorization: Bearer llc_your_token_here" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "phi-4-reasoning",
    "messages": [
      {"role": "user", "content": "What is AI?"}
    ]
  }'

# List models
curl http://localhost:3000/api/tags \
  -H "Authorization: Bearer llc_your_token_here"
```

### Python Example

```python
import requests

# Configuration
BASE_URL = "http://localhost:3000"
API_TOKEN = "llc_your_token_here"

headers = {
    "Authorization": f"Bearer {API_TOKEN}",
    "Content-Type": "application/json"
}

# Text generation
response = requests.post(
    f"{BASE_URL}/api/generate",
    headers=headers,
    json={
        "model": "phi-4-reasoning",
        "prompt": "Explain quantum computing",
        "stream": False
    }
)

print(response.json())
```

### JavaScript/Node.js Example

```javascript
const axios = require('axios');

const BASE_URL = 'http://localhost:3000';
const API_TOKEN = 'llc_your_token_here';

const headers = {
  'Authorization': `Bearer ${API_TOKEN}`,
  'Content-Type': 'application/json'
};

// Chat completion
axios.post(`${BASE_URL}/api/chat`, {
  model: 'phi-4-reasoning',
  messages: [
    { role: 'user', content: 'What is machine learning?' }
  ]
}, { headers })
  .then(response => console.log(response.data))
  .catch(error => console.error(error));
```

## Token Management

### List all tokens

```bash
curl http://localhost:3000/api/v1/tokens \
  -H "Cookie: session_id=YOUR_SESSION_ID"
```

### Deactivate a token

```bash
curl -X PATCH http://localhost:3000/api/v1/tokens/1 \
  -H "Cookie: session_id=YOUR_SESSION_ID" \
  -H "Content-Type: application/json" \
  -d '{"is_active": false}'
```

### Delete a token

```bash
curl -X DELETE http://localhost:3000/api/v1/tokens/1 \
  -H "Cookie: session_id=YOUR_SESSION_ID"
```

## Error Handling

### Common Errors

**401 Unauthorized - Missing token**
```json
{
  "detail": "Missing authorization header. Use: Authorization: Bearer <token>"
}
```
Solution: add the Authorization header

**401 Unauthorized - Invalid token**
```json
{
  "detail": "Invalid or expired token"
}
```
Solution: check that the token is correct, or create a new token

**401 Unauthorized - Expired token**
```json
{
  "detail": "Invalid or expired token"
}
```
Solution: create a new token

**403 Forbidden - No permission**
```json
{
  "detail": "User not active"
}
```
Solution: contact an administrator to activate the account

## Security Best Practices

### 1. Token security

✅ **DO:**
- Store tokens in environment variables
- Use HTTPS (in production)
- Rotate tokens regularly
- Create a separate token for each application
- Set a reasonable expiration time

❌ **DON'T:**
- Don't hard-code tokens in code
- Don't commit tokens to Git
- Don't pass tokens in URLs
- Don't share tokens

### 2. llama.cpp API Key security

✅ **DO:**
- Use a strong random key
- Store it only in the configuration file
- Don't expose it externally
- Change it regularly (requires a service restart)

❌ **DON'T:**
- Don't use a simple password
- Don't print it in logs
- Don't commit it to version control

### 3. Network security

✅ **DO:**
- Have llama-server listen on 127.0.0.1 only
- Restrict access with a firewall
- Consider using a reverse proxy (Nginx/Caddy)
- Enable HTTPS

## Compatibility with Ollama

### Similarities

- ✅ API endpoints are compatible (/api/generate, /api/chat, etc.)
- ✅ Request/response formats are compatible
- ✅ Ollama client libraries can be used

### Differences

- ⚠️ **Token authentication required**: Ollama has no authentication by default, while LlamaController requires a token
- ⚠️ **Authorization Header**: you must add `Authorization: Bearer llc_xxx`

### Adapting Ollama clients

Most Ollama clients support setting headers:

```python
# Python ollama library
import ollama

client = ollama.Client(
    host='http://localhost:3000',
    headers={'Authorization': 'Bearer llc_your_token_here'}
)

response = client.generate(
    model='phi-4-reasoning',
    prompt='Hello!'
)
```

## Monitoring and Auditing

### View token usage

A token's `last_used_at` field is updated automatically:

```bash
curl http://localhost:3000/api/v1/tokens \
  -H "Cookie: session_id=YOUR_SESSION_ID"
```

Example response:
```json
{
  "tokens": [
    {
      "id": 1,
      "name": "my-app-token",
      "created_at": "2025-11-12T10:00:00Z",
      "last_used_at": "2025-11-12T17:30:00Z",
      "expires_at": null,
      "is_active": true
    }
  ],
  "total": 1
}
```

### Audit logs

All API calls are recorded in the audit log (if enabled).

## Troubleshooting

### Token does not work

1. Check the token format: it should start with `llc_`
2. Check that the token is active: `is_active: true`
3. Check whether the token has expired: `expires_at`
4. Check that the user is active: contact an administrator

### Cannot connect to llama-server

1. Check that llama-server is running
2. Check that the port is correct (default 8080)
3. If an API key is enabled, check that the configuration is correct

### Permission errors

- The Web UI requires a session cookie; the API also accepts the session via the `X-Session-ID` request header (it takes precedence over the cookie, and the Bearer token is checked last)
- API calls usually use a Bearer token
- Roles: `user`, `admin`, `root`. `root` includes all `admin` permissions and is the only role that can manage scheduled shutdown windows (`/api/v1/windows`, the `/windows` page); only root can modify or delete a root user (otherwise 403 is returned)

### Login lockout

After `max_login_attempts` consecutive failed logins, the account is locked for `lockout_duration` seconds; once the lockout expires, the failure count starts over. A session is valid for `session_timeout` seconds. All three settings are configured in the `authentication` section of `config/auth-config.yaml` (defaults when no config is loaded are 3600 / 5 / 300).

### Token creation limits

- A token name cannot be blank, and is at most 100 characters in the Web UI
- A custom token value must be 8-256 characters long; if left empty, a secure 43-character token is generated automatically
- A newly created token is shown only once after creation (the Web UI provides a "Copy" button); times in the list are shown in the browser's local time zone, and hovering shows the UTC time

## Summary

### Token validation flow

1. The user creates a token (`llc_xxx`) in the Web UI
2. The client application calls the API with the token
3. LlamaController validates the token
4. Once validated, the request is proxied to llama-server
5. If llama-server has an API key enabled, the internal key is added automatically
6. The result is returned to the client

### Two-layer authentication

```
Outer layer: user token (llc_xxx)
  ├─ Multi-user support
  ├─ Usage can be tracked
  ├─ Can be revoked independently
  └─ Flexible permission control

Inner layer: llama.cpp API Key (optional)
  ├─ Protects internal communication
  ├─ Fixed key
  ├─ Requires a restart to change
  └─ Extra security layer
```

---

**Document version**: 1.0  
**Created**: 2025-11-12  
**Updated**: 2025-11-12
