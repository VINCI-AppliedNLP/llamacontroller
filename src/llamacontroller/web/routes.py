"""
Web UI Routes for LlamaController

Provides web-based interface for managing llama.cpp models.
Uses HTMX for dynamic interactions and Jinja2 for server-side rendering.
"""

import inspect
import logging
import math
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..api.dependencies import get_lifecycle_manager, get_window_scheduler
from ..auth.dependencies import get_current_user_from_session, get_optional_user_from_session
from ..auth.service import AuthService
from ..auth.utils import get_client_ip
from ..core.lifecycle import ModelLifecycleManager
from ..core.scheduler import (
    WindowConflictError,
    blackout_message,
    get_active_blackout,
    next_occurrence_start,
    recurring_occurrence_end,
    reenable_fields,
)
from ..db.base import get_db
from ..db.models import User
from ..models.schedule import CreateWindowRequest, check_future_window, snapshot_count

# Initialize logger
logger = logging.getLogger(__name__)

# Initialize router
router = APIRouter(tags=["Web UI"])

# Starlette < 0.29 only accepts TemplateResponse(name, context); Starlette 1.0
# only accepts TemplateResponse(request, name, context).
_NAME_FIRST_TEMPLATES = (
    list(inspect.signature(Jinja2Templates.TemplateResponse).parameters)[1] == "name"
)


class _CompatTemplates(Jinja2Templates):
    def TemplateResponse(self, name: str, context: dict, **kwargs):
        if _NAME_FIRST_TEMPLATES:
            return super().TemplateResponse(name, context, **kwargs)
        return super().TemplateResponse(context["request"], name, context, **kwargs)


# Initialize templates
templates = _CompatTemplates(directory="src/llamacontroller/web/templates")

# Debug: Print when this module is loaded
print("[DEBUG] routes.py module loaded/reloaded!")


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def root(
    request: Request,
    user: Optional[User] = Depends(get_optional_user_from_session)
):
    """Root endpoint - redirect to dashboard if logged in, otherwise to login."""
    print(f"[DEBUG] / (root) endpoint called, user: {user.username if user else 'None'}")
    if user:
        print(f"[DEBUG] Redirecting to /dashboard")
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    print(f"[DEBUG] Redirecting to /login")
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page(
    request: Request,
    error: Optional[str] = None,
    next: Optional[str] = None
):
    """Display login page."""
    print(f"[DEBUG] /login endpoint called")
    return templates.TemplateResponse(
        "login.html",
        {
            "request": request,
            "error": error,
            "next": next
        }
    )


@router.post("/login", include_in_schema=False)
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """Process login form submission."""
    from ..auth.utils import get_client_ip, get_user_agent
    
    auth_service = AuthService(db)
    
    # Get request info
    ip_address = get_client_ip(request)
    user_agent = get_user_agent(request)
    
    # Authenticate user
    success, error_msg, user = auth_service.authenticate_user(username, password, ip_address)
    if not success or user is None:
        return templates.TemplateResponse(
            "login.html",
            {
                "request": request,
                "error": error_msg or "Invalid username or password",
                "username": username,
                "next": next
            },
            status_code=status.HTTP_401_UNAUTHORIZED
        )
    
    # Create session
    login_response = auth_service.create_session(user, ip_address, user_agent)
    
    # Determine redirect URL - use next parameter if valid, otherwise dashboard
    redirect_url = "/dashboard"
    if (
        next
        and next.startswith("/")
        and not next.startswith("//")
        and "\\" not in next
        and not any(ord(c) < 32 for c in next)
    ):
        # Only allow same-site relative paths; browsers treat "/\" like "//"
        redirect_url = next
    
    # Set session cookie
    response = RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key="session_id",
        value=login_response.session_id,
        httponly=True,
        max_age=auth_service.session_timeout,
        samesite="lax"
    )
    
    return response


@router.get("/logout", include_in_schema=False)
async def logout(
    request: Request,
    db: Session = Depends(get_db)
):
    """Logout user and destroy session."""
    from ..auth.utils import get_client_ip
    
    session_id = request.cookies.get("session_id")
    if session_id:
        auth_service = AuthService(db)
        ip_address = get_client_ip(request)
        auth_service.logout(session_id, ip_address)
    
    response = RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    response.delete_cookie(key="session_id")
    return response


def _blackout_state(blackout, lifecycle_manager) -> str:
    """Fingerprint of what a shutdown window shows; the dashboard reloads when it changes."""
    if not blackout:
        return ""
    instances = ",".join(sorted(str(k) for k in getattr(lifecycle_manager, "gpu_instances", None) or {}))
    return f"{blackout['end']:%Y-%m-%dT%H:%M}|{blackout['restoring']}|{instances}"


def _dashboard_shutdowns(db, user, now) -> list:
    """The next shutdown for everyone; root also gets the two after it."""
    return _upcoming_windows(db, now)[:3 if user.is_root() else 1]


def _schedule_state(shutdowns) -> str:
    """Fingerprint of the next-shutdown card."""
    return "|".join(f"{w['id']}@{w['next_fire_at']:%Y-%m-%dT%H:%M}" for w in shutdowns)


def _window_context(db, user, lifecycle_manager) -> dict:
    """Shutdown-window values every dashboard render needs."""
    now = datetime.now()
    blackout = get_active_blackout(db, now)
    shutdowns = _dashboard_shutdowns(db, user, now)
    return {
        "next_shutdown": shutdowns[0] if shutdowns else None,
        "next_shutdown_seconds": (
            math.ceil((shutdowns[0]["next_fire_at"] - now).total_seconds()) if shutdowns else 0
        ),
        "later_shutdowns": shutdowns[1:],
        "schedule_state": _schedule_state(shutdowns),
        "blackout": blackout,
        "blackout_state": _blackout_state(blackout, lifecycle_manager),
        "can_manage_windows": user.is_root(),
    }


@router.get("/dashboard/blackout", include_in_schema=False)
async def dashboard_blackout_state(
    user: Optional[User] = Depends(get_optional_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager),
    db: Session = Depends(get_db)
):
    """Cheap poll used by the dashboard to notice a window starting, ending or changing."""
    if user is None:
        return {"state": None, "schedule": None}
    now = datetime.now()
    blackout = get_active_blackout(db, now)
    return {
        "state": _blackout_state(blackout, lifecycle_manager),
        "schedule": _schedule_state(_dashboard_shutdowns(db, user, now)),
    }


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard(
    request: Request,
    user: User = Depends(get_current_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager),
    db: Session = Depends(get_db)
):
    """Display main dashboard."""
    print(f"[DEBUG] /dashboard endpoint called by user: {user.username}")
    
    # Get current model status
    print(f"[DEBUG] Getting model status...")
    status_info = await lifecycle_manager.get_status()
    
    # Get GPU statuses (for multi-GPU support)
    print(f"[DEBUG] Getting GPU statuses...")
    gpu_statuses = await lifecycle_manager.get_all_gpu_statuses()
    
    # Get hardware GPU detection status
    print(f"[DEBUG] Calling detect_gpu_hardware() from dashboard...")
    hardware_gpu_status = await lifecycle_manager.detect_gpu_hardware()
    print(f"[DEBUG] detect_gpu_hardware() completed, gpu_count={hardware_gpu_status.gpu_count}")
    
    # Get available models
    available_models = lifecycle_manager.config_manager.models.models
    model_memory_estimates = lifecycle_manager.get_model_memory_estimates()

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "user": user,
            "status": status_info,
            "gpu_statuses": gpu_statuses,
            "hardware_gpu_status": hardware_gpu_status,
            "available_models": available_models,
            "model_memory_estimates": model_memory_estimates,
            **_window_context(db, user, lifecycle_manager),
            "active_page": "dashboard"
        }
    )


@router.post("/dashboard/load-model", include_in_schema=False)
async def load_model_ui(
    request: Request,
    selected_model: str = Form(...),
    gpu_id: str = Form("0"),  # GPU ID from form (comma-separated: "0", "1", or "0,1")
    user: User = Depends(get_current_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager),
    db: Session = Depends(get_db)
):
    """Load a model on specified GPU(s) (HTMX endpoint)."""
    try:
        blackout = get_active_blackout(db, datetime.now())
        if blackout:
            raise Exception(blackout_message(blackout))

        # Load model on specified GPU
        # Memory sufficiency is checked inside lifecycle_manager.load_model()
        result = await lifecycle_manager.load_model(selected_model, gpu_id)
        
        # Get updated GPU statuses and available models
        gpu_statuses = await lifecycle_manager.get_all_gpu_statuses()
        hardware_gpu_status = await lifecycle_manager.detect_gpu_hardware()
        status_info = await lifecycle_manager.get_status()
        available_models = lifecycle_manager.config_manager.models.models
        model_memory_estimates = lifecycle_manager.get_model_memory_estimates()
        
        return templates.TemplateResponse(
            "partials/dashboard_content.html",
            {
                "request": request,
                "status": status_info,
                "gpu_statuses": gpu_statuses,
                "hardware_gpu_status": hardware_gpu_status,
                "available_models": available_models,
                "model_memory_estimates": model_memory_estimates,
                **_window_context(db, user, lifecycle_manager),
                "message": result.message,
                "message_type": "success"
            }
        )
    except Exception as e:
        gpu_statuses = await lifecycle_manager.get_all_gpu_statuses()
        hardware_gpu_status = await lifecycle_manager.detect_gpu_hardware()
        status_info = await lifecycle_manager.get_status()
        available_models = lifecycle_manager.config_manager.models.models
        model_memory_estimates = lifecycle_manager.get_model_memory_estimates()
        
        # Get server logs to help diagnose the error (if any adapter exists)
        server_logs = []
        
        return templates.TemplateResponse(
            "partials/dashboard_content.html",
            {
                "request": request,
                "status": status_info,
                "gpu_statuses": gpu_statuses,
                "hardware_gpu_status": hardware_gpu_status,
                "available_models": available_models,
                "model_memory_estimates": model_memory_estimates,
                **_window_context(db, user, lifecycle_manager),
                "message": f"Failed to load model: {str(e)}",
                "message_type": "error",
                "server_logs": server_logs
            }
        )


@router.post("/dashboard/unload-model", include_in_schema=False)
async def unload_model_ui(
    request: Request,
    instance_key: str = Form(None),
    gpu_id: str = Form(None),
    user: User = Depends(get_current_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager),
    db: Session = Depends(get_db)
):
    """Unload model from specified GPU(s) (HTMX endpoint)."""
    unload_key = instance_key or gpu_id
    if not unload_key:
        raise Exception("No instance_key or gpu_id provided")
    try:
        await lifecycle_manager.unload_model(unload_key)
        
        # Get updated GPU statuses and available models
        gpu_statuses = await lifecycle_manager.get_all_gpu_statuses()
        hardware_gpu_status = await lifecycle_manager.detect_gpu_hardware()
        status_info = await lifecycle_manager.get_status()
        available_models = lifecycle_manager.config_manager.models.models
        model_memory_estimates = lifecycle_manager.get_model_memory_estimates()
        
        return templates.TemplateResponse(
            "partials/dashboard_content.html",
            {
                "request": request,
                "status": status_info,
                "gpu_statuses": gpu_statuses,
                "hardware_gpu_status": hardware_gpu_status,
                "available_models": available_models,
                "model_memory_estimates": model_memory_estimates,
                **_window_context(db, user, lifecycle_manager),
                "message": f"Successfully unloaded model ({unload_key})",
                "message_type": "success"
            }
        )
    except Exception as e:
        gpu_statuses = await lifecycle_manager.get_all_gpu_statuses()
        hardware_gpu_status = await lifecycle_manager.detect_gpu_hardware()
        status_info = await lifecycle_manager.get_status()
        available_models = lifecycle_manager.config_manager.models.models
        model_memory_estimates = lifecycle_manager.get_model_memory_estimates()
        return templates.TemplateResponse(
            "partials/dashboard_content.html",
            {
                "request": request,
                "status": status_info,
                "gpu_statuses": gpu_statuses,
                "hardware_gpu_status": hardware_gpu_status,
                "available_models": available_models,
                "model_memory_estimates": model_memory_estimates,
                **_window_context(db, user, lifecycle_manager),
                "message": f"Failed to unload model ({unload_key}): {str(e)}",
                "message_type": "error"
            }
        )


@router.get("/dashboard/refresh", include_in_schema=False)
async def refresh_dashboard(
    request: Request,
    user: Optional[User] = Depends(get_optional_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager),
    db: Session = Depends(get_db)
):
    """Refresh dashboard content (HTMX endpoint for auto-refresh)."""
    # Check if this is an HTMX request
    is_htmx_request = request.headers.get("HX-Request") == "true"
    
    # If not an HTMX request, redirect to full dashboard page
    # This handles direct browser navigation to /dashboard/refresh
    if not is_htmx_request:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    
    # Check if user session is valid - if not, redirect to login
    # This is an HTMX endpoint, so we use HX-Redirect for full page navigation
    if user is None:
        logger.info("Session expired during dashboard refresh, redirecting to login")
        return HTMLResponse(
            content="",
            status_code=200,  # HTMX requires 2xx status to process HX-Redirect
            headers={"HX-Redirect": "/login?error=Session expired, please login again&next=/dashboard"}
        )
    
    logger.debug(f"/dashboard/refresh endpoint called by user: {user.username}")
    
    # Get current model status
    status_info = await lifecycle_manager.get_status()
    
    # Get GPU statuses (for multi-GPU support)
    gpu_statuses = await lifecycle_manager.get_all_gpu_statuses()
    
    # Get hardware GPU detection status
    hardware_gpu_status = await lifecycle_manager.detect_gpu_hardware()
    
    # Get available models
    available_models = lifecycle_manager.config_manager.models.models
    model_memory_estimates = lifecycle_manager.get_model_memory_estimates()

    return templates.TemplateResponse(
        "partials/dashboard_content.html",
        {
            "request": request,
            "status": status_info,
            "gpu_statuses": gpu_statuses,
            "hardware_gpu_status": hardware_gpu_status,
            "available_models": available_models,
            "model_memory_estimates": model_memory_estimates,
            **_window_context(db, user, lifecycle_manager)
        }
    )

@router.post("/dashboard/switch-model", include_in_schema=False)
async def switch_model_ui(
    request: Request,
    selected_model: str = Form(...),
    user: User = Depends(get_current_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager),
    db: Session = Depends(get_db)
):
    """Switch to a different model (HTMX endpoint)."""
    try:
        blackout = get_active_blackout(db, datetime.now())
        if blackout:
            raise Exception(blackout_message(blackout))
        result = await lifecycle_manager.switch_model(selected_model)
        status_info = await lifecycle_manager.get_status()
        
        return templates.TemplateResponse(
            "partials/model_status.html",
            {
                "request": request,
                "status": status_info,
                "message": f"Successfully switched to model: {selected_model}",
                "message_type": "success"
            }
        )
    except Exception as e:
        status_info = await lifecycle_manager.get_status()
        return templates.TemplateResponse(
            "partials/model_status.html",
            {
                "request": request,
                "status": status_info,
                "message": f"Failed to switch model: {str(e)}",
                "message_type": "error"
            }
        )


@router.get("/tokens", response_class=HTMLResponse, include_in_schema=False)
async def tokens_page(
    request: Request,
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db)
):
    """Display token management page."""
    from ..db import crud
    
    # Get user's tokens
    tokens = crud.get_user_api_tokens(db, user.id)
    
    return templates.TemplateResponse(
        "tokens.html",
        {
            "request": request,
            "user": user,
            "tokens": tokens,
            "active_page": "tokens"
        }
    )


@router.post("/tokens/create", include_in_schema=False)
async def create_token_ui(
    request: Request,
    token_name: str = Form(""),
    token_value: Optional[str] = Form(None),
    expires_days: Optional[str] = Form(None),
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db)
):
    """Create a new API token (HTMX endpoint)."""
    import hashlib

    from ..db import crud

    def render(message, message_type, new_token=None):
        return templates.TemplateResponse(
            "partials/token_list.html",
            {
                "request": request,
                "tokens": crud.get_user_api_tokens(db, user.id),
                "new_token": new_token,
                "message": message,
                "message_type": message_type,
            },
        )

    token_name = token_name.strip()
    if not token_name:
        return render("Token name is required.", "error")
    if len(token_name) > 100:
        return render("Token name must be at most 100 characters.", "error")

    expires_days_int = None
    if expires_days and expires_days.strip():
        try:
            expires_days_int = int(expires_days)
        except ValueError:
            return render("Invalid expiry days: must be a whole number.", "error")
        if expires_days_int <= 0 or expires_days_int > 365:
            return render("Invalid expiry days: must be between 1 and 365.", "error")

    custom_token = None
    if token_value and token_value.strip():
        custom_token = token_value.strip()
        if len(custom_token) < 8 or len(custom_token) > 256:
            return render("Token value must be 8-256 characters long.", "error")
        digest = hashlib.sha256(custom_token.encode()).hexdigest()
        if crud.get_api_token_by_hash(db, digest) is not None:
            return render("This token value is already in use. Choose another.", "error")

    try:
        token_obj, plain_token = crud.create_api_token(
            db, user.id, token_name, expires_days_int, custom_token
        )
        crud.create_audit_log(
            db,
            action="create_token",
            success=True,
            user_id=user.id,
            resource=str(token_obj.id),
            ip_address=get_client_ip(request),
            details=f"token name: {token_name}",
        )
    except Exception:
        db.rollback()
        logger.exception("Failed to create API token")
        return render("Failed to create token.", "error")

    return render(
        f"Token '{token_name}' created successfully. Copy it now, it won't be shown again!",
        "success",
        plain_token,
    )


@router.delete("/tokens/{token_id}", include_in_schema=False)
async def delete_token_ui(
    request: Request,
    token_id: int,
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db)
):
    """Delete an API token (HTMX endpoint)."""
    from ..db import crud
    
    try:
        # Get token and verify ownership
        token = crud.get_api_token_by_id(db, token_id)
        if not token or token.user_id != user.id:
            raise HTTPException(status_code=404, detail="Token not found")
        
        # Delete token
        crud.delete_api_token(db, token)
        crud.create_audit_log(
            db,
            action="delete_token",
            success=True,
            user_id=user.id,
            resource=str(token_id),
            ip_address=get_client_ip(request),
        )
        
        # Get updated token list
        tokens = crud.get_user_api_tokens(db, user.id)
        
        return templates.TemplateResponse(
            "partials/token_list.html",
            {
                "request": request,
                "tokens": tokens,
                "message": "Token deleted successfully",
                "message_type": "success"
            }
        )
    except Exception as e:
        db.rollback()
        tokens = crud.get_user_api_tokens(db, user.id)
        message = e.detail if isinstance(e, HTTPException) else "Failed to delete token."
        return templates.TemplateResponse(
            "partials/token_list.html",
            {
                "request": request,
                "tokens": tokens,
                "message": message,
                "message_type": "error"
            }
        )


@router.get("/logs", response_class=HTMLResponse, include_in_schema=False)
async def logs_page(
    request: Request,
    user: User = Depends(get_current_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager)
):
    """Display logs viewer page."""
    # Get recent logs from any loaded GPU instance
    try:
        # Debug: Check what GPU instances are loaded
        loaded_gpus = list(lifecycle_manager.gpu_instances.keys())
        logger.info(f"Logs page - Loaded GPU instances: {loaded_gpus}")
        
        logs = await lifecycle_manager.get_server_logs(gpu_id=None, lines=100)
        logger.info(f"Logs page - Retrieved {len(logs)} log lines")
    except Exception as e:
        logger.error(f"Error fetching logs: {e}", exc_info=True)
        logs = [f"Error fetching logs: {str(e)}"]
    
    return templates.TemplateResponse(
        "logs.html",
        {
            "request": request,
            "user": user,
            "logs": logs,
            "active_page": "logs"
        }
    )


@router.get("/logs/refresh", include_in_schema=False)
async def refresh_logs(
    request: Request,
    user: Optional[User] = Depends(get_optional_user_from_session),
    lifecycle_manager: ModelLifecycleManager = Depends(get_lifecycle_manager)
):
    """Refresh logs (HTMX endpoint)."""
    # Check if this is an HTMX request
    is_htmx_request = request.headers.get("HX-Request") == "true"
    
    # If not an HTMX request, redirect to full logs page
    # This handles direct browser navigation to /logs/refresh
    if not is_htmx_request:
        return RedirectResponse(url="/logs", status_code=status.HTTP_302_FOUND)
    
    # Check if user session is valid - if not, redirect to login
    # This is an HTMX endpoint, so we use HX-Redirect for full page navigation
    if user is None:
        logger.info("Session expired during logs refresh, redirecting to login")
        return HTMLResponse(
            content="",
            status_code=200,  # HTMX requires 2xx status to process HX-Redirect
            headers={"HX-Redirect": "/login?error=Session expired, please login again&next=/logs"}
        )
    
    try:
        logs = await lifecycle_manager.get_server_logs(gpu_id=None, lines=100)
    except Exception as e:
        logs = [f"Error fetching logs: {str(e)}"]
    
    return templates.TemplateResponse(
        "partials/logs_content.html",
        {
            "request": request,
            "logs": logs
        }
    )

@router.get("/api-ui", include_in_schema=False)
async def api_ui_redirect(
    request: Request,
    user: User = Depends(get_current_user_from_session)
):
    """Redirect to FastAPI interactive API documentation."""
    return RedirectResponse(url="/docs", status_code=status.HTTP_302_FOUND)


# ============================================================================
# Scheduled shutdown windows (read-only for everyone, configuration is root-only)
# ============================================================================
_WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _require_admin_web(user: User) -> None:
    """Raise 403 if the current user is not root (schedule configuration)."""
    if not user.is_root():
        raise HTTPException(status_code=403, detail="Root privileges required")


def _window_fields(row) -> dict:
    """Shape a stored window row for occurrence helpers."""
    return {
        "recurrence": row.recurrence,
        "weekday": row.weekday,
        "start_time": row.start_time,
        "end_time": row.end_time,
        "start_at": row.start_at,
        "end_at": row.end_at,
    }


def _next_fire(row, now):
    """Compute the next firing datetime shown for a window row (or None)."""
    try:
        if row.status == "pending":
            if not row.enabled:
                return None
            return next_occurrence_start(_window_fields(row), now)
        if row.status == "active":
            if row.recurrence == "none":
                return row.end_at
            if row.last_start_date is not None and row.start_time and row.end_time:
                return recurring_occurrence_end(row.start_time, row.end_time, row.last_start_date)
    except Exception:
        return None
    return None


def _window_display(row, now) -> dict:
    """Shape a stored window row for template rendering."""
    recurrence = row.recurrence
    if recurrence == "none":
        recurrence_label = "One-shot"
        if row.start_at and row.end_at:
            window_desc = f"{row.start_at:%Y-%m-%d %H:%M} → {row.end_at:%Y-%m-%d %H:%M}"
        else:
            window_desc = "—"
    elif recurrence == "daily":
        recurrence_label = "Daily"
        window_desc = f"{row.start_time}–{row.end_time}"
    else:
        recurrence_label = "Weekly"
        day = _WEEKDAY_NAMES[row.weekday] if row.weekday is not None and 0 <= row.weekday <= 6 else "?"
        window_desc = f"{row.start_time}–{row.end_time} every {day}"
    return {
        "id": row.id,
        "name": row.name or f"Shutdown period #{row.id}",
        "recurrence": recurrence,
        "recurrence_label": recurrence_label,
        "window_desc": window_desc,
        "status": row.status,
        "enabled": bool(row.enabled),
        "next_fire_at": _next_fire(row, now),
        "snapshot_count": snapshot_count(row.active_snapshot),
        "consecutive_failures": row.consecutive_failures or 0,
        "last_error": row.last_error,
        "created_at": row.created_at,
        "created_by": row.created_by,
    }


def _fetch_windows(db, now):
    """Fetch and group all windows for the windows page."""
    from ..db import crud

    rows = crud.list_windows(db, limit=500)
    windows = [_window_display(w, now) for w in rows]
    pending = sorted(
        [w for w in windows if w["status"] == "pending"],
        key=lambda w: (w["next_fire_at"] is None, w["next_fire_at"] or datetime.max),
    )
    active = [w for w in windows if w["status"] == "active"]
    cancelled = [w for w in windows if w["status"] == "cancelled"]
    expired = [w for w in windows if w["status"] == "expired"]
    counts = {
        "pending": len(pending),
        "active": len(active),
        "cancelled": len(cancelled),
        "expired": len(expired),
    }
    return {
        "pending_windows": pending,
        "active_windows": active,
        "cancelled_windows": cancelled,
        "expired_windows": expired,
        "counts": counts,
    }


def _upcoming_windows(db, now):
    """Enabled windows that will start again, soonest first.

    Includes a recurring window that is active now, since it fires again later.
    """
    from ..db import crud

    out = []
    try:
        rows = [
            row
            for state in ("pending", "active")
            for row in crud.list_windows(db, status=state, enabled=True, limit=500)
        ]
    except Exception:
        logger.exception("Could not list shutdown windows")
        return out
    for row in rows:
        try:
            next_start = next_occurrence_start(_window_fields(row), now)
        except Exception:
            continue
        if next_start is None:
            continue
        display = _window_display(row, now)
        display["next_fire_at"] = next_start
        out.append(display)
    out.sort(key=lambda w: w["next_fire_at"])
    return out


def _error_message(exc) -> str:
    """Render a human-readable error message from a validation error."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        errors = errors()
    if errors:
        parts = []
        for err in errors:
            loc = ".".join(str(p) for p in err.get("loc", ()))
            msg = err.get("msg", "")
            parts.append(f"{loc}: {msg}" if loc else msg)
        return "; ".join(parts)
    return str(exc)


@router.get("/windows", response_class=HTMLResponse, include_in_schema=False)
async def windows_page(
    request: Request,
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db),
):
    """Display the schedules page; non-root users only see live schedules."""
    now = datetime.now()
    if not user.is_root():
        from ..db import crud

        return templates.TemplateResponse(
            "windows_readonly.html",
            {
                "request": request,
                "user": user,
                "active_page": "windows",
                "active_windows": [
                    _window_display(w, now)
                    for w in crud.list_windows(db, status="active", enabled=True, limit=500)
                ],
                "scheduled_windows": [
                    w for w in _upcoming_windows(db, now) if w["status"] == "pending"
                ],
            },
        )
    data = _fetch_windows(db, now)
    return templates.TemplateResponse(
        "windows.html",
        {
            "request": request,
            "user": user,
            "active_page": "windows",
            "message": None,
            "message_type": None,
            **data,
        },
    )


@router.post("/windows", include_in_schema=False)
async def create_window_ui(
    request: Request,
    name: Optional[str] = Form(None),
    recurrence: str = Form("daily"),
    weekday: Optional[str] = Form(None),
    start_time: Optional[str] = Form(None),
    end_time: Optional[str] = Form(None),
    start_at: Optional[str] = Form(None),
    end_at: Optional[str] = Form(None),
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db),
):
    """Create a shutdown window via HTMX (admin-only)."""
    _require_admin_web(user)
    from ..db import crud

    now = datetime.now()

    def _parse_dt(value):
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        return datetime.fromisoformat(value)

    try:
        payload = {"name": name, "recurrence": recurrence}
        if recurrence == "none":
            payload["start_at"] = _parse_dt(start_at)
            payload["end_at"] = _parse_dt(end_at)
        else:
            payload["start_time"] = (start_time or "").strip() or None
            payload["end_time"] = (end_time or "").strip() or None
            if weekday is not None and weekday.strip():
                payload["weekday"] = int(weekday)
        req = CreateWindowRequest(**payload)
        check_future_window(req, now)
    except Exception as exc:
        data = _fetch_windows(db, now)
        return templates.TemplateResponse(
            "partials/window_list.html",
            {"request": request, "user": user, "message": _error_message(exc), "message_type": "error", **data},
        )

    duplicate = crud.find_duplicate_window(
        db,
        name=req.name,
        recurrence=req.recurrence,
        weekday=req.weekday,
        start_time=req.start_time,
        end_time=req.end_time,
        start_at=req.start_at,
        end_at=req.end_at,
    )
    if duplicate is not None:
        data = _fetch_windows(db, now)
        return templates.TemplateResponse(
            "partials/window_list.html",
            {"request": request, "user": user, "message": "A shutdown period with the same name, recurrence and times already exists", "message_type": "error", **data},
        )

    row = crud.create_window(
        db,
        name=req.name,
        recurrence=req.recurrence,
        weekday=req.weekday,
        start_time=req.start_time,
        end_time=req.end_time,
        start_at=req.start_at,
        end_at=req.end_at,
        enabled=True,
        status="pending",
        created_by=user.username if user else None,
    )
    crud.create_audit_log(
        db,
        action="window_create",
        success=True,
        user_id=user.id if user else None,
        resource=str(row.id),
        details=f"window '{row.name or row.id}' created (web)",
        ip_address=get_client_ip(request),
    )
    data = _fetch_windows(db, now)
    return templates.TemplateResponse(
        "partials/window_list.html",
        {"request": request, "user": user, "message": f"Shutdown period '{row.name or row.id}' created", "message_type": "success", **data},
    )


def _windows_response(request, user, db, now, msg, msg_type):
    data = _fetch_windows(db, now)
    return templates.TemplateResponse(
        "partials/window_list.html",
        {"request": request, "user": user, "message": msg, "message_type": msg_type, **data},
    )


@router.delete("/windows/{window_id}", include_in_schema=False)
async def cancel_window_ui(
    request: Request,
    window_id: int,
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db),
):
    """Cancel a pending or active window (HTMX endpoint, admin-only)."""
    _require_admin_web(user)
    from ..db import crud

    now = datetime.now()
    row = crud.get_window(db, window_id)
    if row is None:
        return _windows_response(request, user, db, now, "Shutdown period not found", "error")
    label = row.name or row.id
    user_id = user.id if user else None

    if row.status == "active":
        try:
            result = await get_window_scheduler().cancel_active(db, window_id)
        except HTTPException as exc:
            return _windows_response(request, user, db, now, str(exc.detail), "error")
        except (LookupError, WindowConflictError) as exc:
            return _windows_response(request, user, db, now, str(exc), "error")
        errors = result["errors"]
        crud.create_audit_log(
            db,
            action="window_cancel",
            success=not errors,
            user_id=user_id,
            resource=str(window_id),
            details=f"active window '{label}' cancelled (web)"
                    + (f"; {len(errors)} reload(s) failed: {'; '.join(errors)}" if errors else ""),
            ip_address=get_client_ip(request),
        )
        if errors:
            return _windows_response(
                request, user, db, now,
                f"Shutdown period '{label}' cancelled, but {len(errors)} model(s) failed to reload: "
                + "; ".join(errors),
                "error",
            )
        return _windows_response(request, user, db, now, f"Shutdown period '{label}' cancelled", "success")

    if row.status != "pending":
        msg, msg_type = f"Shutdown period is {row.status} and cannot be cancelled", "error"
    else:
        crud.update_window_state(db, row, status="cancelled", enabled=False, active_snapshot=None)
        crud.create_audit_log(
            db,
            action="window_cancel",
            success=True,
            user_id=user_id,
            resource=str(row.id),
            details=f"window '{label}' cancelled (web)",
            ip_address=get_client_ip(request),
        )
        msg, msg_type = f"Shutdown period '{label}' cancelled", "success"
    return _windows_response(request, user, db, now, msg, msg_type)


@router.post("/windows/{window_id}/toggle", include_in_schema=False)
async def toggle_window_ui(
    request: Request,
    window_id: int,
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db),
):
    """Enable/disable a pending window (HTMX endpoint, admin-only)."""
    _require_admin_web(user)
    from ..db import crud

    now = datetime.now()
    row = crud.get_window(db, window_id)
    if row is None:
        return _windows_response(request, user, db, now, "Shutdown period not found", "error")
    if row.status != "pending":
        return _windows_response(
            request, user, db, now, f"Shutdown period is {row.status} and cannot be toggled", "error"
        )
    label = row.name or row.id
    if row.enabled:
        fields = {"enabled": False}
    else:
        try:
            fields = reenable_fields(row, now)
        except ValueError as exc:
            return _windows_response(request, user, db, now, str(exc), "error")
    crud.update_window(db, row, **fields)
    state = "enabled" if row.enabled else "disabled"
    crud.create_audit_log(
        db,
        action=f"window_{'enable' if row.enabled else 'disable'}",
        success=True,
        user_id=user.id if user else None,
        resource=str(row.id),
        details=f"window '{label}' {state} (web)",
        ip_address=get_client_ip(request),
    )
    return _windows_response(request, user, db, now, f"Shutdown period '{label}' {state}", "success")


@router.delete("/windows/{window_id}/purge", include_in_schema=False)
async def delete_window_ui(
    request: Request,
    window_id: int,
    user: User = Depends(get_current_user_from_session),
    db: Session = Depends(get_db),
):
    """Permanently delete a non-active window (HTMX endpoint, admin-only)."""
    _require_admin_web(user)
    from ..db import crud

    now = datetime.now()
    row = crud.get_window(db, window_id)
    if row is None:
        return _windows_response(request, user, db, now, "Shutdown period not found", "error")
    if row.status == "active":
        return _windows_response(
            request, user, db, now, "Shutdown period is active; cancel it before deleting", "error"
        )
    label = row.name or row.id
    crud.delete_window(db, window_id)
    crud.create_audit_log(
        db,
        action="window_delete",
        success=True,
        user_id=user.id if user else None,
        resource=str(window_id),
        details=f"window '{label}' deleted (web)",
        ip_address=get_client_ip(request),
    )
    return _windows_response(request, user, db, now, f"Shutdown period '{label}' deleted", "success")

