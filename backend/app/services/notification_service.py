"""User-scoped notification inbox services (Phase 4.3.2).

Notifications are strictly scoped to recipient_user_id == current_user.id AND active
memberships in active, non-archived organizations. Does not fabricate notifications.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dependencies import get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.base import utc_now
from app.models.identity import Facility, Organization, OrganizationMembership, Role
from app.models.reporting import Notification
from app.schemas.common import PaginationMeta
from app.schemas.notifications import NotificationResponse
from app.services.organization_service import build_pagination_meta


def _serialize_notification(item: Notification) -> NotificationResponse:
    return NotificationResponse(
        id=item.id,
        organization_id=item.organization_id,
        facility_id=item.facility_id,
        recipient_user_id=item.recipient_user_id,
        notification_type=item.notification_type,
        severity=item.severity,
        title=item.title,
        message=item.message,
        related_entity_type=item.related_entity_type,
        related_entity_id=item.related_entity_id,
        is_read=item.is_read,
        read_at=item.read_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _get_user_active_org_ids(db: Session, user_id: str) -> list[str]:
    stmt = (
        select(OrganizationMembership.organization_id)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .join(Role, Role.id == OrganizationMembership.role_id)
        .where(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == "active",
            Organization.is_active.is_(True),
            Organization.archived_at.is_(None),
            Role.scope == "organization",
        )
    )
    return sorted(set(db.scalars(stmt).all()))


def _resolve_scoped_org_ids(
    db: Session,
    user_id: str,
    requested_org_id: str | None,
) -> list[str]:
    active_org_ids = _get_user_active_org_ids(db, user_id)
    if requested_org_id is not None:
        if requested_org_id not in active_org_ids:
            raise PowerWiseAPIError(
                status_code=403,
                code="ORGANIZATION_ACCESS_DENIED",
                message="You do not have active access to this organization.",
            )
        return [requested_org_id]
    return active_org_ids


def list_notifications(
    db: Session,
    user_id: str,
    *,
    organization_id: str | None = None,
    facility_id: str | None = None,
    is_read: bool | None = None,
    severity: str | None = None,
    notification_type: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[NotificationResponse], int, PaginationMeta]:
    """List caller's own notifications across authorized active organizations."""
    scoped_org_ids = _resolve_scoped_org_ids(db, user_id, organization_id)
    if not scoped_org_ids:
        return [], 0, build_pagination_meta(page, page_size, 0)

    if facility_id is not None:
        if organization_id is not None:
            get_org_scoped_resource(
                db,
                Facility,
                facility_id,
                organization_id,
                resource_name="Facility",
                allow_archived=True,
            )
        else:
            facility = db.scalar(
                select(Facility).where(
                    Facility.id == facility_id,
                    Facility.organization_id.in_(scoped_org_ids),
                )
            )
            if facility is None:
                raise PowerWiseAPIError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Facility was not found in your authorized organizations.",
                )

    base_conditions = [
        Notification.recipient_user_id == user_id,
        Notification.organization_id.in_(scoped_org_ids),
    ]
    if facility_id is not None:
        base_conditions.append(Notification.facility_id == facility_id)

    unread_count = int(
        db.scalar(
            select(func.count(Notification.id)).where(
                *base_conditions,
                Notification.is_read.is_(False),
            )
        )
        or 0
    )

    conditions = list(base_conditions)
    if is_read is not None:
        conditions.append(Notification.is_read.is_(is_read))
    if severity is not None:
        conditions.append(Notification.severity == severity)
    if notification_type is not None:
        conditions.append(Notification.notification_type == notification_type)

    total = int(db.scalar(select(func.count(Notification.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    stmt = (
        select(Notification)
        .where(*conditions)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = db.scalars(stmt).all()
    items = [_serialize_notification(row) for row in rows]
    return items, unread_count, build_pagination_meta(page, page_size, total)


def _get_owned_notification(db: Session, user_id: str, notification_id: str) -> Notification:
    active_org_ids = _get_user_active_org_ids(db, user_id)
    if not active_org_ids:
        raise PowerWiseAPIError(
            status_code=404,
            code="NOTIFICATION_NOT_FOUND",
            message="Notification was not found.",
        )
    notification = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.recipient_user_id == user_id,
            Notification.organization_id.in_(active_org_ids),
        )
    )
    if notification is None:
        raise PowerWiseAPIError(
            status_code=404,
            code="NOTIFICATION_NOT_FOUND",
            message="Notification was not found.",
        )
    return notification


def mark_notification_read(
    db: Session,
    user_id: str,
    notification_id: str,
) -> NotificationResponse:
    """Mark a single notification owned by the caller as read (idempotent)."""
    notification = _get_owned_notification(db, user_id, notification_id)
    if not notification.is_read:
        now = utc_now()
        notification.is_read = True
        notification.read_at = now
        notification.updated_at = now
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
    return _serialize_notification(notification)


def mark_all_notifications_read(
    db: Session,
    user_id: str,
    *,
    organization_id: str | None = None,
) -> int:
    """Mark all eligible unread notifications owned by the caller as read."""
    scoped_org_ids = _resolve_scoped_org_ids(db, user_id, organization_id)
    if not scoped_org_ids:
        return 0

    unread_items = db.scalars(
        select(Notification).where(
            Notification.recipient_user_id == user_id,
            Notification.organization_id.in_(scoped_org_ids),
            Notification.is_read.is_(False),
        )
    ).all()
    if not unread_items:
        return 0

    now = utc_now()
    for item in unread_items:
        item.is_read = True
        item.read_at = now
        item.updated_at = now

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return len(unread_items)


def delete_notification(
    db: Session,
    user_id: str,
    notification_id: str,
) -> None:
    """Delete a caller-owned notification inbox item.

    The notifications table has no archived_at column and holds user-inbox state
    rather than historical energy/production records.
    """
    notification = _get_owned_notification(db, user_id, notification_id)
    try:
        db.delete(notification)
        db.commit()
    except Exception:
        db.rollback()
        raise
