"""Organization-scoped AnomalyRun and AnomalyEvent persistence services (Phase 4.3.5).

Persists outputs produced by external/frontend statistical anomaly detection engines without
implementing or duplicating anomaly detection algorithms.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.analytics import AnomalyEvent, AnomalyRun
from app.models.base import utc_now
from app.models.energy import Dataset, EnergyRecord, Equipment
from app.models.identity import Facility
from app.schemas.anomaly import (
    AnomalyEventInput,
    AnomalyEventResponse,
    AnomalyEventReviewRequest,
    AnomalyEventsBatchRequest,
    AnomalyEventsBatchResponse,
    AnomalyRunCreateRequest,
    AnomalyRunResponse,
    AnomalyRunUpdateRequest,
)
from app.schemas.common import PaginationMeta
from app.schemas.forecast import MlModelSummary
from app.services.auth_service import record_audit_event
from app.services.forecast_service import (
    PERSIST_BATCH_SIZE,
    batch_load_models,
    ensure_utc,
    resolve_model_registry_entry,
    serialize_model_summary,
    validate_date_range,
    validate_facility_and_dataset,
    validate_status_transition,
)
from app.services.organization_service import build_pagination_meta


def serialize_anomaly_event(ev: AnomalyEvent) -> AnomalyEventResponse:
    return AnomalyEventResponse(
        id=ev.id,
        organization_id=ev.organization_id,
        anomaly_run_id=ev.anomaly_run_id,
        energy_record_id=ev.energy_record_id,
        equipment_id=ev.equipment_id,
        reviewed_by_user_id=ev.reviewed_by_user_id,
        detected_at=ev.detected_at,
        metric_name=ev.metric_name,
        observed_value=ev.observed_value,
        expected_value=ev.expected_value,
        deviation_score=ev.deviation_score,
        deviation_pct=ev.deviation_pct,
        severity=ev.severity,
        direction=ev.direction,
        classification=ev.classification,
        review_notes=ev.review_notes,
        reviewed_at=ev.reviewed_at,
        created_at=ev.created_at,
        updated_at=ev.updated_at,
    )


def serialize_anomaly_run(
    run: AnomalyRun,
    *,
    model: MlModelSummary | None = None,
) -> AnomalyRunResponse:
    return AnomalyRunResponse(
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
        sensitivity_threshold=run.sensitivity_threshold,
        anomaly_count=run.anomaly_count,
        parameters_json=run.parameters_json,
        summary_metrics_json=run.summary_metrics_json,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _validate_anomaly_event_refs(
    db: Session,
    organization_id: str,
    run: AnomalyRun,
    events: list[AnomalyEventInput],
) -> None:
    """Validate optional energy_record_id and equipment_id refs in bounded batches."""
    energy_ids = sorted({ev.energy_record_id for ev in events if ev.energy_record_id is not None})
    for idx in range(0, len(energy_ids), PERSIST_BATCH_SIZE):
        chunk = energy_ids[idx : idx + PERSIST_BATCH_SIZE]
        found_records = db.scalars(
            select(EnergyRecord).where(
                EnergyRecord.organization_id == organization_id,
                EnergyRecord.id.in_(chunk),
            )
        ).all()
        found_map = {r.id: r for r in found_records}
        for rec_id in chunk:
            rec = found_map.get(rec_id)
            if rec is None:
                raise PowerWiseAPIError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Referenced energy record was not found in this organization.",
                )
            if rec.dataset_id != run.dataset_id or rec.facility_id != run.facility_id:
                raise PowerWiseAPIError(
                    status_code=400,
                    code="ENERGY_RECORD_DATASET_MISMATCH",
                    message="Referenced energy record does not belong to the anomaly run's dataset and facility.",
                )

    equipment_ids = sorted({ev.equipment_id for ev in events if ev.equipment_id is not None})
    for idx in range(0, len(equipment_ids), PERSIST_BATCH_SIZE):
        chunk = equipment_ids[idx : idx + PERSIST_BATCH_SIZE]
        found_eq = db.scalars(
            select(Equipment).where(
                Equipment.organization_id == organization_id,
                Equipment.id.in_(chunk),
                Equipment.archived_at.is_(None),
            )
        ).all()
        eq_map = {e.id: e for e in found_eq}
        for eq_id in chunk:
            eq = eq_map.get(eq_id)
            if eq is None:
                raise PowerWiseAPIError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Referenced equipment was not found in this organization.",
                )
            if eq.facility_id != run.facility_id:
                raise PowerWiseAPIError(
                    status_code=400,
                    code="EQUIPMENT_FACILITY_MISMATCH",
                    message="Referenced equipment does not belong to the anomaly run's facility.",
                )


def _persist_anomaly_events_batched(
    db: Session,
    ctx: OrganizationContext,
    run: AnomalyRun,
    events: list[AnomalyEventInput],
) -> tuple[int, int]:
    """Validate and insert AnomalyEvent rows in bounded batches under the parent AnomalyRun."""
    if run.status == "failed":
        raise PowerWiseAPIError(
            status_code=409,
            code="RUN_NOT_ACCEPTING_RESULTS",
            message="Anomaly events cannot be stored under a failed anomaly run.",
        )
    _validate_anomaly_event_refs(db, ctx.organization.id, run, events)
    now = utc_now()

    for idx in range(0, len(events), PERSIST_BATCH_SIZE):
        batch_models = []
        for ev in events[idx : idx + PERSIST_BATCH_SIZE]:
            has_review = ev.classification != "Unclassified" or bool(ev.review_notes and ev.review_notes.strip())
            batch_models.append(
                AnomalyEvent(
                    organization_id=ctx.organization.id,
                    anomaly_run_id=run.id,
                    energy_record_id=ev.energy_record_id,
                    equipment_id=ev.equipment_id,
                    reviewed_by_user_id=ctx.user.id if has_review else None,
                    detected_at=ensure_utc(ev.detected_at),
                    metric_name=ev.metric_name,
                    observed_value=ev.observed_value,
                    expected_value=ev.expected_value,
                    deviation_score=ev.deviation_score,
                    deviation_pct=ev.deviation_pct,
                    severity=ev.severity,
                    direction=ev.direction,
                    classification=ev.classification,
                    review_notes=ev.review_notes,
                    reviewed_at=now if has_review else None,
                )
            )
        db.add_all(batch_models)
        db.flush()

    total_count = int(
        db.scalar(select(func.count(AnomalyEvent.id)).where(AnomalyEvent.anomaly_run_id == run.id)) or 0
    )
    run.anomaly_count = total_count
    run.updated_at = now
    return len(events), total_count


def create_anomaly_run(
    db: Session,
    ctx: OrganizationContext,
    payload: AnomalyRunCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AnomalyRunResponse:
    """Create an AnomalyRun and optional inline AnomalyEvent batch atomically."""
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
        expected_task_type="anomaly_detection",
    )

    run = AnomalyRun(
        organization_id=ctx.organization.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        model_registry_id=model.id if model is not None else None,
        created_by_user_id=ctx.user.id,
        method_name=payload.method_name,
        result_origin=payload.result_origin,
        status=payload.status,
        sensitivity_threshold=payload.sensitivity_threshold,
        anomaly_count=0,
        parameters_json=payload.parameters_json,
        summary_metrics_json=payload.summary_metrics_json,
    )
    persisted_count = 0
    try:
        db.add(run)
        db.flush()

        if payload.events:
            persisted_count, total_count = _persist_anomaly_events_batched(db, ctx, run, payload.events)
            run.anomaly_count = total_count
        elif payload.anomaly_count is not None:
            run.anomaly_count = payload.anomaly_count

        record_audit_event(
            db,
            action="anomaly_run.created",
            entity_type="anomaly_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            summary="Anomaly detection run metadata persisted.",
            changes_json={
                "dataset_id": dataset.id,
                "method_name": run.method_name,
                "result_origin": run.result_origin,
                "status": run.status,
                "model_registry_id": run.model_registry_id,
                "anomaly_count": run.anomaly_count,
                "inline_event_count": persisted_count,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        if persisted_count > 0:
            record_audit_event(
                db,
                action="anomaly_events.persisted",
                entity_type="anomaly_run",
                entity_id=run.id,
                actor_user_id=ctx.user.id,
                organization_id=ctx.organization.id,
                facility_id=facility.id,
                summary="Anomaly events persisted with run creation.",
                changes_json={
                    "persisted_count": persisted_count,
                    "total_anomaly_count": run.anomaly_count,
                },
                ip_address=ip_address,
                user_agent=user_agent,
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return serialize_anomaly_run(
        run,
        model=serialize_model_summary(model) if model is not None else None,
    )


def list_anomaly_runs(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    model_registry_id: str | None = None,
    method_name: str | None = None,
    result_origin: str | None = None,
    status: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[AnomalyRunResponse], PaginationMeta]:
    """List paginated AnomalyRun records strictly scoped to organization_id."""
    norm_start, norm_end = validate_date_range(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True)
    if dataset_id is not None:
        get_org_scoped_resource(db, Dataset, dataset_id, organization_id, resource_name="Dataset", allow_archived=True)
    if model_registry_id is not None:
        resolve_model_registry_entry(db, organization_id, model_registry_id, expected_task_type="anomaly_detection")

    conditions: list[Any] = [AnomalyRun.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(AnomalyRun.facility_id == facility_id)
    if dataset_id is not None:
        conditions.append(AnomalyRun.dataset_id == dataset_id)
    if model_registry_id is not None:
        conditions.append(AnomalyRun.model_registry_id == model_registry_id)
    if method_name is not None:
        conditions.append(AnomalyRun.method_name == method_name)
    if result_origin is not None:
        conditions.append(AnomalyRun.result_origin == result_origin)
    if status is not None:
        conditions.append(AnomalyRun.status == status)
    if norm_start is not None:
        conditions.append(AnomalyRun.created_at >= norm_start)
    if norm_end is not None:
        conditions.append(AnomalyRun.created_at <= norm_end)

    total = int(db.scalar(select(func.count(AnomalyRun.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(AnomalyRun)
        .where(*conditions)
        .order_by(AnomalyRun.created_at.desc(), AnomalyRun.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    model_ids = {r.model_registry_id for r in rows if r.model_registry_id is not None}
    models_map = batch_load_models(db, organization_id, model_ids)
    items = [
        serialize_anomaly_run(
            r,
            model=models_map.get(r.model_registry_id) if r.model_registry_id is not None else None,
        )
        for r in rows
    ]
    return items, build_pagination_meta(page, page_size, total)


def get_anomaly_run(
    db: Session,
    organization_id: str,
    run_id: str,
) -> AnomalyRunResponse:
    """Retrieve a single AnomalyRun strictly scoped to organization_id."""
    run = get_org_scoped_resource(db, AnomalyRun, run_id, organization_id, resource_name="Anomaly run")
    model_map = batch_load_models(db, organization_id, {run.model_registry_id}) if run.model_registry_id else {}
    return serialize_anomaly_run(
        run,
        model=model_map.get(run.model_registry_id) if run.model_registry_id else None,
    )


def update_anomaly_run(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: AnomalyRunUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AnomalyRunResponse:
    """Update permitted lifecycle status and summary metadata on an AnomalyRun."""
    run = get_org_scoped_resource(db, AnomalyRun, run_id, ctx.organization.id, resource_name="Anomaly run")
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
        return get_anomaly_run(db, ctx.organization.id, run.id)

    run.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="anomaly_run.updated",
            entity_type="anomaly_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Anomaly run lifecycle metadata updated.",
            changes_json={"updated_fields": sorted(changed_fields), "status": run.status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return get_anomaly_run(db, ctx.organization.id, run.id)


def add_anomaly_events(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: AnomalyEventsBatchRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AnomalyEventsBatchResponse:
    """Bulk persist AnomalyEvent rows under an existing org-scoped AnomalyRun atomically."""
    run = get_org_scoped_resource(db, AnomalyRun, run_id, ctx.organization.id, resource_name="Anomaly run")
    try:
        persisted_count, total_count = _persist_anomaly_events_batched(db, ctx, run, payload.events)
        record_audit_event(
            db,
            action="anomaly_events.persisted",
            entity_type="anomaly_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Bulk anomaly events persisted.",
            changes_json={
                "persisted_count": persisted_count,
                "total_anomaly_count": total_count,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return AnomalyEventsBatchResponse(
        anomaly_run_id=run.id,
        persisted_count=persisted_count,
        anomaly_count=total_count,
    )


def list_anomaly_events(
    db: Session,
    organization_id: str,
    *,
    anomaly_run_id: str | None = None,
    dataset_id: str | None = None,
    facility_id: str | None = None,
    equipment_id: str | None = None,
    severity: str | None = None,
    direction: str | None = None,
    classification: str | None = None,
    run_status: str | None = None,
    reviewed: bool | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[AnomalyEventResponse], PaginationMeta]:
    """List paginated AnomalyEvent records scoped to organization_id with parent-run filters."""
    norm_start, norm_end = validate_date_range(start_at, end_at)
    if anomaly_run_id is not None:
        get_org_scoped_resource(db, AnomalyRun, anomaly_run_id, organization_id, resource_name="Anomaly run")
    if facility_id is not None:
        get_org_scoped_resource(db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True)
    if dataset_id is not None:
        get_org_scoped_resource(db, Dataset, dataset_id, organization_id, resource_name="Dataset", allow_archived=True)
    if equipment_id is not None:
        get_org_scoped_resource(db, Equipment, equipment_id, organization_id, resource_name="Equipment", allow_archived=True)

    needs_run_join = any(v is not None for v in (dataset_id, facility_id, run_status))
    conditions: list[Any] = [AnomalyEvent.organization_id == organization_id]
    if anomaly_run_id is not None:
        conditions.append(AnomalyEvent.anomaly_run_id == anomaly_run_id)
    if equipment_id is not None:
        conditions.append(AnomalyEvent.equipment_id == equipment_id)
    if severity is not None:
        conditions.append(AnomalyEvent.severity == severity)
    if direction is not None:
        conditions.append(AnomalyEvent.direction == direction)
    if classification is not None:
        conditions.append(AnomalyEvent.classification == classification)
    if reviewed is True:
        conditions.append(AnomalyEvent.reviewed_at.is_not(None))
    elif reviewed is False:
        conditions.append(AnomalyEvent.reviewed_at.is_(None))
    if norm_start is not None:
        conditions.append(AnomalyEvent.detected_at >= norm_start)
    if norm_end is not None:
        conditions.append(AnomalyEvent.detected_at <= norm_end)

    count_stmt = select(func.count(AnomalyEvent.id))
    data_stmt = select(AnomalyEvent)
    if needs_run_join:
        count_stmt = count_stmt.join(AnomalyRun, AnomalyRun.id == AnomalyEvent.anomaly_run_id)
        data_stmt = data_stmt.join(AnomalyRun, AnomalyRun.id == AnomalyEvent.anomaly_run_id)
        conditions.append(AnomalyRun.organization_id == organization_id)
        if dataset_id is not None:
            conditions.append(AnomalyRun.dataset_id == dataset_id)
        if facility_id is not None:
            conditions.append(AnomalyRun.facility_id == facility_id)
        if run_status is not None:
            conditions.append(AnomalyRun.status == run_status)

    total = int(db.scalar(count_stmt.where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        data_stmt.where(*conditions)
        .order_by(AnomalyEvent.detected_at.desc(), AnomalyEvent.id.asc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_anomaly_event(ev) for ev in rows], build_pagination_meta(page, page_size, total)


def get_anomaly_event(
    db: Session,
    organization_id: str,
    event_id: str,
) -> AnomalyEventResponse:
    """Retrieve a single AnomalyEvent strictly scoped to organization_id."""
    ev = get_org_scoped_resource(db, AnomalyEvent, event_id, organization_id, resource_name="Anomaly event")
    return serialize_anomaly_event(ev)


def review_anomaly_event(
    db: Session,
    ctx: OrganizationContext,
    event_id: str,
    payload: AnomalyEventReviewRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AnomalyEventResponse:
    """Update operator review classification/notes without mutating detection measurements."""
    ev = get_org_scoped_resource(db, AnomalyEvent, event_id, ctx.organization.id, resource_name="Anomaly event")
    parent_run = get_org_scoped_resource(
        db,
        AnomalyRun,
        ev.anomaly_run_id,
        ctx.organization.id,
        resource_name="Anomaly run",
    )
    fields_set = payload.model_fields_set
    changed_fields: list[str] = []

    if "classification" in fields_set and payload.classification is not None and payload.classification != ev.classification:
        ev.classification = payload.classification
        changed_fields.append("classification")

    if "review_notes" in fields_set and payload.review_notes != ev.review_notes:
        ev.review_notes = payload.review_notes
        changed_fields.append("review_notes")

    if not changed_fields:
        return serialize_anomaly_event(ev)

    now = utc_now()
    ev.reviewed_by_user_id = ctx.user.id
    ev.reviewed_at = now
    ev.updated_at = now

    try:
        record_audit_event(
            db,
            action="anomaly_event.reviewed",
            entity_type="anomaly_event",
            entity_id=ev.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=parent_run.facility_id,
            summary="Anomaly event review metadata updated.",
            changes_json={
                "anomaly_run_id": ev.anomaly_run_id,
                "classification": ev.classification,
                "updated_fields": sorted(changed_fields),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return serialize_anomaly_event(ev)
