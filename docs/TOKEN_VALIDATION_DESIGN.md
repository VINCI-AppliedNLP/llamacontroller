# Token Validation and API Proxy Design Document

## Problem Analysis

### Issues Found

1. **Web UI token creation works correctly**
   - ✅ Tokens can be created successfully in the Web UI (`/tokens`)
   - ✅ Tokens are stored in the database
   - ✅ Tokens are displayed correctly in the UI

2. **llama.cpp API Key limitation**
   - ⚠️ llama-server sets the API key at startup via the `--api-key` parameter
   - ⚠️ Once started, the API key cannot be changed dynamically
   - ⚠️ This conflicts with LlamaController's multi-token design

3. **Missing token validation layer (security vulnerability)**
   - ❌ The Ollama-compatible API endpoints (`/api/generate`, `/api/chat`, etc.) currently have **no** token validation
   - ❌ Requests are proxied directly to llama.cpp, bypassing the authentication system
   - ❌ Anyone can access these endpoints

### Current Architecture Problem

```
Problem architecture:
Client request → Ollama API endpoint → Proxied directly to llama.cpp (no validation ❌)
                ↓
          No Authentication!

Expected architecture:
Client request → Ollama API endpoint → Token validation ✓ → Proxy to llama.cpp
                ↓
        Authorization: Bearer <token>
```

## Solutions

### Option 1: Token validation proxy layer (recommended) ✅

**Approach:**
1. Add a token validation dependency to the Ollama API endpoints
2. Validate the user's API token (Bearer token)
3. After validation succeeds, proxy to llama.cpp
4. If llama.cpp has an API key enabled, replace the header when proxying

**Architecture:**
```
Client 
  ↓
Authorization: Bearer llc_xxx (user token)
  ↓
Ollama API endpoint (FastAPI)
  ↓
Token validation middleware
  ↓ (validation passed)
Proxy layer
  ↓
Authorization: Bearer <llama-cpp-key> (fixed key, optional)
  ↓
llama.cpp server
```

**Pros:**
- ✅ No need to modify llama.cpp
- ✅ Supports multiple user tokens
- ✅ Usage can be logged per token
- ✅ Rate limiting per token is possible
- ✅ Flexible permission control

**Cons:**
- Requires modifying existing code
- Extra validation overhead (very small)

### Option 2: Don't use llama.cpp's API key (simplified option)

**Approach:**
- Don't set `--api-key` when starting llama.cpp
- Perform token validation only in the LlamaController layer
- llama.cpp listens only on localhost and is not exposed externally

**Pros:**
- ✅ Simple to implement
- ✅ No need to handle API key replacement

**Cons:**
- ⚠️ If the llama.cpp port is leaked, it could be accessed directly

## Implementation Plan

### Phase 1: Add the token validation dependency

**File:** `src/llamacontroller/auth/dependencies.py`

Add the function:
```python
async def verify_api_token(
    authorization: str = Header(None),
    db: Session = Depends(get_db)
) -> User:
    """
    Verify the API token (Bearer token)
    
    Used for authentication on the Ollama API endpoints
    """
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="Missing authorization header"
        )
    
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization format. Use: Bearer <token>"
        )
    
    token = authorization[7:]  # Remove "Bearer "
    
    # Verify token
    api_token = crud.verify_api_token(db, token)
    if not api_token:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token"
        )
    
    # Get user
    user = crud.get_user_by_id(db, api_token.user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=401,
            detail="User not active"
        )
    
    # Update last_used_at
    crud.update_token_last_used(db, api_token.id)
    
    return user
```

### Phase 2: Modify the Ollama API endpoints

**File:** `src/llamacontroller/api/ollama.py`

Modify all endpoints to add token validation:

```python
from ..auth.dependencies import verify_api_token

@router.post("/generate")
async def generate(
    request: GenerateRequest,
    user: User = Depends(verify_api_token),  # Add token validation
    lifecycle: ModelLifecycleManager = Depends(verify_model_loaded),
    config: ConfigManager = Depends(get_config_manager)
):
    # ... existing code
```

### Phase 3: Update the proxy logic

**File:** `src/llamacontroller/api/ollama.py`

If llama.cpp uses an API key, it must be replaced when proxying:

```python
async def _proxy_to_llama_cpp(
    endpoint: str,
    method: str,
    config: ConfigManager,
    json_data: dict | None = None,
    stream: bool = False,
    llama_api_key: str | None = None  # New parameter
) -> httpx.Response:
    """Proxy the request to llama.cpp"""
    base_url = _get_llama_cpp_url(config)
    url = f"{base_url}{endpoint}"
    
    headers = {}
    if llama_api_key:
        headers["Authorization"] = f"Bearer {llama_api_key}"
    
    async with httpx.AsyncClient(timeout=300.0) as client:
        if method.upper() == "POST":
            response = await client.post(
                url, 
                json=json_data,
                headers=headers
            )
        # ...
```

### Phase 4: Configure the llama.cpp API Key (optional)

**File:** `config/llamacpp-config.yaml`

```yaml
llama_cpp:
  executable_path: "C:\\path\\to\\llama-server.exe"
  default_host: "127.0.0.1"
  default_port: 8080
  api_key: "llama-internal-key-2024"  # Optional, fixed key for internal use
  log_level: "info"
```

**File:** `src/llamacontroller/models/config.py`

```python
class LlamaCppConfig(BaseModel):
    executable_path: str
    default_host: str = "127.0.0.1"
    default_port: int = 8080
    api_key: Optional[str] = None  # New
    # ...
```

**File:** `src/llamacontroller/core/adapter.py`

```python
def start_server(self, model_path: str, params: ModelParameters, ...):
    # ...
    cmd = [
        self.config.executable_path,
        "-m", model_path,
        "--host", host,
        "--port", str(port),
    ]
    
    # If an API key is configured, add it to the command line
    if self.config.api_key:
        cmd.extend(["--api-key", self.config.api_key])
    
    # ...
```

## Security Considerations

### 1. Token format
- Use the `llc_` prefix to identify LlamaController tokens
- At least 32 bytes of randomness
- Example: `llc_a7f3e9d2c1b4f8e6d5a3c9b7e4f2d8c6`

### 2. Token storage
- Store only the token hash in the database
- Use SHA-256 hashing
- The original token is shown only once, at creation

### 3. llama.cpp API Key
- Used only for internal communication
- Not exposed externally
- Can be left empty (disabled)

### 4. Network isolation
- llama.cpp listens only on 127.0.0.1
- Not exposed directly to the internet
- All external access must go through LlamaController

## Test Plan

### 1. Token validation tests
```bash
# Test access without a token (should fail)
curl -X POST http://localhost:3000/api/generate \
  -H "Content-Type: application/json" \
  -d '{"model":"phi-4","prompt":"Hello"}'

# Test an invalid token (should fail)
curl -X POST http://localhost:3000/api/generate \
  -H "Authorization: Bearer invalid_token" \
  -H "Content-Type: application/json" \
  -d '{"model":"phi-4","prompt":"Hello"}'

# Test a valid token (should succeed)
curl -X POST http://localhost:3000/api/generate \
  -H "Authorization: Bearer llc_xxx" \
  -H "Content-Type: application/json" \
  -d '{"model":"phi-4","prompt":"Hello"}'
```

### 2. Token management tests
```bash
# Create a token
curl -X POST http://localhost:3000/api/v1/tokens \
  -H "Cookie: session_id=xxx" \
  -H "Content-Type: application/json" \
  -d '{"name":"test-token","expires_days":30}'

# List tokens
curl http://localhost:3000/api/v1/tokens \
  -H "Cookie: session_id=xxx"

# Delete a token
curl -X DELETE http://localhost:3000/api/v1/tokens/1 \
  -H "Cookie: session_id=xxx"
```

## Implementation Priority

### Must implement (P0)
1. ✅ Token validation dependency function
2. ✅ Add token validation to the Ollama API endpoints
3. ✅ Test the token validation flow

### Recommended (P1)
4. ⏳ Add API usage statistics (per token)
5. ⏳ Add token rate limiting
6. ⏳ Audit logging of API calls

### Optional (P2)
7. ⏳ llama.cpp API key support
8. ⏳ Finer-grained token permissions (read/write)
9. ⏳ Token usage quotas

## Summary

### Current status
- ❌ Ollama API endpoints have no token validation (security vulnerability)
- ✅ Token creation works correctly
- ✅ Session authentication works correctly (Web UI)

### Solution
- Implement a token validation proxy layer
- Add the `verify_api_token` dependency to the Ollama API endpoints
- llama.cpp uses an optional internal API key
- Validate only LlamaController tokens, then forward internally to llama.cpp

### Expected outcome
- ✅ All API access requires a valid token
- ✅ Supports multiple users and multiple tokens
- ✅ Usage of each token can be tracked
- ✅ Flexible permission and rate-limit control

---

**Document version**: 1.0  
**Created**: 2025-11-12  
**Status**: Design phase
