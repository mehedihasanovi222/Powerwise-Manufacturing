"""Organization-scoped ScheduleRun, ScheduleAlternative, ScheduleSlot, and BusinessImpactComparison APIs (Phase 4.3.6)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.scheduling import (
    BusinessImpactComparisonCreateRequest,
    BusinessImpactComparisonListResponse,
    BusinessImpactComparisonResponse,
    ScheduleAlternativeListResponse,
    ScheduleAlternativesBatchRequest,
    ScheduleMode,
    ScheduleRunCreateRequest,
    ScheduleRunListResponse,
    ScheduleRunResponse,
    ScheduleRunStatus,
    ScheduleRunUpdateRequest,
    ScheduleSlotListResponse,
    ScheduleSlotsBatchRequest,
    ScheduleSlotsBatchResponse,
    StrategyKey,
    TariffBand,
)
from app.services.scheduling_service import (
    add_schedule_alternatives,
    add_schedule_slots,
    create_impact_comparison,
    create_schedule_run,
    get_schedule_run,
    list_impact_comparisons,
    list_impact_comparisons_for_run,
    list_schedule_alternatives,
    list_schedule_runs,
    list_schedule_slots,
    update_schedule_run,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/schedules",
    tags=["Production Scheduling Persistence"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.post(
    "/runs",
    response_model=ScheduleRunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a schedule run with optional inline alternatives, slots, and impact comparisons",
)
def post_schedule_run(
    request: Request,
    payload: ScheduleRunCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("scheduling:manage")),
    db: Session = Depends(get_db),
) -> ScheduleRunResponse:
    ip_address, user_agent = _client_meta(request)
    return create_schedule_run(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/runs",
    response_model=ScheduleRunListResponse,
    summary="List organization schedule runs",
)
def get_schedule_runs(
    facility_id: str | None = Query(default=None, max_length=36),
    source_dataset_id: str | None = Query(default=None, max_length=36),
    forecast_run_id: str | None = Query(default=None, max_length=36),
    mode: ScheduleMode | None = Query(default=None),
    status_filter: ScheduleRunStatus | None = Query(default=None, alias="status"),
    recommended_strategy_key: StrategyKey | None = Query(default=None),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("scheduling:read")),
    db: Session = Depends(get_db),
) -> ScheduleRunListResponse:
    items, meta = list_schedule_runs(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        source_dataset_id=source_dataset_id,
        forecast_run_id=forecast_run_id,
        mode=mode,
        status=status_filter,
        recommended_strategy_key=recommended_strategy_key,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return ScheduleRunListResponse(items=items, meta=meta)


@router.get(
    "/runs/{run_id}",
    response_model=ScheduleRunResponse,
    summary="Get schedule run details",
)
def get_schedule_run_detail(
    run_id: str,
    ctx: OrganizationContext = Depends(require_permissions("scheduling:read")),
    db: Session = Depends(get_db),
) -> ScheduleRunResponse:
    return get_schedule_run(db, ctx.organization.id, run_id)


@router.patch(
    "/runs/{run_id}",
    response_model=ScheduleRunResponse,
    summary="Update permitted lifecycle metadata on a schedule run",
)
def patch_schedule_run(
    request: Request,
    run_id: str,
    payload: ScheduleRunUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("scheduling:manage")),
    db: Session = Depends(get_db),
) -> ScheduleRunResponse:
    ip_address, user_agent = _client_meta(request)
    return update_schedule_run(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/runs/{run_id}/alternatives",
    response_model=ScheduleAlternativeListResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Persist strategy alternatives for a schedule run",
)
def post_schedule_alternatives(
    request: Request,
    run_id: str,
    payload: ScheduleAlternativesBatchRequest,
    ctx: OrganizationContext = Depends(require_permissions("scheduling:manage")),
    db: Session = Depends(get_db),
) -> ScheduleAlternativeListResponse:
    ip_address, user_agent = _client_meta(request)
    items = add_schedule_alternatives(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)
    return ScheduleAlternativeListResponse(schedule_run_id=run_id, items=items)


@router.get(
    "/runs/{run_id}/alternatives",
    response_model=ScheduleAlternativeListResponse,
    summary="List strategy alternatives for a schedule run",
)
def get_schedule_alternatives(
    run_id: str,
    strategy_key: StrategyKey | None = Query(default=None),
    ctx: OrganizationContext = Depends(require_permissions("scheduling:read")),
    db: Session = Depends(get_db),
) -> ScheduleAlternativeListResponse:
    items = list_schedule_alternatives(db, ctx.organization.id, run_id, strategy_key=strategy_key)
    return ScheduleAlternativeListResponse(schedule_run_id=run_id, items=items)


@router.post(
    "/runs/{run_id}/slots",
    response_model=ScheduleSlotsBatchResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bulk persist schedule slots in bounded batches for a schedule run",
)
def post_schedule_slots(
    request: Request,
    run_id: str,
    payload: ScheduleSlotsBatchRequest,
    ctx: OrganizationContext = Depends(require_permissions("scheduling:manage")),
    db: Session = Depends(get_db),
) -> ScheduleSlotsBatchResponse:
    ip_address, user_agent = _client_meta(request)
    return add_schedule_slots(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/runs/{run_id}/slots",
    response_model=ScheduleSlotListResponse,
    summary="List paginated schedule slots for a schedule run",
)
def get_schedule_slots(
    run_id: str,
    strategy_key: StrategyKey | None = Query(default=None),
    alternative_id: str | None = Query(default=None, max_length=36),
    production_order_id: str | None = Query(default=None, max_length=36),
    equipment_id: str | None = Query(default=None, max_length=36),
    tariff_band: TariffBand | None = Query(default=None),
    is_backup_slot: bool | None = Query(default=None),
    is_deadline_risk: bool | None = Query(default=None),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    ctx: OrganizationContext = Depends(require_permissions("scheduling:read")),
    db: Session = Depends(get_db),
) -> ScheduleSlotListResponse:
    items, meta = list_schedule_slots(
        db,
        ctx.organization.id,
        run_id,
        strategy_key=strategy_key,
        alternative_id=alternative_id,
        production_order_id=production_order_id,
        equipment_id=equipment_id,
        tariff_band=tariff_band,
        is_backup_slot=is_backup_slot,
        is_deadline_risk=is_deadline_risk,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return ScheduleSlotListResponse(schedule_run_id=run_id, items=items, meta=meta)


@router.post(
    "/runs/{run_id}/impact-comparisons",
    response_model=BusinessImpactComparisonResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Persist an estimated business impact comparison for a schedule run",
)
def post_impact_comparison(
    request: Request,
    run_id: str,
    payload: BusinessImpactComparisonCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("scheduling:manage")),
    db: Session = Depends(get_db),
) -> BusinessImpactComparisonResponse:
    ip_address, user_agent = _client_meta(request)
    return create_impact_comparison(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/runs/{run_id}/impact-comparisons",
    response_model=BusinessImpactComparisonListResponse,
    summary="List estimated business impact comparisons for a schedule run",
)
def get_run_impact_comparisons(
    run_id: str,
    currency_code: str | None = Query(default=None, min_length=3, max_length=3),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("scheduling:read")),
    db: Session = Depends(get_db),
) -> BusinessImpactComparisonListResponse:
    items, meta = list_impact_comparisons_for_run(
        db,
        ctx.organization.id,
        run_id,
        currency_code=currency_code,
        page=page,
        page_size=page_size,
    )
    return BusinessImpactComparisonListResponse(items=items, meta=meta)


@router.get(
    "/impact-comparisons",
    response_model=BusinessImpactComparisonListResponse,
    summary="List organization business impact comparisons",
)
def get_impact_comparisons(
    facility_id: str | None = Query(default=None, max_length=36),
    schedule_run_id: str | None = Query(default=None, max_length=36),
    currency_code: str | None = Query(default=None, min_length=3, max_length=3),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("scheduling:read")),
    db: Session = Depends(get_db),
) -> BusinessImpactComparisonListResponse:
    items, meta = list_impact_comparisons(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        schedule_run_id=schedule_run_id,
        currency_code=currency_code,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return BusinessImpactComparisonListResponse(items=items, meta=meta)
