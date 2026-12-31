"""Organization-scoped grid disruption, investigation, and backup energy services (Phase 4.3.4).

Reuses Phase 4.2 GridDisruptionEvent, DisruptionInvestigation, and BackupEnergyLog models,
Phase 4.3.1 tenant isolation, and append-only AuditLog entries. Preserves historical records
and validates every cross-table foreign key against the active organization.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dependencies import (
    OrganizationContext,
    get_org_scoped_resource,
)
from app.core.errors import PowerWiseAPIError
from app.models.base import utc_now
from app.models.disruption import BackupEnergyLog, DisruptionInvestigation, GridDisruptionEvent
from app.models.energy import Dataset, EnergyRecord, EnergySource
from app.models.identity import Facility, OrganizationMembership
from app.schemas.common import PaginationMeta
from app.schemas.disruption import (
    BackupEnergyLogCreateRequest,
    BackupEnergyLogResponse,
    BackupEnergyLogUpdateRequest,
    DisruptionInvestigationCreateRequest,
    DisruptionInvestigationResponse,
    DisruptionInvestigationUpdateRequest,
    GridDisruptionCreateRequest,
    GridDisruptionResponse,
    GridDisruptionUpdateRequest,
)
from app.services.auth_service import record_audit_event
from app.services.organization_service import build_pagination_meta

_QUANT_4 = Decimal("0.0001")
_MAX_COST_14_4 = Decimal("9999999999.9999")


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_window(start_at: datetime, end_at: datetime | None, *, code: str = "INVALID_TIME_WINDOW") -> None:
    if end_at is not None and _ensure_utc(end_at) < _ensure_utc(start_at):
        raise PowerWiseAPIError(
            status_code=400,
            code=code,
            message="ended_at must be greater than or equal to started_at.",
        )


def _validate_date_filter(start_at: datetime | None, end_at: datetime | None) -> tuple[datetime | None, datetime | None]:
    norm_start = _ensure_utc(start_at) if start_at is not None else None
    norm_end = _ensure_utc(end_at) if end_at is not None else None
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message="end_at must be greater than or equal to start_at.",
        )
    return norm_start, norm_end


def _assert_active_org_member(db: Session, organization_id: str, user_id: str) -> None:
    membership = db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == "active",
        )
    )
    if membership is None:
        raise PowerWiseAPIError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Assigned user was not found as an active member of this organization.",
        )


def _assert_energy_record_in_org(db: Session, organization_id: str, record_id: str | None) -> EnergyRecord | None:
    if record_id is None:
        return None
    return get_org_scoped_resource(db, EnergyRecord, record_id, organization_id, resource_name="Energy record")


def _assert_facility_match(
    facility_id: str,
    entity: Any | None,
    *,
    code: str,
    message: str,
) -> None:
    if entity is not None and getattr(entity, "facility_id", None) != facility_id:
        raise PowerWiseAPIError(status_code=400, code=code, message=message)


def _validate_disruption_link_refs(
    db: Session,
    organization_id: str,
    facility_id: str,
    *,
    dataset_id: str | None = None,
    energy_record_id: str | None = None,
    energy_source_id: str | None = None,
    disruption_event_id: str | None = None,
    effective_dataset_id: str | None = None,
) -> None:
    """Validate optional linked refs belong to the same organization and facility."""
    ds = (
        get_org_scoped_resource(db, Dataset, dataset_id, organization_id, resource_name="Dataset")
        if dataset_id is not None
        else None
    )
    _assert_facility_match(
        facility_id,
        ds,
        code="FACILITY_DATASET_MISMATCH",
        message="The specified dataset does not belong to the specified facility.",
    )
    rec = _assert_energy_record_in_org(db, organization_id, energy_record_id)
    _assert_facility_match(
        facility_id,
        rec,
        code="FACILITY_ENERGY_RECORD_MISMATCH",
        message="The specified energy record does not belong to the specified facility.",
    )
    target_ds_id = dataset_id if dataset_id is not None else effective_dataset_id
    if rec is not None and target_ds_id is not None and rec.dataset_id != target_ds_id:
        raise PowerWiseAPIError(
            status_code=400,
            code="ENERGY_RECORD_DATASET_MISMATCH",
            message="The specified energy record does not belong to the specified dataset.",
        )
    if energy_source_id is not None:
        src = get_org_scoped_resource(db, EnergySource, energy_source_id, organization_id, resource_name="Energy source")
        _assert_facility_match(
            facility_id,
            src,
            code="FACILITY_ENERGY_SOURCE_MISMATCH",
            message="The specified energy source does not belong to the specified facility.",
        )
    if disruption_event_id is not None:
        ev = get_org_scoped_resource(
            db, GridDisruptionEvent, disruption_event_id, organization_id, resource_name="Grid disruption event"
        )
        _assert_facility_match(
            facility_id,
            ev,
            code="FACILITY_DISRUPTION_MISMATCH",
            message="The specified disruption event does not belong to the specified facility.",
        )


def _has_recorded_findings(root_cause: str | None, findings_summary: str | None) -> bool:
    return bool((root_cause and root_cause.strip()) or (findings_summary and findings_summary.strip()))


def _resolve_backup_cost_and_origin(
    *,
    energy_kwh: Decimal,
    unit_cost: Decimal | None,
    explicit_total_cost: Decimal | None,
    data_origin: str,
) -> tuple[Decimal | None, str]:
    if explicit_total_cost is not None:
        return explicit_total_cost, ("estimated" if data_origin == "estimated" else "manual_entry")
    if unit_cost is not None:
        computed = (energy_kwh * unit_cost).quantize(_QUANT_4, rounding=ROUND_HALF_UP)
        if computed <= _MAX_COST_14_4:
            return computed, "computed_from_tariff"
    return None, "missing"


def serialize_disruption(event: GridDisruptionEvent) -> GridDisruptionResponse:
    return GridDisruptionResponse(
        id=event.id,
        organization_id=event.organization_id,
        facility_id=event.facility_id,
        source_dataset_id=event.source_dataset_id,
        source_energy_record_id=event.source_energy_record_id,
        created_by_user_id=event.created_by_user_id,
        event_type=event.event_type,
        severity=event.severity,
        title=event.title,
        description=event.description,
        started_at=event.started_at,
        ended_at=event.ended_at,
        duration_minutes=event.duration_minutes,
        utility_notice_ref=event.utility_notice_ref,
        affected_area=event.affected_area,
        data_origin=event.data_origin,
        archived_at=event.archived_at,
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


def serialize_investigation(inv: DisruptionInvestigation) -> DisruptionInvestigationResponse:
    return DisruptionInvestigationResponse(
        id=inv.id,
        organization_id=inv.organization_id,
        facility_id=inv.facility_id,
        disruption_event_id=inv.disruption_event_id,
        assigned_to_user_id=inv.assigned_to_user_id,
        status=inv.status,
        root_cause=inv.root_cause,
        findings_summary=inv.findings_summary,
        corrective_actions=inv.corrective_actions,
        preventive_recommendations=inv.preventive_recommendations,
        resolved_at=inv.resolved_at,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
    )


def serialize_backup_log(log: BackupEnergyLog) -> BackupEnergyLogResponse:
    return BackupEnergyLogResponse(
        id=log.id,
        organization_id=log.organization_id,
        facility_id=log.facility_id,
        energy_source_id=log.energy_source_id,
        disruption_event_id=log.disruption_event_id,
        source_dataset_id=log.source_dataset_id,
        source_energy_record_id=log.source_energy_record_id,
        recorded_by_user_id=log.recorded_by_user_id,
        started_at=log.started_at,
        ended_at=log.ended_at,
        energy_kwh=log.energy_kwh,
        fuel_type=log.fuel_type,
        fuel_liters=log.fuel_liters,
        currency_code=log.currency_code,
        unit_cost=log.unit_cost,
        total_cost=log.total_cost,
        cost_origin=log.cost_origin,
        data_origin=log.data_origin,
        notes=log.notes,
        created_at=log.created_at,
        updated_at=log.updated_at,
    )


# ---------------------------------------------------------------------------
# GridDisruptionEvent services
# ---------------------------------------------------------------------------


def create_disruption_event(
    db: Session,
    ctx: OrganizationContext,
    payload: GridDisruptionCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> GridDisruptionResponse:
    facility = get_org_scoped_resource(
        db,
        Facility,
        payload.facility_id,
        ctx.organization.id,
        resource_name="Facility",
        allow_archived=False,
    )
    _validate_disruption_link_refs(
        db,
        ctx.organization.id,
        facility.id,
        dataset_id=payload.source_dataset_id,
        energy_record_id=payload.source_energy_record_id,
    )

    started_at = _ensure_utc(payload.started_at)
    ended_at = _ensure_utc(payload.ended_at) if payload.ended_at is not None else None
    _validate_window(started_at, ended_at)

    event = GridDisruptionEvent(
        organization_id=ctx.organization.id,
        facility_id=facility.id,
        source_dataset_id=payload.source_dataset_id,
        source_energy_record_id=payload.source_energy_record_id,
        created_by_user_id=ctx.user.id,
        event_type=payload.event_type,
        severity=payload.severity,
        title=payload.title.strip(),
        description=payload.description,
        started_at=started_at,
        ended_at=ended_at,
        duration_minutes=payload.duration_minutes,
        utility_notice_ref=payload.utility_notice_ref,
        affected_area=payload.affected_area,
        data_origin=payload.data_origin,
    )
    try:
        db.add(event)
        db.flush()
        record_audit_event(
            db,
            action="disruption_event.created",
            entity_type="grid_disruption_event",
            entity_id=event.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            summary="Grid disruption event recorded.",
            changes_json={"event_type": event.event_type, "severity": event.severity},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_disruption(event)


def list_disruption_events(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    event_type: str | None = None,
    severity: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    include_archived: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[GridDisruptionResponse], PaginationMeta]:
    norm_start, norm_end = _validate_date_filter(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True)

    conditions: list[Any] = [GridDisruptionEvent.organization_id == organization_id]
    if not include_archived:
        conditions.append(GridDisruptionEvent.archived_at.is_(None))
    if facility_id is not None:
        conditions.append(GridDisruptionEvent.facility_id == facility_id)
    if event_type is not None:
        conditions.append(GridDisruptionEvent.event_type == event_type)
    if severity is not None:
        conditions.append(GridDisruptionEvent.severity == severity)
    if norm_start is not None:
        conditions.append(GridDisruptionEvent.started_at >= norm_start)
    if norm_end is not None:
        conditions.append(GridDisruptionEvent.started_at <= norm_end)

    total = int(db.scalar(select(func.count(GridDisruptionEvent.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(GridDisruptionEvent)
        .where(*conditions)
        .order_by(GridDisruptionEvent.started_at.desc(), GridDisruptionEvent.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_disruption(e) for e in rows], build_pagination_meta(page, page_size, total)


def get_disruption_event(
    db: Session,
    organization_id: str,
    event_id: str,
    *,
    include_archived: bool = False,
) -> GridDisruptionResponse:
    event = get_org_scoped_resource(
        db,
        GridDisruptionEvent,
        event_id,
        organization_id,
        resource_name="Grid disruption event",
        allow_archived=include_archived,
    )
    return serialize_disruption(event)


def update_disruption_event(
    db: Session,
    ctx: OrganizationContext,
    event_id: str,
    payload: GridDisruptionUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> GridDisruptionResponse:
    event = get_org_scoped_resource(
        db,
        GridDisruptionEvent,
        event_id,
        ctx.organization.id,
        resource_name="Grid disruption event",
        allow_archived=False,
    )
    fields_set = payload.model_fields_set
    effective_ds_id = payload.source_dataset_id if "source_dataset_id" in fields_set else event.source_dataset_id
    effective_rec_id = (
        payload.source_energy_record_id
        if "source_energy_record_id" in fields_set
        else event.source_energy_record_id
    )
    _validate_disruption_link_refs(
        db,
        ctx.organization.id,
        event.facility_id,
        dataset_id=payload.source_dataset_id if "source_dataset_id" in fields_set else None,
        energy_record_id=payload.source_energy_record_id if "source_energy_record_id" in fields_set else None,
        effective_dataset_id=effective_ds_id,
    )
    if (
        "source_dataset_id" in fields_set
        and "source_energy_record_id" not in fields_set
        and effective_ds_id is not None
        and effective_rec_id is not None
    ):
        existing_rec = _assert_energy_record_in_org(db, ctx.organization.id, effective_rec_id)
        if existing_rec is not None and existing_rec.dataset_id != effective_ds_id:
            raise PowerWiseAPIError(
                status_code=400,
                code="ENERGY_RECORD_DATASET_MISMATCH",
                message="The linked energy record does not belong to the specified dataset.",
            )

    new_started = _ensure_utc(payload.started_at) if ("started_at" in fields_set and payload.started_at is not None) else event.started_at
    new_ended = _ensure_utc(payload.ended_at) if ("ended_at" in fields_set and payload.ended_at is not None) else (
        None if ("ended_at" in fields_set and payload.ended_at is None) else event.ended_at
    )
    _validate_window(new_started, new_ended)

    changed_fields: list[str] = []
    for field_name in sorted(fields_set):
        val = getattr(payload, field_name)
        if field_name == "title" and val is not None:
            val = val.strip()
        if field_name in ("started_at", "ended_at") and val is not None:
            val = _ensure_utc(val)
        if getattr(event, field_name) != val:
            setattr(event, field_name, val)
            changed_fields.append(field_name)

    if not changed_fields:
        return serialize_disruption(event)

    event.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="disruption_event.updated",
            entity_type="grid_disruption_event",
            entity_id=event.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=event.facility_id,
            summary="Grid disruption event updated.",
            changes_json={"updated_fields": changed_fields},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_disruption(event)


def archive_disruption_event(
    db: Session,
    ctx: OrganizationContext,
    event_id: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> GridDisruptionResponse:
    event = get_org_scoped_resource(
        db,
        GridDisruptionEvent,
        event_id,
        ctx.organization.id,
        resource_name="Grid disruption event",
        allow_archived=True,
    )
    if event.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="DISRUPTION_ALREADY_ARCHIVED",
            message="This grid disruption event is already archived.",
        )

    now = utc_now()
    event.archived_at = now
    event.updated_at = now
    try:
        record_audit_event(
            db,
            action="disruption_event.archived",
            entity_type="grid_disruption_event",
            entity_id=event.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=event.facility_id,
            summary="Grid disruption event soft-archived; linked investigations and backup logs preserved.",
            changes_json={"archived_at": now.isoformat()},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_disruption(event)


# ---------------------------------------------------------------------------
# DisruptionInvestigation services
# ---------------------------------------------------------------------------


def create_disruption_investigation(
    db: Session,
    ctx: OrganizationContext,
    event_id: str,
    payload: DisruptionInvestigationCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> DisruptionInvestigationResponse:
    event = get_org_scoped_resource(
        db,
        GridDisruptionEvent,
        event_id,
        ctx.organization.id,
        resource_name="Grid disruption event",
        allow_archived=False,
    )
    if payload.assigned_to_user_id is not None:
        _assert_active_org_member(db, ctx.organization.id, payload.assigned_to_user_id)

    if payload.status in ("resolved", "closed") and not _has_recorded_findings(payload.root_cause, payload.findings_summary):
        raise PowerWiseAPIError(
            status_code=400,
            code="INVESTIGATION_FINDINGS_REQUIRED",
            message="Record root_cause or findings_summary before marking an investigation resolved or closed.",
        )

    resolved_at = _ensure_utc(payload.resolved_at) if payload.resolved_at is not None else (
        utc_now() if payload.status in ("resolved", "closed") else None
    )
    inv = DisruptionInvestigation(
        organization_id=ctx.organization.id,
        facility_id=event.facility_id,
        disruption_event_id=event.id,
        assigned_to_user_id=payload.assigned_to_user_id,
        status=payload.status,
        root_cause=payload.root_cause,
        findings_summary=payload.findings_summary,
        corrective_actions=payload.corrective_actions,
        preventive_recommendations=payload.preventive_recommendations,
        resolved_at=resolved_at,
    )
    try:
        db.add(inv)
        db.flush()
        record_audit_event(
            db,
            action="disruption_investigation.created",
            entity_type="disruption_investigation",
            entity_id=inv.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=event.facility_id,
            summary="Disruption investigation created.",
            changes_json={"disruption_event_id": event.id, "status": inv.status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_investigation(inv)


def list_disruption_investigations(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    disruption_event_id: str | None = None,
    status: str | None = None,
    assigned_to_user_id: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[DisruptionInvestigationResponse], PaginationMeta]:
    if facility_id is not None:
        get_org_scoped_resource(db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True)
    if disruption_event_id is not None:
        get_org_scoped_resource(
            db,
            GridDisruptionEvent,
            disruption_event_id,
            organization_id,
            resource_name="Grid disruption event",
            allow_archived=True,
        )

    conditions: list[Any] = [DisruptionInvestigation.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(DisruptionInvestigation.facility_id == facility_id)
    if disruption_event_id is not None:
        conditions.append(DisruptionInvestigation.disruption_event_id == disruption_event_id)
    if status is not None:
        conditions.append(DisruptionInvestigation.status == status)
    if assigned_to_user_id is not None:
        conditions.append(DisruptionInvestigation.assigned_to_user_id == assigned_to_user_id)

    total = int(db.scalar(select(func.count(DisruptionInvestigation.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(DisruptionInvestigation)
        .where(*conditions)
        .order_by(DisruptionInvestigation.created_at.desc(), DisruptionInvestigation.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_investigation(i) for i in rows], build_pagination_meta(page, page_size, total)


def get_disruption_investigation(
    db: Session,
    organization_id: str,
    investigation_id: str,
) -> DisruptionInvestigationResponse:
    inv = get_org_scoped_resource(
        db,
        DisruptionInvestigation,
        investigation_id,
        organization_id,
        resource_name="Disruption investigation",
    )
    return serialize_investigation(inv)


def update_disruption_investigation(
    db: Session,
    ctx: OrganizationContext,
    investigation_id: str,
    payload: DisruptionInvestigationUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> DisruptionInvestigationResponse:
    inv = get_org_scoped_resource(
        db,
        DisruptionInvestigation,
        investigation_id,
        ctx.organization.id,
        resource_name="Disruption investigation",
    )
    fields_set = payload.model_fields_set
    if "assigned_to_user_id" in fields_set and payload.assigned_to_user_id is not None:
        _assert_active_org_member(db, ctx.organization.id, payload.assigned_to_user_id)

    target_status = payload.status if ("status" in fields_set and payload.status is not None) else inv.status
    target_root_cause = payload.root_cause if "root_cause" in fields_set else inv.root_cause
    target_findings = payload.findings_summary if "findings_summary" in fields_set else inv.findings_summary
    if target_status in ("resolved", "closed") and not _has_recorded_findings(target_root_cause, target_findings):
        raise PowerWiseAPIError(
            status_code=400,
            code="INVESTIGATION_FINDINGS_REQUIRED",
            message="Record root_cause or findings_summary before marking an investigation resolved or closed.",
        )

    changed_fields: list[str] = []
    for field_name in sorted(fields_set):
        val = getattr(payload, field_name)
        if field_name == "resolved_at" and val is not None:
            val = _ensure_utc(val)
        if getattr(inv, field_name) != val:
            setattr(inv, field_name, val)
            changed_fields.append(field_name)

    if target_status in ("resolved", "closed") and inv.resolved_at is None:
        inv.resolved_at = utc_now()
        if "resolved_at" not in changed_fields:
            changed_fields.append("resolved_at")

    if not changed_fields:
        return serialize_investigation(inv)

    inv.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="disruption_investigation.updated",
            entity_type="disruption_investigation",
            entity_id=inv.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=inv.facility_id,
            summary="Disruption investigation updated.",
            changes_json={"updated_fields": changed_fields, "status": inv.status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_investigation(inv)


# ---------------------------------------------------------------------------
# BackupEnergyLog services
# ---------------------------------------------------------------------------


def create_backup_energy_log(
    db: Session,
    ctx: OrganizationContext,
    payload: BackupEnergyLogCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> BackupEnergyLogResponse:
    facility = get_org_scoped_resource(
        db,
        Facility,
        payload.facility_id,
        ctx.organization.id,
        resource_name="Facility",
        allow_archived=False,
    )
    _validate_disruption_link_refs(
        db,
        ctx.organization.id,
        facility.id,
        dataset_id=payload.source_dataset_id,
        energy_record_id=payload.source_energy_record_id,
        energy_source_id=payload.energy_source_id,
        disruption_event_id=payload.disruption_event_id,
    )

    started_at = _ensure_utc(payload.started_at)
    ended_at = _ensure_utc(payload.ended_at) if payload.ended_at is not None else None
    _validate_window(started_at, ended_at)

    total_cost, cost_origin = _resolve_backup_cost_and_origin(
        energy_kwh=payload.energy_kwh,
        unit_cost=payload.unit_cost,
        explicit_total_cost=payload.total_cost,
        data_origin=payload.data_origin,
    )

    log = BackupEnergyLog(
        organization_id=ctx.organization.id,
        facility_id=facility.id,
        energy_source_id=payload.energy_source_id,
        disruption_event_id=payload.disruption_event_id,
        source_dataset_id=payload.source_dataset_id,
        source_energy_record_id=payload.source_energy_record_id,
        recorded_by_user_id=ctx.user.id,
        started_at=started_at,
        ended_at=ended_at,
        energy_kwh=payload.energy_kwh,
        fuel_type=payload.fuel_type,
        fuel_liters=payload.fuel_liters,
        currency_code=payload.currency_code.upper(),
        unit_cost=payload.unit_cost,
        total_cost=total_cost,
        cost_origin=cost_origin,
        data_origin=payload.data_origin,
        notes=payload.notes,
    )
    try:
        db.add(log)
        db.flush()
        record_audit_event(
            db,
            action="backup_energy_log.created",
            entity_type="backup_energy_log",
            entity_id=log.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            summary="Backup energy log recorded.",
            changes_json={
                "disruption_event_id": log.disruption_event_id,
                "cost_origin": log.cost_origin,
                "data_origin": log.data_origin,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_backup_log(log)


def list_backup_energy_logs(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    energy_source_id: str | None = None,
    disruption_event_id: str | None = None,
    cost_origin: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[BackupEnergyLogResponse], PaginationMeta]:
    norm_start, norm_end = _validate_date_filter(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True)
    if disruption_event_id is not None:
        get_org_scoped_resource(
            db,
            GridDisruptionEvent,
            disruption_event_id,
            organization_id,
            resource_name="Grid disruption event",
            allow_archived=True,
        )
    assert_same_organization_refs(db, organization_id, energy_source_id=energy_source_id)
    conditions: list[Any] = [BackupEnergyLog.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(BackupEnergyLog.facility_id == facility_id)
    if energy_source_id is not None:
        conditions.append(BackupEnergyLog.energy_source_id == energy_source_id)
    if disruption_event_id is not None:
        conditions.append(BackupEnergyLog.disruption_event_id == disruption_event_id)
    if cost_origin is not None:
        conditions.append(BackupEnergyLog.cost_origin == cost_origin)
    if norm_start is not None:
        conditions.append(BackupEnergyLog.started_at >= norm_start)
    if norm_end is not None:
        conditions.append(BackupEnergyLog.started_at <= norm_end)

    total = int(db.scalar(select(func.count(BackupEnergyLog.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(BackupEnergyLog)
        .where(*conditions)
        .order_by(BackupEnergyLog.started_at.desc(), BackupEnergyLog.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_backup_log(b) for b in rows], build_pagination_meta(page, page_size, total)


def get_backup_energy_log(
    db: Session,
    organization_id: str,
    log_id: str,
) -> BackupEnergyLogResponse:
    log = get_org_scoped_resource(db, BackupEnergyLog, log_id, organization_id, resource_name="Backup energy log")
    return serialize_backup_log(log)


def update_backup_energy_log(
    db: Session,
    ctx: OrganizationContext,
    log_id: str,
    payload: BackupEnergyLogUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> BackupEnergyLogResponse:
    log = get_org_scoped_resource(db, BackupEnergyLog, log_id, ctx.organization.id, resource_name="Backup energy log")
    if log.data_origin == "observed_upload":
        raise PowerWiseAPIError(
            status_code=409,
            code="IMMUTABLE_IMPORTED_RECORD",
            message="Imported backup energy records cannot be modified directly.",
        )

    fields_set = payload.model_fields_set
    effective_ds_id = payload.source_dataset_id if "source_dataset_id" in fields_set else log.source_dataset_id
    effective_rec_id = (
        payload.source_energy_record_id
        if "source_energy_record_id" in fields_set
        else log.source_energy_record_id
    )
    _validate_disruption_link_refs(
        db,
        ctx.organization.id,
        log.facility_id,
        dataset_id=payload.source_dataset_id if "source_dataset_id" in fields_set else None,
        energy_record_id=payload.source_energy_record_id if "source_energy_record_id" in fields_set else None,
        energy_source_id=payload.energy_source_id if "energy_source_id" in fields_set else None,
        disruption_event_id=payload.disruption_event_id if "disruption_event_id" in fields_set else None,
        effective_dataset_id=effective_ds_id,
    )
    if (
        "source_dataset_id" in fields_set
        and "source_energy_record_id" not in fields_set
        and effective_ds_id is not None
        and effective_rec_id is not None
    ):
        existing_rec = _assert_energy_record_in_org(db, ctx.organization.id, effective_rec_id)
        if existing_rec is not None and existing_rec.dataset_id != effective_ds_id:
            raise PowerWiseAPIError(
                status_code=400,
                code="ENERGY_RECORD_DATASET_MISMATCH",
                message="The linked energy record does not belong to the specified dataset.",
            )

    new_started = _ensure_utc(payload.started_at) if ("started_at" in fields_set and payload.started_at is not None) else log.started_at
    new_ended = _ensure_utc(payload.ended_at) if ("ended_at" in fields_set and payload.ended_at is not None) else (
        None if ("ended_at" in fields_set and payload.ended_at is None) else log.ended_at
    )
    _validate_window(new_started, new_ended)

    changed_fields: list[str] = []
    for field_name in sorted(fields_set):
        val = getattr(payload, field_name)
        if field_name in ("started_at", "ended_at") and val is not None:
            val = _ensure_utc(val)
        if field_name == "currency_code" and val is not None:
            val = val.upper()
        if getattr(log, field_name) != val:
            setattr(log, field_name, val)
            changed_fields.append(field_name)

    if not changed_fields:
        return serialize_backup_log(log)

    if any(f in fields_set for f in ("total_cost", "energy_kwh", "unit_cost")):
        explicit_total = payload.total_cost if "total_cost" in fields_set else (
            log.total_cost if log.cost_origin in ("manual_entry", "estimated", "observed_upload") else None
        )
        new_cost, new_origin = _resolve_backup_cost_and_origin(
            energy_kwh=log.energy_kwh,
            unit_cost=log.unit_cost,
            explicit_total_cost=explicit_total,
            data_origin=log.data_origin,
        )
        log.total_cost = new_cost
        log.cost_origin = new_origin
        if "cost_origin" not in changed_fields:
            changed_fields.append("cost_origin")

    log.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="backup_energy_log.updated",
            entity_type="backup_energy_log",
            entity_id=log.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=log.facility_id,
            summary="Backup energy log updated.",
            changes_json={"updated_fields": changed_fields},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_backup_log(log)
