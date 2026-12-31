"""User-scoped in-app notification endpoints (Phase 4.3.2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.identity import User
from app.schemas.notifications import (
    NotificationBulkActionResponse,
    NotificationListResponse,
    NotificationMarkAllReadRequest,
    NotificationResponse,
    NotificationSeverity,
    NotificationType,
)
from app.services.notification_service import (
    delete_notification,
    list_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get(
    "",
    response_model=NotificationListResponse,
    summary="List caller's notifications across authorized active organizations",
)
def get_notifications(
    organization_id: str | None = Query(default=None, max_length=36),
    facility_id: str | None = Query(default=None, max_length=36),
    is_read: bool | None = Query(default=None),
    severity: NotificationSeverity | None = Query(default=None),
    notification_type: NotificationType | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationListResponse:
    """Return paginated notifications strictly owned by the authenticated user."""
    items, unread_count, meta = list_notifications(
        db,
        current_user.id,
        organization_id=organization_id,
        facility_id=facility_id,
        is_read=is_read,
        severity=severity,
        notification_type=notification_type,
        page=page,
        page_size=page_size,
    )
    return NotificationListResponse(items=items, unread_count=unread_count, meta=meta)


@router.post(
    "/read-all",
    response_model=NotificationBulkActionResponse,
    summary="Mark all eligible unread notifications as read",
)
def post_mark_all_notifications_read(
    payload: NotificationMarkAllReadRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationBulkActionResponse:
    """Mark unread notifications owned by the caller as read (optionally filtered by organization)."""
    org_id = payload.organization_id if payload is not None else None
    updated_count = mark_all_notifications_read(
        db,
        current_user.id,
        organization_id=org_id,
    )
    return NotificationBulkActionResponse(updated_count=updated_count)


@router.post(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    summary="Mark a single notification as read",
)
def post_mark_notification_read(
    notification_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationResponse:
    """Mark a caller-owned notification as read (idempotent)."""
    return mark_notification_read(db, current_user.id, notification_id)


@router.delete(
    "/{notification_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a notification inbox item",
)
def remove_notification(
    notification_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a caller-owned notification from their inbox."""
    delete_notification(db, current_user.id, notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
