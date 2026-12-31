"""Organization-scoped ForecastRun, ForecastPoint, and read-only ML model registry APIs (Phase 4.3.5)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.forecast import (
    ForecastInterval,
    ForecastPointListResponse,
    ForecastPointsBatchRequest,
    ForecastPointsBatchResponse,
    ForecastPredictNextHourRequest,
    ForecastPredictNextHourResponse,
    ForecastRunCreateRequest,
    ForecastRunListResponse,
    ForecastRunResponse,
    ForecastRunUpdateRequest,
    MlModelListResponse,
    ModelStatus,
    ModelTaskType,
    ResultOrigin,
    RunStatus,
)
from app.services.forecast_inference_service import predict_next_hour_energy
from app.services.forecast_service import (
    add_forecast_points,
    create_forecast_run,
    get_forecast_run,
    list_forecast_points,
    list_forecast_runs,
    list_ml_models,
    update_forecast_run,
)

router = APIRouter(
    prefix="/organizations/{organization_id}",
    tags=["Forecasts & ML Registry"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.get(
    "/ml-models",
    response_model=MlModelListResponse,
    summary="List authorized org-scoped and shared ML model registry entries (read-only)",
)
def get_ml_models(
    task_type: ModelTaskType | None = Query(default=None),
    status_filter: ModelStatus | None = Query(default=None, alias="status"),
    model_key: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> MlModelListResponse:
    items, meta = list_ml_models(
        db,
        ctx.organization.id,
        task_type=task_type,
        status=status_filter,
        model_key=model_key,
        page=page,
        page_size=page_size,
    )
    return MlModelListResponse(items=items, meta=meta)


@router.post(
    "/forecasts/runs",
    response_model=ForecastRunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a forecast run with optional inline forecast points",
)
def post_forecast_run(
    request: Request,
    payload: ForecastRunCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> ForecastRunResponse:
    ip_address, user_agent = _client_meta(request)
    return create_forecast_run(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/forecasts/predict-next-hour",
    response_model=ForecastPredictNextHourResponse,
    status_code=status.HTTP_200_OK,
    summary="Run one-step-ahead (next 1 hour) ML energy forecast from stored hourly history",
)
def post_predict_next_hour(
    request: Request,
    payload: ForecastPredictNextHourRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> ForecastPredictNextHourResponse:
    """Execute the verified v1 forecasting model for a single next-hour prediction."""
    ip_address, user_agent = _client_meta(request)
    return predict_next_hour_energy(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/forecasts/runs",
    response_model=ForecastRunListResponse,
    summary="List organization forecast runs",
)
def get_forecast_runs(
    facility_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    model_registry_id: str | None = Query(default=None, max_length=36),
    method_name: str | None = Query(default=None, max_length=80),
    result_origin: ResultOrigin | None = Query(default=None),
    status_filter: RunStatus | None = Query(default=None, alias="status"),
    interval_granularity: ForecastInterval | None = Query(default=None),
    target_metric: str | None = Query(default=None, max_length=32),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> ForecastRunListResponse:
    items, meta = list_forecast_runs(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        model_registry_id=model_registry_id,
        method_name=method_name,
        result_origin=result_origin,
        status=status_filter,
        interval_granularity=interval_granularity,
        target_metric=target_metric,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return ForecastRunListResponse(items=items, meta=meta)


@router.get(
    "/forecasts/runs/{run_id}",
    response_model=ForecastRunResponse,
    summary="Get forecast run details",
)
def get_forecast_run_detail(
    run_id: str,
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> ForecastRunResponse:
    return get_forecast_run(db, ctx.organization.id, run_id)


@router.patch(
    "/forecasts/runs/{run_id}",
    response_model=ForecastRunResponse,
    summary="Update forecast run lifecycle status or evaluation summary",
)
def patch_forecast_run(
    request: Request,
    run_id: str,
    payload: ForecastRunUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> ForecastRunResponse:
    ip_address, user_agent = _client_meta(request)
    return update_forecast_run(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/forecasts/runs/{run_id}/points",
    response_model=ForecastPointsBatchResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bulk persist forecast points for a forecast run",
)
def post_forecast_points(
    request: Request,
    run_id: str,
    payload: ForecastPointsBatchRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> ForecastPointsBatchResponse:
    ip_address, user_agent = _client_meta(request)
    return add_forecast_points(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/forecasts/runs/{run_id}/points",
    response_model=ForecastPointListResponse,
    summary="List forecast points for a forecast run",
)
def get_forecast_points(
    run_id: str,
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    is_peak_risk: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> ForecastPointListResponse:
    items, meta = list_forecast_points(
        db,
        ctx.organization.id,
        run_id,
        start_at=start_at,
        end_at=end_at,
        is_peak_risk=is_peak_risk,
        page=page,
        page_size=page_size,
    )
    return ForecastPointListResponse(forecast_run_id=run_id, items=items, meta=meta)
