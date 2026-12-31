"""Organization-scoped EnergyRecord CRUD and descriptive Energy Analytics endpoints (Phase 4.3.4)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.energy import (
    EnergyAnalyticsSnapshotListResponse,
    EnergyAnalyticsSummaryResponse,
    EnergyBreakdownsResponse,
    EnergyDataOrigin,
    EnergyRecordCreateRequest,
    EnergyRecordListResponse,
    EnergyRecordResponse,
    EnergyRecordUpdateRequest,
    EnergyTimeSeriesResponse,
    TimeSeriesInterval,
)
from app.services.energy_service import (
    create_energy_record,
    get_energy_analytics_summary,
    get_energy_breakdowns,
    get_energy_record,
    get_energy_time_series,
    list_energy_analytics_snapshots,
    list_energy_records,
    update_energy_record,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/energy",
    tags=["Energy Records & Analytics"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.get(
    "/records",
    response_model=EnergyRecordListResponse,
    summary="List organization energy records",
)
def get_energy_records(
    facility_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    equipment_id: str | None = Query(default=None, max_length=36),
    energy_source_id: str | None = Query(default=None, max_length=36),
    shift_id: str | None = Query(default=None, max_length=36),
    data_origin: EnergyDataOrigin | None = Query(default=None),
    disruption_only: bool = Query(default=False),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("energy:read")),
    db: Session = Depends(get_db),
) -> EnergyRecordListResponse:
    """Return paginated EnergyRecord observations strictly scoped to the organization."""
    items, meta = list_energy_records(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        data_origin=data_origin,
        disruption_only=disruption_only,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return EnergyRecordListResponse(items=items, meta=meta)


@router.get(
    "/records/{record_id}",
    response_model=EnergyRecordResponse,
    summary="Get energy record details",
)
def get_energy_record_detail(
    record_id: str,
    ctx: OrganizationContext = Depends(require_permissions("energy:read")),
    db: Session = Depends(get_db),
) -> EnergyRecordResponse:
    """Return a single EnergyRecord preserving provenance and dataset linkage."""
    return get_energy_record(db, ctx.organization.id, record_id)


@router.post(
    "/records",
    response_model=EnergyRecordResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a manual or estimated energy observation",
)
def post_energy_record(
    request: Request,
    payload: EnergyRecordCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("energy:manage")),
    db: Session = Depends(get_db),
) -> EnergyRecordResponse:
    """Create a manual or estimated EnergyRecord without altering uploaded CSV data."""
    ip_address, user_agent = _client_meta(request)
    return create_energy_record(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.patch(
    "/records/{record_id}",
    response_model=EnergyRecordResponse,
    summary="Correct a non-imported energy observation",
)
def patch_energy_record(
    request: Request,
    record_id: str,
    payload: EnergyRecordUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("energy:manage")),
    db: Session = Depends(get_db),
) -> EnergyRecordResponse:
    """Update permitted fields on manual/estimated records; rejects observed_upload mutations."""
    ip_address, user_agent = _client_meta(request)
    return update_energy_record(db, ctx, record_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/analytics/summary",
    response_model=EnergyAnalyticsSummaryResponse,
    summary="Get descriptive energy analytics summary",
)
def get_analytics_summary(
    facility_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    equipment_id: str | None = Query(default=None, max_length=36),
    energy_source_id: str | None = Query(default=None, max_length=36),
    shift_id: str | None = Query(default=None, max_length=36),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> EnergyAnalyticsSummaryResponse:
    """Aggregate descriptive energy, disruption, backup, and downtime metrics honestly."""
    return get_energy_analytics_summary(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        start_at=start_at,
        end_at=end_at,
    )


@router.get(
    "/analytics/time-series",
    response_model=EnergyTimeSeriesResponse,
    summary="Get aggregated energy time-series",
)
def get_analytics_time_series(
    interval: TimeSeriesInterval = Query(default="daily"),
    facility_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    equipment_id: str | None = Query(default=None, max_length=36),
    energy_source_id: str | None = Query(default=None, max_length=36),
    shift_id: str | None = Query(default=None, max_length=36),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    limit: int = Query(default=366, ge=1, le=1000),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> EnergyTimeSeriesResponse:
    """Return time-bucketed descriptive energy observations preserving missing values as null."""
    return get_energy_time_series(
        db,
        ctx.organization.id,
        interval=interval,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        start_at=start_at,
        end_at=end_at,
        limit=limit,
    )


@router.get(
    "/analytics/breakdowns",
    response_model=EnergyBreakdownsResponse,
    summary="Get equipment and energy-source breakdowns",
)
def get_analytics_breakdowns(
    facility_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    equipment_id: str | None = Query(default=None, max_length=36),
    energy_source_id: str | None = Query(default=None, max_length=36),
    shift_id: str | None = Query(default=None, max_length=36),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> EnergyBreakdownsResponse:
    """Return equipment-wise and energy-source-wise descriptive energy breakdowns."""
    return get_energy_breakdowns(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        start_at=start_at,
        end_at=end_at,
    )


@router.get(
    "/analytics/snapshots",
    response_model=EnergyAnalyticsSnapshotListResponse,
    summary="List persisted energy analytics snapshots",
)
def get_analytics_snapshots(
    facility_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> EnergyAnalyticsSnapshotListResponse:
    """Return read-only paginated EnergyAnalyticsSnapshot rows for the organization."""
    items, meta = list_energy_analytics_snapshots(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        page=page,
        page_size=page_size,
    )
    return EnergyAnalyticsSnapshotListResponse(items=items, meta=meta)
