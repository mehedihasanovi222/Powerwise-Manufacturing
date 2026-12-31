"""Organization, membership, and facility management services (Phase 4.3.2).

Reuses Phase 4.2 ORM models, Phase 4.3.1 tenant-isolation helpers, and append-only
audit logging. Historical industrial entities are soft-archived, never hard-deleted.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.base import utc_now
from app.models.identity import (
    Facility,
    MEMBERSHIP_STATUSES,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.schemas.common import PaginationMeta
from app.schemas.organization import (
    FacilityCreateRequest,
    FacilityResponse,
    FacilityUpdateRequest,
    OrganizationMembershipResponse,
    OrganizationResponse,
    OrganizationUpdateRequest,
)
from app.services.auth_service import record_audit_event, serialize_user


def build_pagination_meta(page: int, page_size: int, total: int) -> PaginationMeta:
    """Compute standardized pagination metadata for list endpoints."""
    total_pages = (total + page_size - 1) // page_size if total > 0 else 0
    return PaginationMeta(page=page, page_size=page_size, total=total, total_pages=total_pages)


def serialize_organization(org: Organization) -> OrganizationResponse:
    """Convert an Organization ORM object into a response schema."""
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        industry_sector=org.industry_sector,
        country_code=org.country_code,
        default_currency=org.default_currency,
        default_timezone=org.default_timezone,
        is_active=org.is_active,
        archived_at=org.archived_at,
        created_at=org.created_at,
        updated_at=org.updated_at,
    )


def serialize_facility(facility: Facility) -> FacilityResponse:
    """Convert a Facility ORM object into a response schema."""
    return FacilityResponse(
        id=facility.id,
        organization_id=facility.organization_id,
        name=facility.name,
        code=facility.code,
        city=facility.city,
        region=facility.region,
        country_code=facility.country_code,
        timezone=facility.timezone,
        grid_region_name=facility.grid_region_name,
        is_active=facility.is_active,
        archived_at=facility.archived_at,
        created_at=facility.created_at,
        updated_at=facility.updated_at,
    )


def list_user_organizations(db: Session, user_id: str) -> list[OrganizationResponse]:
    """Return active, non-archived organizations where the user holds an active org-scoped role."""
    stmt = (
        select(Organization)
        .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
        .join(Role, Role.id == OrganizationMembership.role_id)
        .where(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == "active",
            Organization.is_active.is_(True),
            Organization.archived_at.is_(None),
            Role.scope == "organization",
        )
        .order_by(Organization.name.asc(), Organization.id.asc())
    )
    organizations = db.scalars(stmt).all()
    return [serialize_organization(org) for org in organizations]


def update_organization(
    db: Session,
    ctx: OrganizationContext,
    payload: OrganizationUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> OrganizationResponse:
    """Update permitted profile fields on the caller's authorized organization."""
    org = ctx.organization
    changed_fields: list[str] = []
    for field_name in sorted(payload.model_fields_set):
        new_value = getattr(payload, field_name)
        if getattr(org, field_name) != new_value:
            setattr(org, field_name, new_value)
            changed_fields.append(field_name)

    if not changed_fields:
        return serialize_organization(org)

    org.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="organization.updated",
            entity_type="organization",
            entity_id=org.id,
            actor_user_id=ctx.user.id,
            organization_id=org.id,
            summary="Organization profile updated.",
            changes_json={"updated_fields": changed_fields},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_organization(org)


def archive_organization(
    db: Session,
    ctx: OrganizationContext,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> OrganizationResponse:
    """Soft-archive an organization without deleting historical industrial records."""
    org = ctx.organization
    if org.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="ORGANIZATION_ALREADY_ARCHIVED",
            message="This organization is already archived.",
        )
    now = utc_now()
    org.is_active = False
    org.archived_at = now
    org.updated_at = now
    try:
        record_audit_event(
            db,
            action="organization.archived",
            entity_type="organization",
            entity_id=org.id,
            actor_user_id=ctx.user.id,
            organization_id=org.id,
            summary="Organization soft-archived; historical records preserved.",
            changes_json={"archived_at": now.isoformat()},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_organization(org)


def list_organization_memberships(
    db: Session,
    organization_id: str,
    *,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[OrganizationMembershipResponse], PaginationMeta]:
    """List memberships scoped strictly to organization_id with safe user serialization."""
    if status_filter is not None and status_filter not in MEMBERSHIP_STATUSES:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_MEMBERSHIP_STATUS",
            message=f"Invalid membership status filter. Allowed: {', '.join(MEMBERSHIP_STATUSES)}.",
        )

    conditions = [OrganizationMembership.organization_id == organization_id]
    if status_filter is not None:
        conditions.append(OrganizationMembership.status == status_filter)

    total = int(
        db.scalar(select(func.count(OrganizationMembership.id)).where(*conditions)) or 0
    )
    offset = (page - 1) * page_size
    stmt = (
        select(OrganizationMembership, User, Role)
        .join(User, User.id == OrganizationMembership.user_id)
        .join(Role, Role.id == OrganizationMembership.role_id)
        .where(*conditions)
        .order_by(OrganizationMembership.created_at.asc(), OrganizationMembership.id.asc())
        .offset(offset)
        .limit(page_size)
    )
    rows = db.execute(stmt).all()
    items = [
        OrganizationMembershipResponse(
            membership_id=membership.id,
            organization_id=membership.organization_id,
            user=serialize_user(user),
            role_code=role.code,
            role_name=role.name,
            role_scope=role.scope,
            default_facility_id=membership.default_facility_id,
            status=membership.status,
            is_default=membership.is_default,
            joined_at=membership.joined_at,
            created_at=membership.created_at,
        )
        for membership, user, role in rows
    ]
    return items, build_pagination_meta(page, page_size, total)


def create_facility(
    db: Session,
    ctx: OrganizationContext,
    payload: FacilityCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> FacilityResponse:
    """Create a facility inside the authorized organization."""
    org_id = ctx.organization.id
    existing = db.scalar(
        select(Facility).where(
            Facility.organization_id == org_id,
            Facility.code == payload.code,
        )
    )
    if existing is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="FACILITY_CODE_EXISTS",
            message="A facility with this code already exists in this organization.",
        )

    facility = Facility(
        organization_id=org_id,
        name=payload.name,
        code=payload.code,
        city=payload.city,
        region=payload.region,
        country_code=payload.country_code,
        timezone=payload.timezone,
        grid_region_name=payload.grid_region_name,
        is_active=payload.is_active,
    )
    db.add(facility)
    try:
        db.flush()
        record_audit_event(
            db,
            action="facility.created",
            entity_type="facility",
            entity_id=facility.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Facility created.",
            changes_json={"code": facility.code},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        conflict = db.scalar(
            select(Facility).where(
                Facility.organization_id == org_id,
                Facility.code == payload.code,
            )
        )
        if conflict is not None:
            raise PowerWiseAPIError(
                status_code=409,
                code="FACILITY_CODE_EXISTS",
                message="A facility with this code already exists in this organization.",
            ) from exc
        raise PowerWiseAPIError(
            status_code=409,
            code="FACILITY_CONFLICT",
            message="Facility could not be created due to a concurrent update. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise
    return serialize_facility(facility)


def list_facilities(
    db: Session,
    organization_id: str,
    *,
    include_archived: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[FacilityResponse], PaginationMeta]:
    """List facilities belonging strictly to organization_id."""
    conditions = [Facility.organization_id == organization_id]
    if not include_archived:
        conditions.append(Facility.archived_at.is_(None))

    total = int(db.scalar(select(func.count(Facility.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    stmt = (
        select(Facility)
        .where(*conditions)
        .order_by(Facility.name.asc(), Facility.id.asc())
        .offset(offset)
        .limit(page_size)
    )
    facilities = db.scalars(stmt).all()
    items = [serialize_facility(f) for f in facilities]
    return items, build_pagination_meta(page, page_size, total)


def get_facility(
    db: Session,
    organization_id: str,
    facility_id: str,
    *,
    include_archived: bool = False,
) -> FacilityResponse:
    """Retrieve a single facility strictly scoped to organization_id."""
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        organization_id,
        resource_name="Facility",
        allow_archived=include_archived,
    )
    return serialize_facility(facility)


def update_facility(
    db: Session,
    ctx: OrganizationContext,
    facility_id: str,
    payload: FacilityUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> FacilityResponse:
    """Update permitted fields on a non-archived facility within the caller's organization."""
    org_id = ctx.organization.id
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        org_id,
        resource_name="Facility",
        allow_archived=False,
    )

    if "code" in payload.model_fields_set and payload.code != facility.code:
        duplicate = db.scalar(
            select(Facility).where(
                Facility.organization_id == org_id,
                Facility.code == payload.code,
                Facility.id != facility.id,
            )
        )
        if duplicate is not None:
            raise PowerWiseAPIError(
                status_code=409,
                code="FACILITY_CODE_EXISTS",
                message="A facility with this code already exists in this organization.",
            )

    changed_fields: list[str] = []
    for field_name in sorted(payload.model_fields_set):
        new_value = getattr(payload, field_name)
        if getattr(facility, field_name) != new_value:
            setattr(facility, field_name, new_value)
            changed_fields.append(field_name)

    if not changed_fields:
        return serialize_facility(facility)

    facility.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="facility.updated",
            entity_type="facility",
            entity_id=facility.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Facility details updated.",
            changes_json={"updated_fields": changed_fields},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if payload.code is not None:
            conflict = db.scalar(
                select(Facility).where(
                    Facility.organization_id == org_id,
                    Facility.code == payload.code,
                    Facility.id != facility.id,
                )
            )
            if conflict is not None:
                raise PowerWiseAPIError(
                    status_code=409,
                    code="FACILITY_CODE_EXISTS",
                    message="A facility with this code already exists in this organization.",
                ) from exc
        raise PowerWiseAPIError(
            status_code=409,
            code="FACILITY_CONFLICT",
            message="Facility update conflicted with another record. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise
    return serialize_facility(facility)


def archive_facility(
    db: Session,
    ctx: OrganizationContext,
    facility_id: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> FacilityResponse:
    """Soft-archive a facility while preserving historical datasets and energy records."""
    org_id = ctx.organization.id
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        org_id,
        resource_name="Facility",
        allow_archived=True,
    )
    if facility.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="FACILITY_ALREADY_ARCHIVED",
            message="This facility is already archived.",
        )

    now = utc_now()
    facility.is_active = False
    facility.archived_at = now
    facility.updated_at = now
    try:
        record_audit_event(
            db,
            action="facility.archived",
            entity_type="facility",
            entity_id=facility.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Facility soft-archived; historical records preserved.",
            changes_json={"code": facility.code, "archived_at": now.isoformat()},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_facility(facility)
