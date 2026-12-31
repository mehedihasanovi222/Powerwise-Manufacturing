"""Organization, membership, facility, and factory settings endpoints (Phase 4.3.2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    OrganizationContext,
    get_current_user,
    require_permissions,
)
from app.models.identity import User
from app.schemas.organization import (
    FacilityCreateRequest,
    FacilityListResponse,
    FacilityResponse,
    FacilityUpdateRequest,
    OrganizationMembershipListResponse,
    OrganizationResponse,
    OrganizationUpdateRequest,
)
from app.schemas.preferences import (
    FactorySettingsResponse,
    FactorySettingsUpdateRequest,
)
from app.services.organization_service import (
    archive_facility,
    archive_organization,
    create_facility,
    get_facility,
    list_facilities,
    list_organization_memberships,
    list_user_organizations,
    serialize_organization,
    update_facility,
    update_organization,
)
from app.services.settings_service import (
    get_factory_settings,
    update_factory_settings,
)

router = APIRouter(prefix="/organizations", tags=["Organizations & Facilities"])


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.get(
    "",
    response_model=list[OrganizationResponse],
    summary="List active organizations for the authenticated user",
)
def get_my_organizations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[OrganizationResponse]:
    """Return active, non-archived organizations where the caller has an active org role."""
    return list_user_organizations(db, current_user.id)


@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Get organization details",
)
def get_organization_detail(
    ctx: OrganizationContext = Depends(require_permissions("organization:read")),
) -> OrganizationResponse:
    """Return profile details for an authorized active organization."""
    return serialize_organization(ctx.organization)


@router.patch(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Update permitted organization profile fields",
)
def patch_organization(
    payload: OrganizationUpdateRequest,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("organization:manage")),
    db: Session = Depends(get_db),
) -> OrganizationResponse:
    """Update permitted profile fields on the authorized organization."""
    ip_address, user_agent = _client_meta(request)
    return update_organization(
        db,
        ctx,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.post(
    "/{organization_id}/archive",
    response_model=OrganizationResponse,
    summary="Soft-archive an organization",
)
def post_archive_organization(
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("organization:manage")),
    db: Session = Depends(get_db),
) -> OrganizationResponse:
    """Soft-archive the organization without hard-deleting historical records."""
    ip_address, user_agent = _client_meta(request)
    return archive_organization(
        db,
        ctx,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.get(
    "/{organization_id}/memberships",
    response_model=OrganizationMembershipListResponse,
    summary="List organization memberships",
)
def get_organization_memberships(
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("memberships:read")),
    db: Session = Depends(get_db),
) -> OrganizationMembershipListResponse:
    """Return paginated memberships scoped strictly to the authorized organization."""
    items, meta = list_organization_memberships(
        db,
        ctx.organization.id,
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )
    return OrganizationMembershipListResponse(items=items, meta=meta)


@router.post(
    "/{organization_id}/facilities",
    response_model=FacilityResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a facility in the organization",
)
def post_create_facility(
    payload: FacilityCreateRequest,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("facilities:manage")),
    db: Session = Depends(get_db),
) -> FacilityResponse:
    """Create a manufacturing facility belonging to the path-scoped organization."""
    ip_address, user_agent = _client_meta(request)
    return create_facility(
        db,
        ctx,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.get(
    "/{organization_id}/facilities",
    response_model=FacilityListResponse,
    summary="List organization facilities",
)
def get_facilities(
    include_archived: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("facilities:read")),
    db: Session = Depends(get_db),
) -> FacilityListResponse:
    """Return paginated facilities scoped strictly to the authorized organization."""
    items, meta = list_facilities(
        db,
        ctx.organization.id,
        include_archived=include_archived,
        page=page,
        page_size=page_size,
    )
    return FacilityListResponse(items=items, meta=meta)


@router.get(
    "/{organization_id}/facilities/{facility_id}",
    response_model=FacilityResponse,
    summary="Get a single facility",
)
def get_facility_detail(
    facility_id: str,
    include_archived: bool = Query(default=False),
    ctx: OrganizationContext = Depends(require_permissions("facilities:read")),
    db: Session = Depends(get_db),
) -> FacilityResponse:
    """Return a single facility belonging to the authorized organization."""
    return get_facility(
        db,
        ctx.organization.id,
        facility_id,
        include_archived=include_archived,
    )


@router.patch(
    "/{organization_id}/facilities/{facility_id}",
    response_model=FacilityResponse,
    summary="Update permitted facility fields",
)
def patch_facility(
    facility_id: str,
    payload: FacilityUpdateRequest,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("facilities:manage")),
    db: Session = Depends(get_db),
) -> FacilityResponse:
    """Update a non-archived facility within the authorized organization."""
    ip_address, user_agent = _client_meta(request)
    return update_facility(
        db,
        ctx,
        facility_id,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.post(
    "/{organization_id}/facilities/{facility_id}/archive",
    response_model=FacilityResponse,
    summary="Soft-archive a facility",
)
def post_archive_facility(
    facility_id: str,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("facilities:manage")),
    db: Session = Depends(get_db),
) -> FacilityResponse:
    """Soft-archive a facility while preserving historical industrial records."""
    ip_address, user_agent = _client_meta(request)
    return archive_facility(
        db,
        ctx,
        facility_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.get(
    "/{organization_id}/facilities/{facility_id}/settings",
    response_model=FactorySettingsResponse,
    summary="Get facility operational settings",
)
def get_facility_settings(
    facility_id: str,
    ctx: OrganizationContext = Depends(require_permissions("settings:read")),
    db: Session = Depends(get_db),
) -> FactorySettingsResponse:
    """Return shared operational settings (or defaults if uninitialized) for a facility."""
    return get_factory_settings(db, ctx, facility_id)


@router.patch(
    "/{organization_id}/facilities/{facility_id}/settings",
    response_model=FactorySettingsResponse,
    summary="Update facility operational settings",
)
def patch_facility_settings(
    facility_id: str,
    payload: FactorySettingsUpdateRequest,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("settings:manage")),
    db: Session = Depends(get_db),
) -> FactorySettingsResponse:
    """Create or update shared operational defaults for an authorized facility."""
    ip_address, user_agent = _client_meta(request)
    return update_factory_settings(
        db,
        ctx,
        facility_id,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )
