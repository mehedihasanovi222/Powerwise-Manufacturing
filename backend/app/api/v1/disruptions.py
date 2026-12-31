"""Organization-scoped grid disruption, investigation, and backup energy endpoints (Phase 4.3.4)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.disruption import (
    BackupCostOrigin,
    BackupEnergyLogCreateRequest,
    BackupEnergyLogListResponse,
    BackupEnergyLogResponse,
    BackupEnergyLogUpdateRequest,
    DisruptionEventType,
    DisruptionInvestigationCreateRequest,
    DisruptionInvestigationListResponse,
    DisruptionInvestigationResponse,
    DisruptionInvestigationUpdateRequest,
    DisruptionSeverity,
    GridDisruptionCreateRequest,
    GridDisruptionListResponse,
    GridDisruptionResponse,
    GridDisruptionUpdateRequest,
    InvestigationStatus,
)
from app.services.disruption_service import (
    archive_disruption_event,
    create_backup_energy_log,
    create_disruption_event,
    create_disruption_investigation,
    get_backup_energy_log,
    get_disruption_event,
    get_disruption_investigation,
    list_backup_energy_logs,
    list_disruption_events,
    list_disruption_investigations,
    update_backup_energy_log,
    update_disruption_event,
    update_disruption_investigation,
)

router = APIRouter(
    prefix="/organizations/{organization_id}",
    tags=["Grid Disruptions & Backup Energy"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


# ---------------------------------------------------------------------------
# GridDisruptionEvent endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/disruptions",
    response_model=GridDisruptionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a grid disruption event",
)
def post_disruption_event(
    request: Request,
    payload: GridDisruptionCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:manage")),
    db: Session = Depends(get_db),
) -> GridDisruptionResponse:
    ip_address, user_agent = _client_meta(request)
    return create_disruption_event(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/disruptions",
    response_model=GridDisruptionListResponse,
    summary="List organization grid disruption events",
)
def get_disruption_events(
    facility_id: str | None = Query(default=None, max_length=36),
    event_type: DisruptionEventType | None = Query(default=None),
    severity: DisruptionSeverity | None = Query(default=None),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    include_archived: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("disruptions:read")),
    db: Session = Depends(get_db),
) -> GridDisruptionListResponse:
    items, meta = list_disruption_events(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        event_type=event_type,
        severity=severity,
        start_at=start_at,
        end_at=end_at,
        include_archived=include_archived,
        page=page,
        page_size=page_size,
    )
    return GridDisruptionListResponse(items=items, meta=meta)


@router.get(
    "/disruptions/{event_id}",
    response_model=GridDisruptionResponse,
    summary="Get grid disruption event details",
)
def get_disruption_event_detail(
    event_id: str,
    include_archived: bool = Query(default=False),
    ctx: OrganizationContext = Depends(require_permissions("disruptions:read")),
    db: Session = Depends(get_db),
) -> GridDisruptionResponse:
    return get_disruption_event(db, ctx.organization.id, event_id, include_archived=include_archived)


@router.patch(
    "/disruptions/{event_id}",
    response_model=GridDisruptionResponse,
    summary="Update a grid disruption event",
)
def patch_disruption_event(
    request: Request,
    event_id: str,
    payload: GridDisruptionUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:manage")),
    db: Session = Depends(get_db),
) -> GridDisruptionResponse:
    ip_address, user_agent = _client_meta(request)
    return update_disruption_event(db, ctx, event_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/disruptions/{event_id}/archive",
    response_model=GridDisruptionResponse,
    summary="Soft-archive a grid disruption event",
)
def post_archive_disruption_event(
    request: Request,
    event_id: str,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:manage")),
    db: Session = Depends(get_db),
) -> GridDisruptionResponse:
    ip_address, user_agent = _client_meta(request)
    return archive_disruption_event(db, ctx, event_id, ip_address=ip_address, user_agent=user_agent)


# ---------------------------------------------------------------------------
# DisruptionInvestigation endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/disruptions/{event_id}/investigations",
    response_model=DisruptionInvestigationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an investigation linked to a disruption event",
)
def post_disruption_investigation(
    request: Request,
    event_id: str,
    payload: DisruptionInvestigationCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:manage")),
    db: Session = Depends(get_db),
) -> DisruptionInvestigationResponse:
    ip_address, user_agent = _client_meta(request)
    return create_disruption_investigation(
        db,
        ctx,
        event_id,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.get(
    "/disruption-investigations",
    response_model=DisruptionInvestigationListResponse,
    summary="List organization disruption investigations",
)
def get_disruption_investigations(
    facility_id: str | None = Query(default=None, max_length=36),
    disruption_event_id: str | None = Query(default=None, max_length=36),
    status_filter: InvestigationStatus | None = Query(default=None, alias="status"),
    assigned_to_user_id: str | None = Query(default=None, max_length=36),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("disruptions:read")),
    db: Session = Depends(get_db),
) -> DisruptionInvestigationListResponse:
    items, meta = list_disruption_investigations(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        disruption_event_id=disruption_event_id,
        status=status_filter,
        assigned_to_user_id=assigned_to_user_id,
        page=page,
        page_size=page_size,
    )
    return DisruptionInvestigationListResponse(items=items, meta=meta)


@router.get(
    "/disruption-investigations/{investigation_id}",
    response_model=DisruptionInvestigationResponse,
    summary="Get disruption investigation details",
)
def get_disruption_investigation_detail(
    investigation_id: str,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:read")),
    db: Session = Depends(get_db),
) -> DisruptionInvestigationResponse:
    return get_disruption_investigation(db, ctx.organization.id, investigation_id)


@router.patch(
    "/disruption-investigations/{investigation_id}",
    response_model=DisruptionInvestigationResponse,
    summary="Update a disruption investigation",
)
def patch_disruption_investigation(
    request: Request,
    investigation_id: str,
    payload: DisruptionInvestigationUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:manage")),
    db: Session = Depends(get_db),
) -> DisruptionInvestigationResponse:
    ip_address, user_agent = _client_meta(request)
    return update_disruption_investigation(
        db,
        ctx,
        investigation_id,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


# ---------------------------------------------------------------------------
# BackupEnergyLog endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/backup-energy",
    response_model=BackupEnergyLogResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a backup energy usage and cost log",
)
def post_backup_energy_log(
    request: Request,
    payload: BackupEnergyLogCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:manage")),
    db: Session = Depends(get_db),
) -> BackupEnergyLogResponse:
    ip_address, user_agent = _client_meta(request)
    return create_backup_energy_log(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/backup-energy",
    response_model=BackupEnergyLogListResponse,
    summary="List organization backup energy logs",
)
def get_backup_energy_logs(
    facility_id: str | None = Query(default=None, max_length=36),
    energy_source_id: str | None = Query(default=None, max_length=36),
    disruption_event_id: str | None = Query(default=None, max_length=36),
    cost_origin: BackupCostOrigin | None = Query(default=None),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("disruptions:read")),
    db: Session = Depends(get_db),
) -> BackupEnergyLogListResponse:
    items, meta = list_backup_energy_logs(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        energy_source_id=energy_source_id,
        disruption_event_id=disruption_event_id,
        cost_origin=cost_origin,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return BackupEnergyLogListResponse(items=items, meta=meta)


@router.get(
    "/backup-energy/{log_id}",
    response_model=BackupEnergyLogResponse,
    summary="Get backup energy log details",
)
def get_backup_energy_log_detail(
    log_id: str,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:read")),
    db: Session = Depends(get_db),
) -> BackupEnergyLogResponse:
    return get_backup_energy_log(db, ctx.organization.id, log_id)


@router.patch(
    "/backup-energy/{log_id}",
    response_model=BackupEnergyLogResponse,
    summary="Update a backup energy log",
)
def patch_backup_energy_log(
    request: Request,
    log_id: str,
    payload: BackupEnergyLogUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("disruptions:manage")),
    db: Session = Depends(get_db),
) -> BackupEnergyLogResponse:
    ip_address, user_agent = _client_meta(request)
    return update_backup_energy_log(db, ctx, log_id, payload, ip_address=ip_address, user_agent=user_agent)
