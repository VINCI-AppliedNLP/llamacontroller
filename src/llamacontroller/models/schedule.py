"""
Pydantic models for scheduled shutdown windows.

A *window* is a time slot in which all currently loaded models are shut down
at the start time and reloaded at the end time. See
``docs/plans/SCHEDULED_MODEL_LIFECYCLE.md``.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RECURRENCE_KINDS = ("none", "daily", "weekly")
WINDOW_STATUSES = ("pending", "active", "cancelled", "expired")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_HORIZON_DAYS = 30


# ---------------------------------------------------------------------------
# Snapshot serialization helpers (pure)
# ---------------------------------------------------------------------------

def serialize_snapshot(snapshot: List[dict]) -> Optional[str]:
    """Serialize a list of {gpu_id, model_id} dicts to JSON text (or None)."""
    if not snapshot:
        return None
    return json.dumps([{"gpu_id": g, "model_id": m} for g, m in (
        (i["gpu_id"], i["model_id"]) for i in snapshot
    )])


def deserialize_snapshot(raw: Optional[str]) -> List[dict]:
    """Deserialize snapshot JSON text back to a list of {gpu_id, model_id} dicts."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if isinstance(item, dict) and item.get("gpu_id") and item.get("model_id"):
            out.append({"gpu_id": str(item["gpu_id"]), "model_id": str(item["model_id"])})
    return out


def snapshot_count(raw: Optional[str]) -> int:
    return len(deserialize_snapshot(raw))


# ---------------------------------------------------------------------------
# Request model
# ---------------------------------------------------------------------------

class CreateWindowRequest(BaseModel):
    """Payload for POST /api/v1/windows."""

    model_config = ConfigDict(protected_namespaces=())

    name: Optional[str] = Field(None, max_length=200, description="Optional user label")
    recurrence: Literal["none", "daily", "weekly"] = "none"
    weekday: Optional[int] = Field(None, ge=0, le=6, description="0=Mon..6=Sun (weekly only)")
    start_time: Optional[str] = Field(None, description="HH:MM (recurring only)")
    end_time: Optional[str] = Field(None, description="HH:MM (recurring only)")
    start_at: Optional[datetime] = Field(None, description="Absolute datetime (one-shot only)")
    end_at: Optional[datetime] = Field(None, description="Absolute datetime (one-shot only)")

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        return v or None

    @field_validator("start_at", "end_at")
    @classmethod
    def _require_local_time(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None and v.tzinfo is not None:
            raise ValueError("use server local time without a timezone offset")
        return v

    @model_validator(mode="after")
    def _validate_shape(self):
        if self.recurrence == "none":
            missing = [f for f, v in (("start_at", self.start_at), ("end_at", self.end_at)) if v is None]
            if missing:
                raise ValueError(f"one-shot window requires: {', '.join(missing)}")
            if self.start_time is not None or self.end_time is not None or self.weekday is not None:
                raise ValueError("one-shot window must not set start_time/end_time/weekday")
            if self.end_at <= self.start_at:
                raise ValueError("end_at must be after start_at")
        else:
            for field_name, value in (("start_time", self.start_time), ("end_time", self.end_time)):
                if value is None:
                    raise ValueError(f"recurring window requires {field_name}")
                if not HHMM_RE.match(value):
                    raise ValueError(f"{field_name} must be HH:MM (00:00-23:59)")
            if self.start_time == self.end_time:
                raise ValueError("start_time must differ from end_time")
            if self.recurrence == "weekly" and self.weekday is None:
                raise ValueError("weekly window requires weekday (0=Mon..6=Sun)")
            if self.recurrence != "weekly" and self.weekday is not None:
                raise ValueError("weekday is only valid for weekly windows")
            if self.start_at is not None or self.end_at is not None:
                raise ValueError("recurring window must not set start_at/end_at")
        return self


def check_future_window(req: CreateWindowRequest, now: datetime) -> None:
    """Reject one-shot windows whose start is not in the future.

    Raises:
        ValueError: with a human-readable message.
    """
    if req.recurrence != "none":
        return  # recurring windows have no absolute-time constraint
    if req.start_at is None or req.start_at <= now:
        raise ValueError("start_at must be in the future")
    horizon = now + timedelta(days=MAX_HORIZON_DAYS)
    if req.start_at > horizon:
        raise ValueError(f"start_at must be within {MAX_HORIZON_DAYS} days")
    if req.end_at is not None and req.end_at > horizon + timedelta(days=1):
        raise ValueError(f"end_at must be within {MAX_HORIZON_DAYS + 1} days")


def windows_match(a: dict, b: dict) -> bool:
    """Return True if two window dicts (request or stored) are duplicates."""
    return (
        a.get("name") == b.get("name")
        and a.get("recurrence") == b.get("recurrence")
        and a.get("weekday") == b.get("weekday")
        and a.get("start_time") == b.get("start_time")
        and a.get("end_time") == b.get("end_time")
        and a.get("start_at") == b.get("start_at")
        and a.get("end_at") == b.get("end_at")
    )


# ---------------------------------------------------------------------------
# Response model
# ---------------------------------------------------------------------------

class SnapshotInstance(BaseModel):
    gpu_id: str
    model_id: str


class WindowOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: int
    name: Optional[str]
    recurrence: str
    weekday: Optional[int]
    start_time: Optional[str]
    end_time: Optional[str]
    start_at: Optional[datetime]
    end_at: Optional[datetime]
    enabled: bool
    status: str
    last_start_date: Optional[str]
    active_snapshot: List[SnapshotInstance]
    snapshot_count: int
    consecutive_failures: int
    last_error: Optional[str]
    next_fire_at: Optional[datetime] = None
    created_at: datetime
    created_by: Optional[str]

    @classmethod
    def from_row(cls, row) -> WindowOut:
        raw_snapshot = row.active_snapshot
        snap = deserialize_snapshot(raw_snapshot)
        return cls(
            id=row.id,
            name=row.name,
            recurrence=row.recurrence,
            weekday=row.weekday,
            start_time=row.start_time,
            end_time=row.end_time,
            start_at=row.start_at,
            end_at=row.end_at,
            enabled=row.enabled,
            status=row.status,
            last_start_date=str(row.last_start_date) if row.last_start_date else None,
            active_snapshot=[SnapshotInstance(**i) for i in snap],
            snapshot_count=len(snap),
            consecutive_failures=row.consecutive_failures or 0,
            last_error=row.last_error,
            created_at=row.created_at,
            created_by=row.created_by,
        )


class UpdateWindowRequest(BaseModel):
    """Payload for PATCH /api/v1/windows/{id}."""

    model_config = ConfigDict(protected_namespaces=())

    enabled: bool


class WindowListResponse(BaseModel):
    windows: List[WindowOut]


class CancelResponse(BaseModel):
    success: bool = True
    message: str = "cancelled"
