"""Read-only, organization-scoped Audit Log APIs (Phase 4.3.7).

Audit logs are strictly append-only and immutable through HTTP APIs.
Reads never emit recursive audit events and never expose credentials or secrets.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.reporting import AuditLogListResponse, AuditLogResponse
from app.services.audit_log_service import get_audit_log, list_audit_logs

router = APIRouter(
    prefix="/organizations/{organization_id}/audit-logs",
    tags=["Audit Logs"],
)


@router.get(
    "",
    response_model=AuditLogListResponse,
    summary="List organization audit logs (read-only, redacted)",
)
def get_audit_logs(
    action: str | None = Query(default=None, max_length=100),
    entity_type: str | None = Query(default=None, max_length=64),
    entity_id: str | None = Query(default=None, max_length=36),
    actor_user_id: str | None = Query(default=None, max_length=36),
    facility_id: str | None = Query(default=None, max_length=36),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("audit:read")),
    db: Session = Depends(get_db),
) -> AuditLogListResponse:
    items, meta = list_audit_logs(
        db,
        ctx.organization.id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_user_id=actor_user_id,
        facility_id=facility_id,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return AuditLogListResponse(items=items, meta=meta)


@router.get(
    "/{audit_log_id}",
    response_model=AuditLogResponse,
    summary="Get organization audit log entry detail (read-only, redacted)",
)
def get_audit_log_detail(
    audit_log_id: str,
    ctx: OrganizationContext = Depends(require_permissions("audit:read")),
    db: Session = Depends(get_db),
) -> AuditLogResponse:
    return get_audit_log(db, ctx.organization.id, audit_log_id)
