"""Authentication, membership provisioning, and audit logging services.

Reuses Phase 4.1 security helpers and Phase 4.2 ORM models without duplicating
tables or creating a separate token/session store.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import PowerWiseAPIError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.identity import (
    Organization,
    OrganizationMembership,
    Permission,
    Role,
    RolePermission,
    User,
    UserPreference,
)
from app.models.reporting import AuditLog
from app.schemas.auth import MembershipSummary, RegisterRequest, UserPublicResponse

OPERATIONS_MANAGER_ROLE_CODE = "operations_manager"

# Explicit least-privilege organization-scoped permissions for Operations Manager.
# No system/platform-admin permissions are included, and audit logs remain read-only.
OPERATIONS_MANAGER_PERMISSION_CATALOG: tuple[tuple[str, str, str], ...] = (
    ("organization:read", "identity", "View organization details."),
    ("organization:manage", "identity", "Update organization details."),
    ("facilities:read", "identity", "View facility records."),
    ("facilities:manage", "identity", "Create and update facilities."),
    ("memberships:read", "identity", "View organization memberships."),
    ("memberships:manage", "identity", "Invite and manage organization-scoped memberships."),
    ("datasets:read", "energy", "View datasets and upload history."),
    ("datasets:manage", "energy", "Upload, review, and archive datasets."),
    ("energy:read", "energy", "View energy records, equipment, shifts, tariffs, and limits."),
    ("energy:manage", "energy", "Manage energy sources, equipment, shifts, tariffs, and limits."),
    ("disruptions:read", "disruption", "View grid disruptions, investigations, and backup logs."),
    ("disruptions:manage", "disruption", "Create and update disruptions, investigations, and backup logs."),
    ("production:read", "production", "View production orders, maintenance, downtime, and queue items."),
    ("production:manage", "production", "Create and update production orders, maintenance, downtime, and queue."),
    ("analytics:read", "analytics", "View energy analytics snapshots, forecasts, and anomalies."),
    ("analytics:manage", "analytics", "Persist analytics, forecast, and anomaly run outputs and reviews."),
    ("scheduling:read", "scheduling", "View schedule runs, alternatives, slots, and impact estimates."),
    ("scheduling:manage", "scheduling", "Persist and approve production schedule runs."),
    ("reports:read", "reporting", "View generated reports."),
    ("reports:manage", "reporting", "Create and archive reports."),
    ("settings:read", "reporting", "View facility operational settings."),
    ("settings:manage", "reporting", "Update facility operational settings."),
    ("audit:read", "reporting", "View organization audit logs (append-only)."),
)

# Lazily generated bcrypt hash used to keep missing-user login checks close in runtime cost.
_dummy_password_hash: str | None = None


def _get_dummy_password_hash() -> str:
    global _dummy_password_hash
    if _dummy_password_hash is None:
        _dummy_password_hash = hash_password(uuid.uuid4().hex)
    return _dummy_password_hash


def normalize_email(email: str) -> str:
    """Normalize email addresses consistently for lookup and uniqueness checks."""
    return email.strip().lower()


def _slugify_org_name(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if not base:
        base = "organization"
    return f"{base[:96]}-{uuid.uuid4().hex[:8]}"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def record_audit_event(
    db: Session,
    *,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    actor_user_id: str | None = None,
    organization_id: str | None = None,
    facility_id: str | None = None,
    summary: str | None = None,
    changes_json: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuditLog:
    """Stage an append-only AuditLog entry on the active database session."""
    entry = AuditLog(
        organization_id=organization_id,
        facility_id=facility_id,
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        summary=summary,
        changes_json=changes_json,
        ip_address=(ip_address or None),
        user_agent=(user_agent[:255] if user_agent else None),
    )
    db.add(entry)
    return entry


def serialize_user(user: User) -> UserPublicResponse:
    """Convert an ORM User into a safe response model without password_hash."""
    return UserPublicResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        job_title=user.job_title,
        is_active=user.is_active,
        is_verified=user.is_verified,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


def get_role_permissions(db: Session, role_id: str) -> list[str]:
    """Load sorted permission codes granted to a role."""
    stmt = (
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role_id)
    )
    codes = db.scalars(stmt).all()
    return sorted(set(codes))


def get_user_active_memberships(db: Session, user_id: str) -> list[MembershipSummary]:
    """Return active memberships belonging to active, non-archived organizations."""
    stmt = (
        select(OrganizationMembership, Organization, Role)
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
    rows = db.execute(stmt).all()
    summaries: list[MembershipSummary] = []
    for membership, organization, role in rows:
        permissions = get_role_permissions(db, role.id)
        summaries.append(
            MembershipSummary(
                membership_id=membership.id,
                organization_id=organization.id,
                organization_name=organization.name,
                organization_slug=organization.slug,
                role_code=role.code,
                role_name=role.name,
                permissions=permissions,
                default_facility_id=membership.default_facility_id,
                status=membership.status,
                is_default=membership.is_default,
            )
        )
    return summaries


def ensure_operations_manager_role_and_permissions(db: Session) -> Role:
    """Idempotently initialize the organization-scoped Operations Manager role and permissions.

    Refuses to reuse a role whose scope is not 'organization' to prevent accidental
    elevation to a system-level role. Safe to call repeatedly.
    """
    role = db.scalar(select(Role).where(Role.code == OPERATIONS_MANAGER_ROLE_CODE))
    if role is not None:
        if role.scope != "organization":
            raise PowerWiseAPIError(
                status_code=500,
                code="RBAC_CONFIGURATION_ERROR",
                message="The operations_manager role is misconfigured and cannot be assigned.",
            )
    else:
        role = Role(
            code=OPERATIONS_MANAGER_ROLE_CODE,
            name="Operations Manager",
            description="Standard manufacturing operations management role for an organization.",
            scope="organization",
            is_system=True,
        )
        db.add(role)
        db.flush()

    existing_permissions = {
        p.code: p
        for p in db.scalars(
            select(Permission).where(
                Permission.code.in_([entry[0] for entry in OPERATIONS_MANAGER_PERMISSION_CATALOG])
            )
        ).all()
    }
    existing_role_perm_ids = set(
        db.scalars(
            select(RolePermission.permission_id).where(RolePermission.role_id == role.id)
        ).all()
    )

    for code, domain, description in OPERATIONS_MANAGER_PERMISSION_CATALOG:
        perm = existing_permissions.get(code)
        if perm is None:
            perm = Permission(code=code, domain=domain, description=description)
            db.add(perm)
            db.flush()
            existing_permissions[code] = perm
        if perm.id not in existing_role_perm_ids:
            db.add(RolePermission(role_id=role.id, permission_id=perm.id))
            existing_role_perm_ids.add(perm.id)

    db.flush()
    return role


def issue_token_for_user(user: User) -> tuple[str, int]:
    """Create a signed stateless JWT access token and return (token, expires_in_seconds)."""
    settings = get_settings()
    token = create_access_token(user.id)
    return token, settings.jwt_expire_minutes * 60


def register_user(
    db: Session,
    payload: RegisterRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[User, str, int, list[MembershipSummary]]:
    """Register a new user account without allowing client-supplied roles or existing org joins."""
    email = normalize_email(str(payload.email))
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="EMAIL_ALREADY_EXISTS",
            message="An account with this email address already exists.",
        )

    password_hash = hash_password(payload.password)
    user = User(
        email=email,
        full_name=payload.full_name,
        job_title=payload.job_title,
        password_hash=password_hash,
        is_active=True,
        is_verified=False,
    )
    db.add(user)
    try:
        db.flush()

        preference = UserPreference(user_id=user.id)
        db.add(preference)

        bootstrapped_org: Organization | None = None
        if payload.organization_name:
            role = ensure_operations_manager_role_and_permissions(db)
            bootstrapped_org = Organization(
                name=payload.organization_name,
                slug=_slugify_org_name(payload.organization_name),
                is_active=True,
            )
            db.add(bootstrapped_org)
            db.flush()

            membership = OrganizationMembership(
                organization_id=bootstrapped_org.id,
                user_id=user.id,
                role_id=role.id,
                status="active",
                is_default=True,
                joined_at=_utc_now(),
            )
            db.add(membership)
            preference.default_organization_id = bootstrapped_org.id

        record_audit_event(
            db,
            action="auth.register",
            entity_type="user",
            entity_id=user.id,
            actor_user_id=user.id,
            organization_id=bootstrapped_org.id if bootstrapped_org else None,
            summary="User registered account.",
            changes_json={
                "bootstrapped_organization": bool(bootstrapped_org),
                "assigned_role": OPERATIONS_MANAGER_ROLE_CODE if bootstrapped_org else None,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if db.scalar(select(User).where(User.email == email)) is not None:
            raise PowerWiseAPIError(
                status_code=409,
                code="EMAIL_ALREADY_EXISTS",
                message="An account with this email address already exists.",
            ) from exc
        raise PowerWiseAPIError(
            status_code=409,
            code="REGISTRATION_CONFLICT",
            message="Registration could not be completed due to a concurrent update. Please retry.",
        ) from exc

    token, expires_in = issue_token_for_user(user)
    memberships = get_user_active_memberships(db, user.id)
    return user, token, expires_in, memberships


def _safe_commit_audit(db: Session) -> None:
    try:
        db.commit()
    except Exception:
        db.rollback()


def authenticate_user(
    db: Session,
    *,
    email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[User, str, int, list[MembershipSummary]]:
    """Verify credentials safely, reject inactive accounts, and issue a bearer token."""
    normalized = normalize_email(email)
    user = db.scalar(select(User).where(User.email == normalized))

    if user is None or not user.password_hash:
        # Run a bcrypt verification against a dummy hash to reduce timing enumeration.
        verify_password(password, _get_dummy_password_hash())
        record_audit_event(
            db,
            action="auth.login_failed",
            entity_type="user",
            summary="Login attempt failed due to invalid credentials.",
            ip_address=ip_address,
            user_agent=user_agent,
        )
        _safe_commit_audit(db)
        raise PowerWiseAPIError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    if not verify_password(password, user.password_hash):
        record_audit_event(
            db,
            action="auth.login_failed",
            entity_type="user",
            entity_id=user.id,
            actor_user_id=user.id,
            summary="Login attempt failed due to invalid password.",
            ip_address=ip_address,
            user_agent=user_agent,
        )
        _safe_commit_audit(db)
        raise PowerWiseAPIError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    if not user.is_active:
        record_audit_event(
            db,
            action="auth.login_blocked_inactive",
            entity_type="user",
            entity_id=user.id,
            actor_user_id=user.id,
            summary="Login blocked for inactive account.",
            ip_address=ip_address,
            user_agent=user_agent,
        )
        _safe_commit_audit(db)
        raise PowerWiseAPIError(
            status_code=403,
            code="ACCOUNT_INACTIVE",
            message="This account is inactive and cannot sign in.",
        )

    user.last_login_at = _utc_now()
    memberships = get_user_active_memberships(db, user.id)
    default_org_id = next(
        (m.organization_id for m in memberships if m.is_default),
        memberships[0].organization_id if memberships else None,
    )
    record_audit_event(
        db,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        actor_user_id=user.id,
        organization_id=default_org_id,
        summary="User signed in.",
        ip_address=ip_address,
        user_agent=user_agent,
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    token, expires_in = issue_token_for_user(user)
    return user, token, expires_in, memberships
