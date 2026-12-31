"""Read-only, organization-scoped AuditLog query and redaction services (Phase 4.3.7).

Enforces strict tenant isolation, never exposes secrets or credential fields,
never mutates AuditLog rows, and never emits recursive audit events on reads.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dependencies import get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.identity import Facility
from app.models.reporting import AuditLog
from app.schemas.common import PaginationMeta
from app.schemas.reporting import AuditLogResponse
from app.services.organization_service import build_pagination_meta

REDACTED_VALUE = "[REDACTED]"

# Substring fragments checked against normalized lowercase JSON keys.
_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "password",
    "passwd",
    "passphrase",
    "pwd",
    "secret",
    "token",
    "jwt",
    "api_key",
    "apikey",
    "access_key",
    "authorization",
    "auth_header",
    "bearer",
    "cookie",
    "session_id",
    "sessionid",
    "credential",
    "private_key",
    "privatekey",
    "client_secret",
    "signature",
    "hash",
)

# Defensive regex redaction for accidental token/credential patterns inside free text.
_BEARER_PATTERN = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9\-._~+/]+=*")
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b")
_SECRET_ASSIGN_PATTERN = re.compile(
    r"(?i)\b(password|passphrase|secret|api_?key|access_?key|access_?token|refresh_?token|jwt|session_?id|private_?key)\s*[:=]\s*[^\s,;\"']+"
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_date_range(
    start_at: datetime | None,
    end_at: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    norm_start = _ensure_utc(start_at) if start_at is not None else None
    norm_end = _ensure_utc(end_at) if end_at is not None else None
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message="end_at must be greater than or equal to start_at.",
        )
    return norm_start, norm_end


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower().replace("-", "_")
    # Conservatively redact any key matching sensitive fragments across case/separator variants.
    return any(marker in normalized for marker in _SENSITIVE_KEY_MARKERS)


def sanitize_text(value: str | None) -> str | None:
    """Mask accidental credentials or bearer/Basic/JWT strings inside audit summary text."""
    if value is None:
        return None
    cleaned = _BEARER_PATTERN.sub(lambda m: f"{m.group(1)} [REDACTED]", value)
    cleaned = _JWT_PATTERN.sub(REDACTED_VALUE, cleaned)
    cleaned = _SECRET_ASSIGN_PATTERN.sub(lambda m: f"{m.group(1)}={REDACTED_VALUE}", cleaned)
    return cleaned


def redact_sensitive_data(value: Any, *, _depth: int = 0) -> Any:
    """Recursively redact sensitive keys and token patterns from JSON audit payloads."""
    if _depth > 12:
        return REDACTED_VALUE
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for raw_key, item in value.items():
            key_str = str(raw_key)
            if _is_sensitive_key(key_str):
                result[key_str] = REDACTED_VALUE
            else:
                result[key_str] = redact_sensitive_data(item, _depth=_depth + 1)
        return result
    if isinstance(value, list):
        return [redact_sensitive_data(item, _depth=_depth + 1) for item in value]
    if isinstance(value, tuple):
        return [redact_sensitive_data(item, _depth=_depth + 1) for item in value]
    if isinstance(value, str):
        return sanitize_text(value)
    return value


def serialize_audit_log(entry: AuditLog) -> AuditLogResponse:
    """Serialize an organization-scoped AuditLog entry with sensitive fields redacted."""
    redacted_changes = (
        redact_sensitive_data(entry.changes_json)
        if isinstance(entry.changes_json, dict)
        else None
    )
    return AuditLogResponse(
        id=entry.id,
        organization_id=entry.organization_id or "",
        facility_id=entry.facility_id,
        actor_user_id=entry.actor_user_id,
        action=entry.action,
        entity_type=entry.entity_type,
        entity_id=entry.entity_id,
        summary=sanitize_text(entry.summary),
        changes_json=redacted_changes,
        ip_address=entry.ip_address,
        user_agent=entry.user_agent,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )


def list_audit_logs(
    db: Session,
    organization_id: str,
    *,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    actor_user_id: str | None = None,
    facility_id: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[AuditLogResponse], PaginationMeta]:
    """List paginated AuditLog rows strictly belonging to organization_id.

    System-level entries (organization_id IS NULL) and other tenants' rows are never exposed.
    Does not emit recursive audit events.
    """
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(
            db,
            Facility,
            facility_id,
            organization_id,
            resource_name="Facility",
            allow_archived=True,
        )

    conditions: list[Any] = [AuditLog.organization_id == organization_id]
    if action is not None:
        cleaned_action = action.strip()
        if cleaned_action:
            conditions.append(AuditLog.action == cleaned_action)
    if entity_type is not None:
        cleaned_type = entity_type.strip()
        if cleaned_type:
            conditions.append(AuditLog.entity_type == cleaned_type)
    if entity_id is not None:
        cleaned_entity_id = entity_id.strip()
        if cleaned_entity_id:
            conditions.append(AuditLog.entity_id == cleaned_entity_id)
    if actor_user_id is not None:
        cleaned_actor = actor_user_id.strip()
        if cleaned_actor:
            conditions.append(AuditLog.actor_user_id == cleaned_actor)
    if facility_id is not None:
        conditions.append(AuditLog.facility_id == facility_id)
    if norm_start is not None:
        conditions.append(AuditLog.created_at >= norm_start)
    if norm_end is not None:
        conditions.append(AuditLog.created_at <= norm_end)

    total = int(db.scalar(select(func.count(AuditLog.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_audit_log(row) for row in rows], build_pagination_meta(page, page_size, total)


def get_audit_log(
    db: Session,
    organization_id: str,
    audit_log_id: str,
) -> AuditLogResponse:
    """Retrieve a single organization-scoped AuditLog entry with redaction.

    Raises 404 for missing, system-level (NULL organization_id), or cross-tenant rows.
    Does not emit recursive audit events.
    """
    entry = db.scalar(
        select(AuditLog).where(
            AuditLog.id == audit_log_id,
            AuditLog.organization_id == organization_id,
        )
    )
    if entry is None:
        raise PowerWiseAPIError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Audit log entry was not found in this organization.",
        )
    return serialize_audit_log(entry)
