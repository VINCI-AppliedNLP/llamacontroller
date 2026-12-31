"""
Time-window shutdown/reload management API.

All endpoints are root-only (see docs/plans/scheduled-model-lifecycle.md).
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import status as http_status
from sqlalchemy.orm import Session

from llamacontroller.api.dependencies import get_db, get_window_scheduler
from llamacontroller.auth.dependencies import require_root
from llamacontroller.core.scheduler import (
    WindowConflictError,
    next_occurrence_start,
    recurring_occurrence_end,
    reenable_fields,
)
from llamacontroller.db import crud
from llamacontroller.db.models import User
from llamacontroller.models.schedule import (
    CancelResponse,
    CreateWindowRequest,
    UpdateWindowRequest,
    WindowListResponse,
    WindowOut,
    check_future_window,
)

router = APIRouter(prefix="/api/v1/windows", tags=["windows"])


def get_client_ip(request: Request) -> Optional[str]:
    return request.client.host if request.client else None


def _window_fields(window) -> dict:
    """Shape a stored window row for occurrence helpers."""
    return {
        "recurrence": window.recurrence,
        "weekday": window.weekday,
        "start_time": window.start_time,
        "end_time": window.end_time,
        "start_at": window.start_at,
        "end_at": window.end_at,
    }


def _enrich(window, now: datetime) -> WindowOut:
    """WindowOut plus the next-fire datetime (display/countdown)."""
    out = WindowOut.from_row(window)
    if window.status == "pending":
        if window.enabled:
            out.next_fire_at = next_occurrence_start(_window_fields(window), now)
    elif window.status == "active":
        if window.recurrence == "none":
            out.next_fire_at = window.end_at
        elif window.last_start_date is not None:
            out.next_fire_at = recurring_occurrence_end(
                window.start_time, window.end_time, window.last_start_date
            )
    return out


@router.get("", response_model=WindowListResponse)
async def list_windows(
    status: Optional[str] = None,
    enabled: Optional[bool] = None,
    limit: int = 100,
    _: User = Depends(require_root),
    db: Session = Depends(get_db),
):
    """List shutdown windows (filters: status, enabled, limit)."""
    if limit < 1 or limit > 500:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="limit must be between 1 and 500",
        )
    now = datetime.now()
    rows = crud.list_windows(db, status=status, enabled=enabled, limit=limit)
    return WindowListResponse(windows=[_enrich(w, now) for w in rows])


@router.post("", response_model=WindowOut, status_code=http_status.HTTP_201_CREATED)
async def create_window(
    request: Request,
    payload: CreateWindowRequest,
    current_user: User = Depends(require_root),
    db: Session = Depends(get_db),
):
    """Create a shutdown window."""
    now = datetime.now()

    # domain validation: one-shot must be in the future / within horizon
    try:
        check_future_window(payload, now)
    except ValueError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # duplicate: same name + recurrence + same times, among pending/active
    duplicate = crud.find_duplicate_window(
        db,
        name=payload.name,
        recurrence=payload.recurrence,
        weekday=payload.weekday,
        start_time=payload.start_time,
        end_time=payload.end_time,
        start_at=payload.start_at,
        end_at=payload.end_at,
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="duplicate window (same name, recurrence and times)",
        )

    row = crud.create_window(
        db,
        name=payload.name,
        recurrence=payload.recurrence,
        weekday=payload.weekday,
        start_time=payload.start_time,
        end_time=payload.end_time,
        start_at=payload.start_at,
        end_at=payload.end_at,
        enabled=True,
        status="pending",
        created_by=current_user.username if current_user else None,
    )

    crud.create_audit_log(
        db,
        action="window_create",
        success=True,
        user_id=current_user.id if current_user else None,
        resource=str(row.id),
        details=f"window '{row.name or row.id}' created",
        ip_address=get_client_ip(request),
    )

    return _enrich(row, now)


@router.get("/{window_id}", response_model=WindowOut)
async def get_window(
    window_id: int,
    _: User = Depends(require_root),
    db: Session = Depends(get_db),
):
    """Get a single shutdown window."""
    row = crud.get_window(db, window_id)
    if row is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="window not found",
        )
    return _enrich(row, datetime.now())


@router.delete("/{window_id}", response_model=CancelResponse)
async def delete_window(
    request: Request,
    window_id: int,
    purge: bool = False,
    current_user: User = Depends(require_root),
    db: Session = Depends(get_db),
):
    """Cancel a window (kept for history); ``purge=true`` hard-deletes it instead.

    Pending windows are cancelled; active windows are cancelled and their models
    restored. With ``purge=true`` pending, cancelled and expired windows are
    removed (active ones return 409).
    """
    row = crud.get_window(db, window_id)
    if row is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="window not found",
        )
    label = row.name or row.id
    user_id = current_user.id if current_user else None

    if purge:
        if row.status == "active":
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT,
                detail="window is active; cancel it before deleting",
            )
        crud.delete_window(db, window_id)
        crud.create_audit_log(
            db,
            action="window_delete",
            success=True,
            user_id=user_id,
            resource=str(window_id),
            details=f"window '{label}' deleted",
            ip_address=get_client_ip(request),
        )
        return CancelResponse(success=True, message="deleted")

    if row.status == "active":
        scheduler = get_window_scheduler()
        try:
            result = await scheduler.cancel_active(db, window_id)
        except LookupError as exc:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        except WindowConflictError as exc:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        errors = result["errors"]
        crud.create_audit_log(
            db,
            action="window_cancel",
            success=not errors,
            user_id=user_id,
            resource=str(window_id),
            details=f"active window '{label}' cancelled"
                    + (f"; {len(errors)} reload(s) failed: {'; '.join(errors)}" if errors else ""),
            ip_address=get_client_ip(request),
        )
        if errors:
            return CancelResponse(
                success=False,
                message=f"cancelled; {len(errors)} model(s) failed to reload: "
                        + "; ".join(errors),
            )
        return CancelResponse(success=True, message="cancelled")

    if row.status != "pending":
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail=f"window is {row.status} and cannot be cancelled",
        )

    # mark cancelled + clear snapshot (history is kept)
    crud.update_window_state(
        db, row,
        status="cancelled",
        enabled=False,
        active_snapshot=None,
    )

    crud.create_audit_log(
        db,
        action="window_cancel",
        success=True,
        user_id=user_id,
        resource=str(row.id),
        details=f"window '{label}' cancelled",
        ip_address=get_client_ip(request),
    )

    return CancelResponse(success=True, message="cancelled")


@router.patch("/{window_id}", response_model=WindowOut)
async def update_window_enabled(
    window_id: int,
    payload: UpdateWindowRequest,
    current_user: User = Depends(require_root),
    db: Session = Depends(get_db),
):
    """Toggle enabled flag. Only pending windows can be toggled."""
    row = crud.get_window(db, window_id)
    if row is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="window not found",
        )
    if row.status != "pending":
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail=f"window is {row.status} and cannot be toggled",
        )

    now = datetime.now()
    if payload.enabled and not row.enabled:
        try:
            fields = reenable_fields(row, now)
        except ValueError as exc:
            raise HTTPException(
                status_code=http_status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
    else:
        fields = {"enabled": payload.enabled}
    crud.update_window(db, row, **fields)
    return _enrich(row, now)

