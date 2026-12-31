"""Pydantic schemas for user-scoped in-app notifications (Phase 4.3.2)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import PaginationMeta

NotificationSeverity = Literal["info", "warning", "critical"]
NotificationType = Literal[
    "anomaly_alert",
    "demand_limit_warning",
    "grid_disruption",
    "deadline_risk",
    "dataset_ready",
    "report_ready",
    "system",
]


class NotificationResponse(BaseModel):
    """In-app notification record matching the existing notifications table."""

    id: str
    organization_id: str
    facility_id: str | None = None
    recipient_user_id: str
    notification_type: NotificationType
    severity: NotificationSeverity
    title: str
    message: str
    related_entity_type: str | None = None
    related_entity_id: str | None = None
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class NotificationListResponse(BaseModel):
    """Paginated notification inbox response with scoped unread count."""

    items: list[NotificationResponse]
    unread_count: int = Field(ge=0)
    meta: PaginationMeta


class NotificationMarkAllReadRequest(BaseModel):
    """Optional scope filter when marking caller's unread notifications as read."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str | None = Field(default=None, max_length=36)

    @field_validator("organization_id")
    @classmethod
    def _clean_org_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class NotificationBulkActionResponse(BaseModel):
    """Summary count for bulk notification updates."""

    updated_count: int = Field(ge=0)
