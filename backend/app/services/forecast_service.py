"""Organization-scoped ForecastRun, ForecastPoint, and read-only MlModelRegistry services (Phase 4.3.5).

Persists outputs produced by external/frontend statistical forecasting engines without
implementing or duplicating forecasting algorithms.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.analytics import ForecastPoint, ForecastRun, MlModelRegistry
from app.models.base import utc_now
from app.models.energy import Dataset
from app.models.identity import Facility
from app.schemas.common import PaginationMeta
from app.schemas.forecast import (
    ForecastPointInput,
    ForecastPointResponse,
    ForecastPointsBatchRequest,
    ForecastPointsBatchResponse,
    ForecastRunCreateRequest,
    ForecastRunResponse,
    ForecastRunUpdateRequest,
    MlModelSummary,
)
from app.services.auth_service import record_audit_event
from app.services.organization_service import build_pagination_meta

PERSIST_BATCH_SIZE = 500
_ALLOWED_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "running": frozenset({"running", "completed", "failed"}),
    "completed": frozenset({"completed"}),
    "failed": frozenset({"failed"}),
}


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive datetimes to timezone-aware UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def validate_date_range(start_at: datetime | None, end_at: datetime | None) -> tuple[datetime | None, datetime | None]:
    """Validate optional start_at/end_at query bounds."""
    norm_start = ensure_utc(start_at) if start_at is not None else None
    norm_end = ensure_utc(end_at) if end_at is not None else None
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message="end_at must be greater than or equal to start_at.",
        )
    return norm_start, norm_end


def validate_status_transition(current_status: str, target_status: str) -> None:
    """Protect historical completed/failed runs from being reverted to running/other terminal states."""
    allowed = _ALLOWED_STATUS_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise PowerWiseAPIError(
            status_code=409,
            code="INVALID_RUN_STATUS_TRANSITION",
            message=f"Cannot transition run status from '{current_status}' to '{target_status}'.",
        )


def validate_facility_and_dataset(
    db: Session,
    organization_id: str,
    facility_id: str,
    dataset_id: str,
    *,
    allow_archived: bool = False,
) -> tuple[Facility, Dataset]:
    """Validate facility and dataset exist in organization_id and belong together."""
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        organization_id,
        resource_name="Facility",
        allow_archived=allow_archived,
    )
    dataset = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        organization_id,
        resource_name="Dataset",
        allow_archived=allow_archived,
    )
    if dataset.facility_id != facility.id:
        raise PowerWiseAPIError(
            status_code=400,
            code="FACILITY_DATASET_MISMATCH",
            message="The specified dataset does not belong to the specified facility.",
        )
    return facility, dataset


def resolve_model_registry_entry(
    db: Session,
    organization_id: str,
    model_registry_id: str | None,
    *,
    expected_task_type: str,
) -> MlModelRegistry | None:
    """Resolve an org-owned or global (organization_id IS NULL) ML model registry record."""
    if model_registry_id is None:
        return None
    model = db.scalar(
        select(MlModelRegistry).where(
            MlModelRegistry.id == model_registry_id,
            or_(
                MlModelRegistry.organization_id == organization_id,
                MlModelRegistry.organization_id.is_(None),
            ),
        )
    )
    if model is None:
        raise PowerWiseAPIError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="ML model registry entry was not found in this organization.",
        )
    if model.task_type != expected_task_type:
        raise PowerWiseAPIError(
            status_code=400,
            code="MODEL_TASK_MISMATCH",
            message=f"Selected model task_type '{model.task_type}' does not match '{expected_task_type}'.",
        )
    return model


def serialize_model_summary(model: MlModelRegistry) -> MlModelSummary:
    return MlModelSummary(
        id=model.id,
        organization_id=model.organization_id,
        model_key=model.model_key,
        version=model.version,
        task_type=model.task_type,
        algorithm_name=model.algorithm_name,
        status=model.status,
        metrics_json=model.metrics_json,
        hyperparameters_json=model.hyperparameters_json,
        training_dataset_ref=model.training_dataset_ref,
        notes=model.notes,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def batch_load_models(
    db: Session,
    organization_id: str,
    model_ids: set[str],
) -> dict[str, MlModelSummary]:
    if not model_ids:
        return {}
    rows = db.scalars(
        select(MlModelRegistry).where(
            MlModelRegistry.id.in_(list(model_ids)),
            or_(
                MlModelRegistry.organization_id == organization_id,
                MlModelRegistry.organization_id.is_(None),
            ),
        )
    ).all()
    return {m.id: serialize_model_summary(m) for m in rows}


def _batch_point_counts(db: Session, run_ids: list[str]) -> dict[str, int]:
    if not run_ids:
        return {}
    rows = db.execute(
        select(ForecastPoint.forecast_run_id, func.count(ForecastPoint.id))
        .where(ForecastPoint.forecast_run_id.in_(run_ids))
        .group_by(ForecastPoint.forecast_run_id)
    ).all()
    return {str(run_id): int(cnt or 0) for run_id, cnt in rows}


def serialize_forecast_point(pt: ForecastPoint) -> ForecastPointResponse:
    return ForecastPointResponse(
        id=pt.id,
        forecast_run_id=pt.forecast_run_id,
        step_index=pt.step_index,
        target_timestamp=pt.target_timestamp,
        predicted_value=pt.predicted_value,
        lower_bound=pt.lower_bound,
        upper_bound=pt.upper_bound,
        is_peak_risk=pt.is_peak_risk,
        peak_risk_level=pt.peak_risk_level,
        created_at=pt.created_at,
        updated_at=pt.updated_at,
    )


def serialize_forecast_run(
    run: ForecastRun,
    *,
    model: MlModelSummary | None = None,
    point_count: int = 0,
) -> ForecastRunResponse:
    return ForecastRunResponse(
        id=run.id,
        organization_id=run.organization_id,
        facility_id=run.facility_id,
        dataset_id=run.dataset_id,
        model_registry_id=run.model_registry_id,
        model=model,
        created_by_user_id=run.created_by_user_id,
        method_name=run.method_name,
        result_origin=run.result_origin,
        status=run.status,
        target_metric=run.target_metric,
        interval_granularity=run.interval_granularity,
        horizon_steps=run.horizon_steps,
        peak_risk_threshold_kw=run.peak_risk_threshold_kw,
        parameters_json=run.parameters_json,
        summary_metrics_json=run.summary_metrics_json,
        point_count=point_count,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _persist_forecast_points_batched(
    db: Session,
    run: ForecastRun,
    points: list[ForecastPointInput],
    *,
    check_existing: bool,
) -> tuple[int, int, int]:
    """Validate and insert ForecastPoint rows in bounded batches under the parent ForecastRun."""
    if run.status == "failed":
        raise PowerWiseAPIError(
            status_code=409,
            code="RUN_NOT_ACCEPTING_RESULTS",
            message="Forecast points cannot be stored under a failed forecast run.",
        )
    seen_steps: set[int] = set()
    for pt in points:
        if pt.step_index >= run.horizon_steps:
            raise PowerWiseAPIError(
                status_code=400,
                code="INVALID_STEP_INDEX",
                message=f"Forecast point step_index {pt.step_index} must be less than horizon_steps ({run.horizon_steps}).",
            )
        if pt.step_index in seen_steps:
            raise PowerWiseAPIError(
                status_code=400,
                code="DUPLICATE_STEP_INDEX",
                message=f"Duplicate step_index {pt.step_index} in forecast points payload.",
            )
        seen_steps.add(pt.step_index)

    if check_existing and seen_steps:
        step_list = sorted(seen_steps)
        for idx in range(0, len(step_list), PERSIST_BATCH_SIZE):
            chunk = step_list[idx : idx + PERSIST_BATCH_SIZE]
            existing_step = db.scalar(
                select(ForecastPoint.step_index).where(
                    ForecastPoint.forecast_run_id == run.id,
                    ForecastPoint.step_index.in_(chunk),
                )
            )
            if existing_step is not None:
                raise PowerWiseAPIError(
                    status_code=409,
                    code="DUPLICATE_STEP_INDEX",
                    message=f"Forecast point step_index {existing_step} already exists for this forecast run.",
                )

    for idx in range(0, len(points), PERSIST_BATCH_SIZE):
        batch_models = [
            ForecastPoint(
                forecast_run_id=run.id,
                step_index=pt.step_index,
                target_timestamp=ensure_utc(pt.target_timestamp),
                predicted_value=pt.predicted_value,
                lower_bound=pt.lower_bound,
                upper_bound=pt.upper_bound,
                is_peak_risk=pt.is_peak_risk,
                peak_risk_level=pt.peak_risk_level,
            )
            for pt in points[idx : idx + PERSIST_BATCH_SIZE]
        ]
        db.add_all(batch_models)
        db.flush()

    return len(points), min(seen_steps), max(seen_steps)


def list_ml_models(
    db: Session,
    organization_id: str,
    *,
    task_type: str | None = None,
    status: str | None = None,
    model_key: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[MlModelSummary], PaginationMeta]:
    """List authorized org-scoped and global platform ML model registry entries (read-only)."""
    conditions: list[Any] = [
        or_(
            MlModelRegistry.organization_id == organization_id,
            MlModelRegistry.organization_id.is_(None),
        )
    ]
    if task_type is not None:
        conditions.append(MlModelRegistry.task_type == task_type)
    if status is not None:
        conditions.append(MlModelRegistry.status == status)
    if model_key is not None:
        conditions.append(MlModelRegistry.model_key == model_key)

    total = int(db.scalar(select(func.count(MlModelRegistry.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(MlModelRegistry)
        .where(*conditions)
        .order_by(MlModelRegistry.model_key.asc(), MlModelRegistry.created_at.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_model_summary(m) for m in rows], build_pagination_meta(page, page_size, total)


def create_forecast_run(
    db: Session,
    ctx: OrganizationContext,
    payload: ForecastRunCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ForecastRunResponse:
    """Create a ForecastRun and optional inline ForecastPoint batch atomically."""
    facility, dataset = validate_facility_and_dataset(
        db,
        ctx.organization.id,
        payload.facility_id,
        payload.dataset_id,
        allow_archived=False,
    )
    model = resolve_model_registry_entry(
        db,
        ctx.organization.id,
        payload.model_registry_id,
        expected_task_type="demand_forecast",
    )

    run = ForecastRun(
        organization_id=ctx.organization.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        model_registry_id=model.id if model is not None else None,
        created_by_user_id=ctx.user.id,
        method_name=payload.method_name,
        result_origin=payload.result_origin,
        status=payload.status,
        target_metric=payload.target_metric,
        interval_granularity=payload.interval_granularity,
        horizon_steps=payload.horizon_steps,
        peak_risk_threshold_kw=payload.peak_risk_threshold_kw,
        parameters_json=payload.parameters_json,
        summary_metrics_json=payload.summary_metrics_json,
    )
    point_count = 0
    try:
        db.add(run)
        db.flush()

        min_step = max_step = None
        if payload.points:
            point_count, min_step, max_step = _persist_forecast_points_batched(
                db,
                run,
                payload.points,
                check_existing=False,
            )

        record_audit_event(
            db,
            action="forecast_run.created",
            entity_type="forecast_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            summary="Forecast run metadata persisted.",
            changes_json={
                "dataset_id": dataset.id,
                "method_name": run.method_name,
                "result_origin": run.result_origin,
                "status": run.status,
                "horizon_steps": run.horizon_steps,
                "model_registry_id": run.model_registry_id,
                "inline_point_count": point_count,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        if point_count > 0:
            record_audit_event(
                db,
                action="forecast_points.persisted",
                entity_type="forecast_run",
                entity_id=run.id,
                actor_user_id=ctx.user.id,
                organization_id=ctx.organization.id,
                facility_id=facility.id,
                summary="Forecast points persisted with run creation.",
                changes_json={
                    "point_count": point_count,
                    "min_step_index": min_step,
                    "max_step_index": max_step,
                },
                ip_address=ip_address,
                user_agent=user_agent,
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return serialize_forecast_run(
        run,
        model=serialize_model_summary(model) if model is not None else None,
        point_count=point_count,
    )


def list_forecast_runs(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    model_registry_id: str | None = None,
    method_name: str | None = None,
    result_origin: str | None = None,
    status: str | None = None,
    interval_granularity: str | None = None,
    target_metric: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[ForecastRunResponse], PaginationMeta]:
    """List paginated ForecastRun records strictly scoped to organization_id."""
    norm_start, norm_end = validate_date_range(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True)
    if dataset_id is not None:
        get_org_scoped_resource(db, Dataset, dataset_id, organization_id, resource_name="Dataset", allow_archived=True)
    if model_registry_id is not None:
        resolve_model_registry_entry(db, organization_id, model_registry_id, expected_task_type="demand_forecast")

    conditions: list[Any] = [ForecastRun.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(ForecastRun.facility_id == facility_id)
    if dataset_id is not None:
        conditions.append(ForecastRun.dataset_id == dataset_id)
    if model_registry_id is not None:
        conditions.append(ForecastRun.model_registry_id == model_registry_id)
    if method_name is not None:
        conditions.append(ForecastRun.method_name == method_name)
    if result_origin is not None:
        conditions.append(ForecastRun.result_origin == result_origin)
    if status is not None:
        conditions.append(ForecastRun.status == status)
    if interval_granularity is not None:
        conditions.append(ForecastRun.interval_granularity == interval_granularity)
    if target_metric is not None:
        conditions.append(ForecastRun.target_metric == target_metric)
    if norm_start is not None:
        conditions.append(ForecastRun.created_at >= norm_start)
    if norm_end is not None:
        conditions.append(ForecastRun.created_at <= norm_end)

    total = int(db.scalar(select(func.count(ForecastRun.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(ForecastRun)
        .where(*conditions)
        .order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    model_ids = {r.model_registry_id for r in rows if r.model_registry_id is not None}
    models_map = batch_load_models(db, organization_id, model_ids)
    counts_map = _batch_point_counts(db, [r.id for r in rows])

    items = [
        serialize_forecast_run(
            r,
            model=models_map.get(r.model_registry_id) if r.model_registry_id is not None else None,
            point_count=counts_map.get(r.id, 0),
        )
        for r in rows
    ]
    return items, build_pagination_meta(page, page_size, total)


def get_forecast_run(
    db: Session,
    organization_id: str,
    run_id: str,
) -> ForecastRunResponse:
    """Retrieve a single ForecastRun scoped strictly to organization_id."""
    run = get_org_scoped_resource(db, ForecastRun, run_id, organization_id, resource_name="Forecast run")
    model_map = batch_load_models(db, organization_id, {run.model_registry_id}) if run.model_registry_id else {}
    point_count = int(
        db.scalar(select(func.count(ForecastPoint.id)).where(ForecastPoint.forecast_run_id == run.id)) or 0
    )
    return serialize_forecast_run(
        run,
        model=model_map.get(run.model_registry_id) if run.model_registry_id else None,
        point_count=point_count,
    )


def update_forecast_run(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: ForecastRunUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ForecastRunResponse:
    """Update permitted lifecycle status and evaluation summary metadata on a ForecastRun."""
    run = get_org_scoped_resource(db, ForecastRun, run_id, ctx.organization.id, resource_name="Forecast run")
    fields_set = payload.model_fields_set
    changed_fields: list[str] = []

    if "status" in fields_set and payload.status is not None and payload.status != run.status:
        validate_status_transition(run.status, payload.status)
        run.status = payload.status
        changed_fields.append("status")

    if "summary_metrics_json" in fields_set and payload.summary_metrics_json != run.summary_metrics_json:
        run.summary_metrics_json = payload.summary_metrics_json
        changed_fields.append("summary_metrics_json")

    if not changed_fields:
        return get_forecast_run(db, ctx.organization.id, run.id)

    run.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="forecast_run.updated",
            entity_type="forecast_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Forecast run lifecycle metadata updated.",
            changes_json={"updated_fields": sorted(changed_fields), "status": run.status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return get_forecast_run(db, ctx.organization.id, run.id)


def add_forecast_points(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: ForecastPointsBatchRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ForecastPointsBatchResponse:
    """Bulk persist ForecastPoint rows under an existing org-scoped ForecastRun atomically."""
    run = get_org_scoped_resource(db, ForecastRun, run_id, ctx.organization.id, resource_name="Forecast run")
    try:
        persisted_count, min_step, max_step = _persist_forecast_points_batched(
            db,
            run,
            payload.points,
            check_existing=True,
        )
        total_count = int(
            db.scalar(select(func.count(ForecastPoint.id)).where(ForecastPoint.forecast_run_id == run.id)) or 0
        )
        record_audit_event(
            db,
            action="forecast_points.persisted",
            entity_type="forecast_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Bulk forecast points persisted.",
            changes_json={
                "point_count": persisted_count,
                "total_point_count": total_count,
                "min_step_index": min_step,
                "max_step_index": max_step,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return ForecastPointsBatchResponse(
        forecast_run_id=run.id,
        persisted_count=persisted_count,
        total_point_count=total_count,
    )


def list_forecast_points(
    db: Session,
    organization_id: str,
    run_id: str,
    *,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    is_peak_risk: bool | None = None,
    page: int = 1,
    page_size: int = 100,
) -> tuple[list[ForecastPointResponse], PaginationMeta]:
    """List paginated ForecastPoint rows scoped through their parent org-owned ForecastRun."""
    norm_start, norm_end = validate_date_range(start_at, end_at)
    run = get_org_scoped_resource(db, ForecastRun, run_id, organization_id, resource_name="Forecast run")

    conditions: list[Any] = [ForecastPoint.forecast_run_id == run.id]
    if norm_start is not None:
        conditions.append(ForecastPoint.target_timestamp >= norm_start)
    if norm_end is not None:
        conditions.append(ForecastPoint.target_timestamp <= norm_end)
    if is_peak_risk is not None:
        conditions.append(ForecastPoint.is_peak_risk.is_(is_peak_risk))

    total = int(db.scalar(select(func.count(ForecastPoint.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(ForecastPoint)
        .where(*conditions)
        .order_by(ForecastPoint.step_index.asc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_forecast_point(pt) for pt in rows], build_pagination_meta(page, page_size, total)
