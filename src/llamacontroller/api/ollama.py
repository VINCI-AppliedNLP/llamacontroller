"""
Ollama-compatible API endpoints.
These endpoints mimic Ollama's API for compatibility with existing clients.
"""

import logging
import httpx
import os
from datetime import datetime
import json
from typing import AsyncIterator, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from ..core.lifecycle import GpuInstance, ModelLifecycleManager
from ..models.lifecycle import ProcessStatus
from ..core.config import ConfigManager
from ..models.ollama import (
    GenerateRequest,
    GenerateResponse,
    ChatRequest,
    ChatResponse,
    ChatMessage,
    TagsResponse,
    ModelInfo as OllamaModelInfo,
    ModelDetails,
    ShowRequest,
    ShowResponse,
    ProcessResponse,
    RunningModel,
    DeleteRequest,
    ErrorResponse,
)
from .dependencies import get_lifecycle_manager, get_config_manager
from ..auth.dependencies import get_current_user
from ..db.models import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["ollama"])

# Ollama option names llama.cpp accepts unchanged
_PASSTHROUGH_OPTIONS = (
    "temperature", "top_p", "top_k", "seed", "repeat_penalty", "stop",
    "presence_penalty", "frequency_penalty",
)
_round_robin: Dict[str, int] = {}

def _now() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _ndjson(obj: dict) -> str:
    return json.dumps(obj) + "\n"


def _strip_tag(name: str) -> str:
    return name[: -len(":latest")] if name.endswith(":latest") else name


def _resolve_instance(lifecycle: ModelLifecycleManager, model_name: str) -> GpuInstance:
    """
    Find the running llama-server instance serving ``model_name``.

    When the same model is loaded on several GPUs, requests rotate between them.
    """
    model_id = _strip_tag(model_name)
    if lifecycle.config_manager.models.get_model(model_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Model not found: {model_name}",
        )
    matches = [i for i in lifecycle.gpu_instances.values() if i.model_id == model_id]
    running = [i for i in matches if i.adapter.get_status() == ProcessStatus.RUNNING]
    if not running:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Model '{model_name}' is not loaded. Load it first via /api/v1/models/load",
        )
    turn = _round_robin.get(model_id, 0)
    _round_robin[model_id] = turn + 1
    return running[turn % len(running)]


def _target(config: ConfigManager, instance: GpuInstance, endpoint: str):
    """Build the llama-server URL and auth headers for an instance."""
    host = config.llama_cpp.default_host
    if host in ("", "0.0.0.0"):
        host = "127.0.0.1"
    headers = {}
    if config.llama_cpp.api_key:
        headers["Authorization"] = f"Bearer {config.llama_cpp.api_key}"
    return f"http://{host}:{instance.port}{endpoint}", headers


def _upstream_message(body: bytes) -> str:
    text = body.decode("utf-8", "replace")
    try:
        err = json.loads(text).get("error", text)
        if isinstance(err, dict):
            err = err.get("message", text)
        return f"llama.cpp error: {err}"
    except (ValueError, AttributeError):
        return f"llama.cpp error: {text}"


def _upstream_failure(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"llama-server unreachable: {exc or type(exc).__name__}",
    )


async def _post_json(url: str, headers: dict, payload: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.post(url, json=payload, headers=headers)
    except httpx.RequestError as exc:
        raise _upstream_failure(exc)
    if response.status_code != 200:
        raise HTTPException(
            status_code=response.status_code, detail=_upstream_message(response.content)
        )
    return response.json()


async def _open_stream(url: str, headers: dict, payload: dict):
    """POST and return (client, response) once upstream accepted the request."""
    client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0))
    try:
        request = client.build_request("POST", url, json=payload, headers=headers)
        response = await client.send(request, stream=True)
    except httpx.RequestError as exc:
        await client.aclose()
        raise _upstream_failure(exc)
    if response.status_code != 200:
        body = await response.aread()
        await response.aclose()
        await client.aclose()
        raise HTTPException(
            status_code=response.status_code, detail=_upstream_message(body)
        )
    return client, response


async def _sse_events(response: httpx.Response) -> AsyncIterator[dict]:
    """Yield decoded JSON payloads of llama.cpp server-sent events."""
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            yield json.loads(data)
        except ValueError:
            continue


def _ms_to_ns(value) -> int:
    return int(float(value or 0) * 1_000_000)


def _stats(timings: dict, prompt_tokens, predicted_tokens) -> dict:
    prompt_ns = _ms_to_ns(timings.get("prompt_ms"))
    eval_ns = _ms_to_ns(timings.get("predicted_ms"))
    return {
        "total_duration": prompt_ns + eval_ns,
        "load_duration": 0,
        "prompt_eval_count": prompt_tokens if prompt_tokens is not None else timings.get("prompt_n"),
        "prompt_eval_duration": prompt_ns,
        "eval_count": predicted_tokens if predicted_tokens is not None else timings.get("predicted_n"),
        "eval_duration": eval_ns,
    }


def _sampling_options(options: Optional[dict], max_tokens_key: str) -> dict:
    """Map Ollama options onto llama.cpp / OpenAI sampling parameters."""
    mapped = {}
    for key, value in (options or {}).items():
        if key == "num_predict":
            mapped[max_tokens_key] = value
        elif key in _PASSTHROUGH_OPTIONS:
            mapped[key] = value
    return mapped


async def _stream_response(client, response, events) -> AsyncIterator[str]:
    try:
        async for chunk in events:
            yield chunk
    except httpx.HTTPError as exc:
        yield _ndjson({"error": f"llama-server stream failed: {exc}"})
    finally:
        await response.aclose()
        await client.aclose()


async def _generate_stream(model: str, response: httpx.Response) -> AsyncIterator[str]:
    final = {}
    async for event in _sse_events(response):
        if event.get("stop"):
            final = event
            break
        yield _ndjson(
            {
                "model": model,
                "created_at": _now(),
                "response": event.get("content", ""),
                "done": False,
            }
        )
    done = {
        "model": model,
        "created_at": _now(),
        "response": final.get("content", ""),
        "done": True,
        "done_reason": "length" if final.get("stop_type") == "limit" else "stop",
    }
    done.update(
        _stats(
            final.get("timings", {}),
            final.get("tokens_evaluated"),
            final.get("tokens_predicted"),
        )
    )
    yield _ndjson(done)


async def _chat_stream(model: str, response: httpx.Response) -> AsyncIterator[str]:
    finish = None
    usage: dict = {}
    timings: dict = {}
    async for event in _sse_events(response):
        usage = event.get("usage") or usage
        timings = event.get("timings") or timings
        for choice in event.get("choices") or []:
            finish = choice.get("finish_reason") or finish
            content = (choice.get("delta") or {}).get("content")
            if content:
                yield _ndjson(
                    {
                        "model": model,
                        "created_at": _now(),
                        "message": {"role": "assistant", "content": content},
                        "done": False,
                    }
                )
    done = {
        "model": model,
        "created_at": _now(),
        "message": {"role": "assistant", "content": ""},
        "done": True,
        "done_reason": "length" if finish == "length" else "stop",
    }
    done.update(_stats(timings, usage.get("prompt_tokens"), usage.get("completion_tokens")))
    yield _ndjson(done)


@router.post("/generate")
async def generate(
    request: GenerateRequest,
    current_user: User = Depends(get_current_user),
    lifecycle: ModelLifecycleManager = Depends(get_lifecycle_manager),
    config: ConfigManager = Depends(get_config_manager)
):
    """
    Generate completion from a prompt (Ollama-compatible endpoint).

    The request is routed to the llama-server instance that has
    ``request.model`` loaded.
    """
    logger.info(f"Generate request for model: {request.model}")
    instance = _resolve_instance(lifecycle, request.model)
    stream = request.stream if request.stream is not None else True
    prompt = f"{request.system}\n\n{request.prompt}" if request.system else request.prompt
    llama_request = {"prompt": prompt, "stream": stream}
    llama_request.update(_sampling_options(request.options, "n_predict"))
    url, headers = _target(config, instance, "/completion")

    if stream:
        client, response = await _open_stream(url, headers, llama_request)
        return StreamingResponse(
            _stream_response(client, response, _generate_stream(request.model, response)),
            media_type="application/x-ndjson",
        )

    data = await _post_json(url, headers, llama_request)
    return GenerateResponse(
        model=request.model,
        created_at=_now(),
        response=data.get("content", ""),
        done=True,
        done_reason="length" if data.get("stop_type") == "limit" else "stop",
        context=request.context,
        **_stats(
            data.get("timings", {}), data.get("tokens_evaluated"), data.get("tokens_predicted")
        ),
    )


@router.post("/chat")
async def chat(
    request: ChatRequest,
    current_user: User = Depends(get_current_user),
    lifecycle: ModelLifecycleManager = Depends(get_lifecycle_manager),
    config: ConfigManager = Depends(get_config_manager)
):
    """
    Chat completion endpoint (Ollama-compatible).

    The request is routed to the llama-server instance that has
    ``request.model`` loaded and sent to its OpenAI-compatible chat endpoint.
    """
    logger.info(f"Chat request for model: {request.model}")
    instance = _resolve_instance(lifecycle, request.model)
    stream = request.stream if request.stream is not None else True
    llama_request = {
        "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        "stream": stream,
    }
    llama_request.update(_sampling_options(request.options, "max_tokens"))
    url, headers = _target(config, instance, "/v1/chat/completions")

    if stream:
        client, response = await _open_stream(url, headers, llama_request)
        return StreamingResponse(
            _stream_response(client, response, _chat_stream(request.model, response)),
            media_type="application/x-ndjson",
        )

    data = await _post_json(url, headers, llama_request)
    choice = (data.get("choices") or [{}])[0]
    usage = data.get("usage") or {}
    return ChatResponse(
        model=request.model,
        created_at=_now(),
        message=ChatMessage(
            role="assistant",
            content=(choice.get("message") or {}).get("content") or "",
            images=None,
        ),
        done=True,
        done_reason="length" if choice.get("finish_reason") == "length" else "stop",
        **_stats(
            data.get("timings", {}), usage.get("prompt_tokens"), usage.get("completion_tokens")
        ),
    )

@router.get("/tags")
async def list_models(
    lifecycle: ModelLifecycleManager = Depends(get_lifecycle_manager),
    current_user: User = Depends(get_current_user)
):
    """
    List available models (Ollama-compatible endpoint).
    
    Returns:
        TagsResponse with list of models
    """
    try:
        models = lifecycle.get_available_models()
        
        ollama_models = []
        for model in models:
            # Get file size if file exists
            size = 0
            if os.path.exists(model.path):
                size = os.path.getsize(model.path)
            
            ollama_models.append(
                OllamaModelInfo(
                    name=model.id,
                    model=model.id,
                    modified_at=datetime.utcnow().isoformat() + "Z",
                    size=size,
                    digest=f"sha256:{model.id}",  # Simplified digest
                    details=ModelDetails(
                        format="gguf",
                        family=model.description or "unknown",
                        parameter_size=model.parameter_count or "unknown",
                        quantization_level=model.quantization or "unknown"
                    )
                )
            )
        
        return TagsResponse(models=ollama_models)
        
    except Exception as e:
        logger.error(f"Failed to list models: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list models: {str(e)}"
        )

@router.post("/show")
async def show_model(
    request: ShowRequest,
    lifecycle: ModelLifecycleManager = Depends(get_lifecycle_manager),
    current_user: User = Depends(get_current_user)
):
    """
    Show model information (Ollama-compatible endpoint).
    
    Args:
        request: ShowRequest with model name
        
    Returns:
        ShowResponse with model details
    """
    try:
        # Find model by ID
        wanted = request.name or request.model
        if not wanted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Either 'name' or 'model' is required"
            )
        model_config = lifecycle.config_manager.models.get_model(_strip_tag(wanted))
        
        if model_config is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Model not found: {wanted}"
            )
        
        # Build modelfile representation
        modelfile = f"FROM {model_config.path}\n"
        
        # Build parameters string
        params_list = []
        params_dict = model_config.parameters.model_dump()
        for key, value in params_dict.items():
            params_list.append(f"{key} {value}")
        parameters = "\n".join(params_list)
        
        response = ShowResponse(
            modelfile=modelfile,
            parameters=parameters,
            template="",  # Template info not available in our config
            details=ModelDetails(
                format="gguf",
                family=model_config.metadata.family or "unknown",
                parameter_size=model_config.metadata.parameter_count or "unknown",
                quantization_level=model_config.metadata.quantization or "unknown"
            )
        )
        
        return response
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to show model: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to show model: {str(e)}"
        )

@router.get("/version")
async def get_version():
    """
    Get Ollama-compatible version information.
    
    Returns:
        Version information
    """
    return {
        "version": "0.1.0",
        "go_version": "n/a",
        "git_commit": "llamacontroller"
    }

@router.get("/ps")
async def list_running_models(
    lifecycle: ModelLifecycleManager = Depends(get_lifecycle_manager),
    current_user: User = Depends(get_current_user)
):
    """
    List running models (Ollama-compatible endpoint).
    
    Returns:
        ProcessResponse with running models
    """
    try:
        running_models = []
        for instance in list(lifecycle.gpu_instances.values()):
            model = instance.model_config
            size = os.path.getsize(model.path) if os.path.exists(model.path) else 0
            running_models.append(RunningModel(
                name=model.id,
                model=model.id,
                size=size,
                digest=f"sha256:{model.id}",
                details=ModelDetails(
                    format="gguf",
                    family=model.metadata.family or "unknown",
                    parameter_size=model.metadata.parameter_count or "unknown",
                    quantization_level=model.metadata.quantization or "unknown"
                ),
                expires_at=datetime.utcnow().isoformat() + "Z",
                size_vram=instance.memory_used_mb * 1024 * 1024
            ))
        
        return ProcessResponse(models=running_models)
        
    except Exception as e:
        logger.error(f"Failed to list running models: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list running models: {str(e)}"
        )

@router.delete("/delete")
async def delete_model(
    request: DeleteRequest,
    lifecycle: ModelLifecycleManager = Depends(get_lifecycle_manager),
    current_user: User = Depends(get_current_user)
):
    """
    Delete a model (Ollama-compatible endpoint).
    
    Note: This endpoint is not fully supported as we don't manage model files,
    only model configurations.
    
    Args:
        request: DeleteRequest with model name
        
    Returns:
        Success response
    """
    logger.warning(f"Delete model requested but not supported: {request.name}")
    
    # We don't actually delete models, just return an error
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Model deletion is not supported. LlamaController manages model configurations, not model files."
    )
