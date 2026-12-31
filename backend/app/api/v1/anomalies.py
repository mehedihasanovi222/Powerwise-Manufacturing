"""Organization-scoped AnomalyRun and AnomalyEvent persistence APIs (Phase 4.3.5)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.anomaly import (
    AnomalyClassification,
    AnomalyDirection,
    AnomalyEventListResponse,
    AnomalyEventResponse,
    AnomalyEventReviewRequest,
    AnomalyEventsBatchRequest,
    AnomalyEventsBatchResponse,
    AnomalyRunCreateRequest,
    AnomalyRunListResponse,
    AnomalyRunResponse,
    AnomalyRunUpdateRequest,
    AnomalySeverity,
)
from app.schemas.forecast import ResultOrigin, RunStatus
from app.services.anomaly_service import (
    add_anomaly_events,
    create_anomaly_run,
    get_anomaly_event,
    get_anomaly_run,
    list_anomaly_events,
    list_anomaly_runs,
    review_anomaly_event,
    update_anomaly_run,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/anomalies",
    tags=["Anomalies"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.post(
    "/runs",
    response_model=AnomalyRunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an anomaly detection run with optional inline anomaly events",
)
def post_anomaly_run(
    request: Request,
    payload: AnomalyRunCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> AnomalyRunResponse:
    ip_address, user_agent = _client_meta(request)
    return create_anomaly_run(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/runs",
    response_model=AnomalyRunListResponse,
    summary="List organization anomaly detection runs",
)
def get_anomaly_runs(
    facility_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    model_registry_id: str | None = Query(default=None, max_length=36),
    method_name: str | None = Query(default=None, max_length=80),
    result_origin: ResultOrigin | None = Query(default=None),
    status_filter: RunStatus | None = Query(default=None, alias="status"),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> AnomalyRunListResponse:
    items, meta = list_anomaly_runs(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        model_registry_id=model_registry_id,
        method_name=method_name,
        result_origin=result_origin,
        status=status_filter,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return AnomalyRunListResponse(items=items, meta=meta)


@router.get(
    "/runs/{run_id}",
    response_model=AnomalyRunResponse,
    summary="Get anomaly detection run details",
)
def get_anomaly_run_detail(
    run_id: str,
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> AnomalyRunResponse:
    return get_anomaly_run(db, ctx.organization.id, run_id)


@router.patch(
    "/runs/{run_id}",
    response_model=AnomalyRunResponse,
    summary="Update anomaly run lifecycle status or summary metadata",
)
def patch_anomaly_run(
    request: Request,
    run_id: str,
    payload: AnomalyRunUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> AnomalyRunResponse:
    ip_address, user_agent = _client_meta(request)
    return update_anomaly_run(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/runs/{run_id}/events",
    response_model=AnomalyEventsBatchResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bulk persist anomaly events for an anomaly run",
)
def post_anomaly_events(
    request: Request,
    run_id: str,
    payload: AnomalyEventsBatchRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> AnomalyEventsBatchResponse:
    ip_address, user_agent = _client_meta(request)
    return add_anomaly_events(db, ctx, run_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/runs/{run_id}/events",
    response_model=AnomalyEventListResponse,
    summary="List anomaly events belonging to a specific anomaly run",
)
def get_anomaly_run_events(
    run_id: str,
    equipment_id: str | None = Query(default=None, max_length=36),
    severity: AnomalySeverity | None = Query(default=None),
    direction: AnomalyDirection | None = Query(default=None),
    classification: AnomalyClassification | None = Query(default=None),
    reviewed: bool | None = Query(default=None),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> AnomalyEventListResponse:
    items, meta = list_anomaly_events(
        db,
        ctx.organization.id,
        anomaly_run_id=run_id,
        equipment_id=equipment_id,
        severity=severity,
        direction=direction,
        classification=classification,
        reviewed=reviewed,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return AnomalyEventListResponse(anomaly_run_id=run_id, items=items, meta=meta)


@router.get(
    "/events",
    response_model=AnomalyEventListResponse,
    summary="List organization anomaly events across runs",
)
def get_anomaly_events(
    anomaly_run_id: str | None = Query(default=None, max_length=36),
    dataset_id: str | None = Query(default=None, max_length=36),
    facility_id: str | None = Query(default=None, max_length=36),
    equipment_id: str | None = Query(default=None, max_length=36),
    severity: AnomalySeverity | None = Query(default=None),
    direction: AnomalyDirection | None = Query(default=None),
    classification: AnomalyClassification | None = Query(default=None),
    run_status: RunStatus | None = Query(default=None),
    reviewed: bool | None = Query(default=None),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> AnomalyEventListResponse:
    items, meta = list_anomaly_events(
        db,
        ctx.organization.id,
        anomaly_run_id=anomaly_run_id,
        dataset_id=dataset_id,
        facility_id=facility_id,
        equipment_id=equipment_id,
        severity=severity,
        direction=direction,
        classification=classification,
        run_status=run_status,
        reviewed=reviewed,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return AnomalyEventListResponse(anomaly_run_id=anomaly_run_id, items=items, meta=meta)


@router.get(
    "/events/{event_id}",
    response_model=AnomalyEventResponse,
    summary="Get anomaly event details",
)
def get_anomaly_event_detail(
    event_id: str,
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> AnomalyEventResponse:
    return get_anomaly_event(db, ctx.organization.id, event_id)


@router.patch(
    "/events/{event_id}",
    response_model=AnomalyEventResponse,
    summary="Update operator review classification and notes on an anomaly event",
)
def patch_anomaly_event_review(
    request: Request,
    event_id: str,
    payload: AnomalyEventReviewRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:manage")),
    db: Session = Depends(get_db),
) -> AnomalyEventResponse:
    ip_address, user_agent = _client_meta(request)
    return review_anomaly_event(db, ctx, event_id, payload, ip_address=ip_address, user_agent=user_agent)
