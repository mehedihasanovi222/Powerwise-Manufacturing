"""Reusable FastAPI authentication, RBAC, and tenant-isolation dependencies.

Centralizes access checks so future Phase 4.3.2+ routers never duplicate token parsing,
membership checks, role/permission guards, or cross-tenant FK validation.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar
import uuid

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import PowerWiseAPIError
from app.core.security import bearer_scheme, decode_access_token
from app.models.analytics import ForecastRun
from app.models.disruption import GridDisruptionEvent
from app.models.energy import (
    Dataset,
    ElectricityTariff,
    EnergySource,
    Equipment,
    ProductionShift,
)
from app.models.identity import (
    Facility,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.models.production import ProductionOrder
from app.models.scheduling import ScheduleRun
from app.services.auth_service import get_role_permissions

ModelT = TypeVar("ModelT")


@dataclass(frozen=True)
class OrganizationContext:
    """Verified tenant, membership, role, and permission scope for a request."""

    user: User
    organization: Organization
    membership: OrganizationMembership
    role: Role
    permissions: frozenset[str]


def _validate_uuid_or_401(raw_value: Any) -> str:
    text = str(raw_value or "").strip()
    try:
        parsed = uuid.UUID(text)
    except ValueError as exc:
        raise PowerWiseAPIError(
            status_code=401,
            code="INVALID_TOKEN",
            message="The provided authentication token is invalid.",
        ) from exc
    return str(parsed)


def get_optional_token_claims(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, Any] | None:
    """Decode Bearer token claims when supplied; return None if omitted."""
    if credentials is None:
        return None
    if credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise PowerWiseAPIError(
            status_code=401,
            code="INVALID_TOKEN",
            message="Invalid authorization header scheme. Use 'Bearer <token>'.",
        )
    return decode_access_token(credentials.credentials)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate the caller via Bearer JWT and return the active ORM User."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise PowerWiseAPIError(
            status_code=401,
            code="AUTH_REQUIRED",
            message="Authentication is required to access this resource.",
        )

    claims = decode_access_token(credentials.credentials)
    user_id = _validate_uuid_or_401(claims.get("sub"))
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise PowerWiseAPIError(
            status_code=401,
            code="INVALID_TOKEN",
            message="The provided authentication token is invalid.",
        )
    if not user.is_active:
        raise PowerWiseAPIError(
            status_code=403,
            code="ACCOUNT_INACTIVE",
            message="This account is inactive and cannot access this resource.",
        )
    return user


def require_organization_access(
    organization_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrganizationContext:
    """Enforce active organization membership and load authoritative DB role/permissions.

    Returns 403 ORGANIZATION_ACCESS_DENIED for missing, inactive, archived, or non-member
    organizations so callers cannot enumerate tenant IDs across organizations.
    """
    stmt = (
        select(OrganizationMembership, Organization, Role)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .join(Role, Role.id == OrganizationMembership.role_id)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == current_user.id,
            OrganizationMembership.status == "active",
            Organization.is_active.is_(True),
            Organization.archived_at.is_(None),
            Role.scope == "organization",
        )
    )
    row = db.execute(stmt).first()
    if row is None:
        raise PowerWiseAPIError(
            status_code=403,
            code="ORGANIZATION_ACCESS_DENIED",
            message="You do not have active access to this organization.",
        )

    membership, organization, role = row
    permissions = frozenset(get_role_permissions(db, role.id))
    return OrganizationContext(
        user=current_user,
        organization=organization,
        membership=membership,
        role=role,
        permissions=permissions,
    )


def require_roles(*allowed_role_codes: str) -> Callable[..., OrganizationContext]:
    """Dependency factory requiring the caller to hold one of the allowed organization roles."""
    allowed = frozenset(allowed_role_codes)

    def _guard(ctx: OrganizationContext = Depends(require_organization_access)) -> OrganizationContext:
        if ctx.role.code not in allowed:
            raise PowerWiseAPIError(
                status_code=403,
                code="INSUFFICIENT_ROLE",
                message="Your role does not allow performing this action.",
            )
        return ctx

    return _guard


def require_permissions(*required_permissions: str) -> Callable[..., OrganizationContext]:
    """Dependency factory requiring all specified permission codes in the active organization."""
    required = frozenset(required_permissions)

    def _guard(ctx: OrganizationContext = Depends(require_organization_access)) -> OrganizationContext:
        if not required.issubset(ctx.permissions):
            raise PowerWiseAPIError(
                status_code=403,
                code="INSUFFICIENT_PERMISSION",
                message="You do not have the required permissions for this action.",
            )
        return ctx

    return _guard


def get_org_scoped_resource(
    db: Session,
    model: type[ModelT],
    resource_id: str,
    organization_id: str,
    *,
    resource_name: str = "Resource",
    allow_archived: bool = False,
) -> ModelT:
    """Fetch a tenant-owned resource strictly scoped to organization_id.

    Always raises 404 when not found inside the organization so IDs belonging to
    other organizations cannot be discovered by probing.
    """
    conditions = [
        getattr(model, "id") == resource_id,
        getattr(model, "organization_id") == organization_id,
    ]
    if not allow_archived and hasattr(model, "archived_at"):
        conditions.append(getattr(model, "archived_at").is_(None))

    entity = db.scalar(select(model).where(*conditions))
    if entity is None:
        raise PowerWiseAPIError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message=f"{resource_name} was not found in this organization.",
        )
    return entity


def assert_same_organization_refs(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    equipment_id: str | None = None,
    energy_source_id: str | None = None,
    shift_id: str | None = None,
    tariff_id: str | None = None,
    production_order_id: str | None = None,
    disruption_event_id: str | None = None,
    forecast_run_id: str | None = None,
    schedule_run_id: str | None = None,
) -> None:
    """Validate optional cross-table foreign keys belong to organization_id.

    Closes the single-column FK gap documented in Phase 4.2 by rejecting mismatched
    cross-tenant references at the service layer before inserts or updates.
    """
    checks: list[tuple[type[Any], str | None, str]] = [
        (Facility, facility_id, "Facility"),
        (Dataset, dataset_id, "Dataset"),
        (Equipment, equipment_id, "Equipment"),
        (EnergySource, energy_source_id, "Energy source"),
        (ProductionShift, shift_id, "Production shift"),
        (ElectricityTariff, tariff_id, "Electricity tariff"),
        (ProductionOrder, production_order_id, "Production order"),
        (GridDisruptionEvent, disruption_event_id, "Grid disruption event"),
        (ForecastRun, forecast_run_id, "Forecast run"),
        (ScheduleRun, schedule_run_id, "Schedule run"),
    ]
    for model, ref_id, label in checks:
        if ref_id is not None:
            get_org_scoped_resource(
                db,
                model,
                ref_id,
                organization_id,
                resource_name=label,
            )


def assert_role_assignment_allowed(
    db: Session,
    actor_ctx: OrganizationContext,
    *,
    target_organization_id: str,
    target_role_code: str,
) -> Role:
    """Prevent privilege escalation when assigning roles inside an organization."""
    if actor_ctx.organization.id != target_organization_id:
        raise PowerWiseAPIError(
            status_code=403,
            code="ORGANIZATION_ACCESS_DENIED",
            message="You cannot manage memberships for another organization.",
        )
    if "memberships:manage" not in actor_ctx.permissions:
        raise PowerWiseAPIError(
            status_code=403,
            code="INSUFFICIENT_PERMISSION",
            message="You do not have permission to assign organization roles.",
        )
    role = db.scalar(select(Role).where(Role.code == target_role_code))
    if role is None:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_ROLE",
            message="The requested role does not exist.",
        )
    if role.scope != "organization":
        raise PowerWiseAPIError(
            status_code=403,
            code="PRIVILEGE_ESCALATION_DENIED",
            message="System-scoped roles cannot be assigned via organization membership.",
        )
    target_permissions = frozenset(get_role_permissions(db, role.id))
    if not target_permissions.issubset(actor_ctx.permissions):
        raise PowerWiseAPIError(
            status_code=403,
            code="PRIVILEGE_ESCALATION_DENIED",
            message="You cannot assign a role containing permissions you do not hold.",
        )
    return role
