"""Organization-scoped EnergyRecord CRUD and descriptive Energy Analytics services (Phase 4.3.4).

Reuses Phase 4.2 ORM models, Phase 4.3.1 tenant isolation and audit logging, and Phase 4.3.3
record-hash and row_index helpers without duplicating CSV ingestion or frontend ML/forecast engines.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.dependencies import (
    OrganizationContext,
    get_org_scoped_resource,
)
from app.core.errors import PowerWiseAPIError
from app.models.analytics import EnergyAnalyticsSnapshot
from app.models.base import utc_now
from app.models.disruption import BackupEnergyLog, GridDisruptionEvent
from app.models.energy import (
    Dataset,
    ElectricityTariff,
    EnergyRecord,
    EnergySource,
    Equipment,
    ProductionShift,
)
from app.models.identity import Facility
from app.models.production import DowntimeRecord, ProductionOrder
from app.schemas.common import PaginationMeta
from app.schemas.energy import (
    CurrencyCostSummary,
    CurrencyLossSummary,
    EnergyAnalyticsSnapshotListResponse,
    EnergyAnalyticsSnapshotResponse,
    EnergyAnalyticsSummaryResponse,
    EnergyBreakdownItem,
    EnergyBreakdownsResponse,
    EnergyRecordCreateRequest,
    EnergyRecordResponse,
    EnergyRecordUpdateRequest,
    EnergyTimeSeriesPoint,
    EnergyTimeSeriesResponse,
    OperationalBackupSummary,
    OperationalDisruptionSummary,
    OperationalDowntimeSummary,
    TimeSeriesInterval,
)
from app.services.auth_service import record_audit_event
from app.services.csv_ingestion import compute_energy_record_hash
from app.services.dataset_service import _max_existing_row_index
from app.services.organization_service import build_pagination_meta

_QUANT_4 = Decimal("0.0001")
_QUANT_6 = Decimal("0.000001")
_MAX_COST_14_4 = Decimal("9999999999.9999")
_ALLOWED_INTERVALS: frozenset[str] = frozenset({"hourly", "daily", "weekly", "monthly"})


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_date_range(start_at: datetime | None, end_at: datetime | None) -> tuple[datetime | None, datetime | None]:
    norm_start = _ensure_utc(start_at) if start_at is not None else None
    norm_end = _ensure_utc(end_at) if end_at is not None else None
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message="end_at must be greater than or equal to start_at.",
        )
    return norm_start, norm_end


def _round_dec(value: Decimal, quant: Decimal = _QUANT_4) -> Decimal:
    return value.quantize(quant, rounding=ROUND_HALF_UP)


def _validate_energy_filter_refs(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    equipment_id: str | None = None,
    energy_source_id: str | None = None,
    shift_id: str | None = None,
) -> None:
    if facility_id is not None:
        get_org_scoped_resource(db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True)
    if dataset_id is not None:
        get_org_scoped_resource(db, Dataset, dataset_id, organization_id, resource_name="Dataset", allow_archived=True)
    if equipment_id is not None:
        get_org_scoped_resource(db, Equipment, equipment_id, organization_id, resource_name="Equipment", allow_archived=True)
    if energy_source_id is not None:
        get_org_scoped_resource(db, EnergySource, energy_source_id, organization_id, resource_name="Energy source")
    if shift_id is not None:
        get_org_scoped_resource(db, ProductionShift, shift_id, organization_id, resource_name="Production shift")


def _assert_same_facility_refs(
    db: Session,
    organization_id: str,
    facility_id: str,
    *,
    equipment_id: str | None = None,
    shift_id: str | None = None,
    energy_source_id: str | None = None,
    tariff_id: str | None = None,
    production_order_id: str | None = None,
) -> None:
    """Validate optional linked references belong to both the organization and facility."""
    checks: tuple[tuple[type[Any], str | None, str, str], ...] = (
        (Equipment, equipment_id, "Equipment", "EQUIPMENT_FACILITY_MISMATCH"),
        (ProductionShift, shift_id, "Production shift", "SHIFT_FACILITY_MISMATCH"),
        (EnergySource, energy_source_id, "Energy source", "ENERGY_SOURCE_FACILITY_MISMATCH"),
        (ElectricityTariff, tariff_id, "Electricity tariff", "TARIFF_FACILITY_MISMATCH"),
        (ProductionOrder, production_order_id, "Production order", "ORDER_FACILITY_MISMATCH"),
    )
    for model, ref_id, label, error_code in checks:
        if ref_id is None:
            continue
        entity = get_org_scoped_resource(db, model, ref_id, organization_id, resource_name=label)
        if getattr(entity, "facility_id", None) != facility_id:
            raise PowerWiseAPIError(
                status_code=400,
                code=error_code,
                message=f"The specified {label.lower()} does not belong to the specified facility.",
            )


def _build_energy_conditions(
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    equipment_id: str | None = None,
    energy_source_id: str | None = None,
    shift_id: str | None = None,
    data_origin: str | None = None,
    disruption_only: bool = False,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> list[Any]:
    conditions: list[Any] = [EnergyRecord.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(EnergyRecord.facility_id == facility_id)
    if dataset_id is not None:
        conditions.append(EnergyRecord.dataset_id == dataset_id)
    if equipment_id is not None:
        conditions.append(EnergyRecord.equipment_id == equipment_id)
    if energy_source_id is not None:
        conditions.append(EnergyRecord.energy_source_id == energy_source_id)
    if shift_id is not None:
        conditions.append(EnergyRecord.shift_id == shift_id)
    if data_origin is not None:
        conditions.append(EnergyRecord.data_origin == data_origin)
    if disruption_only:
        conditions.append(EnergyRecord.is_disruption_event.is_(True))
    if start_at is not None:
        conditions.append(EnergyRecord.recorded_at >= start_at)
    if end_at is not None:
        conditions.append(EnergyRecord.recorded_at <= end_at)
    return conditions


def serialize_energy_record(rec: EnergyRecord) -> EnergyRecordResponse:
    """Serialize an EnergyRecord ORM instance preserving provenance fields."""
    return EnergyRecordResponse(
        id=rec.id,
        organization_id=rec.organization_id,
        facility_id=rec.facility_id,
        dataset_id=rec.dataset_id,
        equipment_id=rec.equipment_id,
        shift_id=rec.shift_id,
        energy_source_id=rec.energy_source_id,
        tariff_id=rec.tariff_id,
        production_order_ref_id=rec.production_order_ref_id,
        row_index=rec.row_index,
        record_hash=rec.record_hash,
        recorded_at=rec.recorded_at,
        energy_kwh=rec.energy_kwh,
        demand_kw=rec.demand_kw,
        production_output=rec.production_output,
        energy_source_label=rec.energy_source_label,
        grid_disruption_status=rec.grid_disruption_status,
        is_disruption_event=rec.is_disruption_event,
        disruption_duration_min=rec.disruption_duration_min,
        downtime_duration_min=rec.downtime_duration_min,
        lost_production_units=rec.lost_production_units,
        backup_energy_kwh=rec.backup_energy_kwh,
        backup_energy_cost=rec.backup_energy_cost,
        production_order_code=rec.production_order_code,
        production_deadline=rec.production_deadline,
        equipment_label=rec.equipment_label,
        shift_label=rec.shift_label,
        operational_category=rec.operational_category,
        tariff_rate=rec.tariff_rate,
        energy_cost=rec.energy_cost,
        data_origin=rec.data_origin,
        energy_cost_origin=rec.energy_cost_origin,
        is_interpolated=rec.is_interpolated,
        raw_row_json=rec.raw_row_json,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def _resolve_manual_cost_and_origin(
    *,
    energy_kwh: Decimal | None,
    tariff_rate: Decimal | None,
    explicit_cost: Decimal | None,
    data_origin: str,
) -> tuple[Decimal | None, str]:
    if explicit_cost is not None:
        return explicit_cost, ("estimated" if data_origin == "estimated" else "manual_entry")
    if energy_kwh is not None and tariff_rate is not None:
        computed = _round_dec(energy_kwh * tariff_rate, _QUANT_4)
        if computed <= _MAX_COST_14_4:
            return computed, "computed_from_tariff"
    return None, "missing"


def _hash_payload_for_record(rec_or_fields: Any) -> dict[str, Any]:
    def _get(name: str) -> Any:
        return rec_or_fields[name] if isinstance(rec_or_fields, dict) else getattr(rec_or_fields, name)

    return {
        "recorded_at": _get("recorded_at"),
        "energy_kwh": _get("energy_kwh"),
        "demand_kw": _get("demand_kw"),
        "production_output": _get("production_output"),
        "energy_source_label": _get("energy_source_label"),
        "grid_disruption_status": _get("grid_disruption_status"),
        "is_disruption_event": _get("is_disruption_event"),
        "disruption_duration_min": _get("disruption_duration_min"),
        "downtime_duration_min": _get("downtime_duration_min"),
        "lost_production_units": _get("lost_production_units"),
        "backup_energy_kwh": _get("backup_energy_kwh"),
        "backup_energy_cost": _get("backup_energy_cost"),
        "production_order_code": _get("production_order_code"),
        "production_deadline": _get("production_deadline"),
        "equipment_label": _get("equipment_label"),
        "shift_label": _get("shift_label"),
        "operational_category": _get("operational_category"),
        "tariff_rate": _get("tariff_rate"),
        "energy_cost": _get("energy_cost"),
    }


def list_energy_records(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    equipment_id: str | None = None,
    energy_source_id: str | None = None,
    shift_id: str | None = None,
    data_origin: str | None = None,
    disruption_only: bool = False,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[EnergyRecordResponse], PaginationMeta]:
    """List paginated EnergyRecord rows strictly scoped to organization_id."""
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    _validate_energy_filter_refs(
        db,
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
    )
    conditions = _build_energy_conditions(
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        data_origin=data_origin,
        disruption_only=disruption_only,
        start_at=norm_start,
        end_at=norm_end,
    )
    total = int(db.scalar(select(func.count(EnergyRecord.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(EnergyRecord)
        .where(*conditions)
        .order_by(EnergyRecord.recorded_at.desc(), EnergyRecord.row_index.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_energy_record(r) for r in rows], build_pagination_meta(page, page_size, total)


def get_energy_record(
    db: Session,
    organization_id: str,
    record_id: str,
) -> EnergyRecordResponse:
    """Retrieve a single EnergyRecord strictly scoped to organization_id."""
    rec = get_org_scoped_resource(db, EnergyRecord, record_id, organization_id, resource_name="Energy record")
    return serialize_energy_record(rec)


def create_energy_record(
    db: Session,
    ctx: OrganizationContext,
    payload: EnergyRecordCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> EnergyRecordResponse:
    """Create a manual or estimated observation linked to an active org-scoped dataset."""
    facility = get_org_scoped_resource(
        db,
        Facility,
        payload.facility_id,
        ctx.organization.id,
        resource_name="Facility",
        allow_archived=False,
    )
    dataset = get_org_scoped_resource(
        db,
        Dataset,
        payload.dataset_id,
        ctx.organization.id,
        resource_name="Dataset",
        allow_archived=False,
    )
    if dataset.facility_id != facility.id:
        raise PowerWiseAPIError(
            status_code=400,
            code="FACILITY_DATASET_MISMATCH",
            message="The specified dataset does not belong to the specified facility.",
        )

    _assert_same_facility_refs(
        db,
        ctx.organization.id,
        facility.id,
        equipment_id=payload.equipment_id,
        shift_id=payload.shift_id,
        energy_source_id=payload.energy_source_id,
        tariff_id=payload.tariff_id,
        production_order_id=payload.production_order_ref_id,
    )

    recorded_at = _ensure_utc(payload.recorded_at)
    production_deadline = _ensure_utc(payload.production_deadline) if payload.production_deadline else None
    energy_cost, cost_origin = _resolve_manual_cost_and_origin(
        energy_kwh=payload.energy_kwh,
        tariff_rate=payload.tariff_rate,
        explicit_cost=payload.energy_cost,
        data_origin=payload.data_origin,
    )
    max_row_index = _max_existing_row_index(db, ctx.organization.id, dataset.id)
    next_row_index = (max_row_index + 1) if max_row_index is not None else 0

    fields: dict[str, Any] = {
        "recorded_at": recorded_at,
        "energy_kwh": payload.energy_kwh,
        "demand_kw": payload.demand_kw,
        "production_output": payload.production_output,
        "energy_source_label": payload.energy_source_label,
        "grid_disruption_status": payload.grid_disruption_status,
        "is_disruption_event": payload.is_disruption_event,
        "disruption_duration_min": payload.disruption_duration_min,
        "downtime_duration_min": payload.downtime_duration_min,
        "lost_production_units": payload.lost_production_units,
        "backup_energy_kwh": payload.backup_energy_kwh,
        "backup_energy_cost": payload.backup_energy_cost,
        "production_order_code": payload.production_order_code,
        "production_deadline": production_deadline,
        "equipment_label": payload.equipment_label,
        "shift_label": payload.shift_label,
        "operational_category": payload.operational_category,
        "tariff_rate": payload.tariff_rate,
        "energy_cost": energy_cost,
    }
    record_hash = compute_energy_record_hash(_hash_payload_for_record(fields))

    rec = EnergyRecord(
        organization_id=ctx.organization.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        equipment_id=payload.equipment_id,
        shift_id=payload.shift_id,
        energy_source_id=payload.energy_source_id,
        tariff_id=payload.tariff_id,
        production_order_ref_id=payload.production_order_ref_id,
        row_index=next_row_index,
        record_hash=record_hash,
        data_origin=payload.data_origin,
        energy_cost_origin=cost_origin,
        is_interpolated=payload.is_interpolated,
        **fields,
    )
    try:
        db.add(rec)
        db.flush()
        record_audit_event(
            db,
            action="energy_record.created",
            entity_type="energy_record",
            entity_id=rec.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            summary="Manual/estimated energy observation created.",
            changes_json={
                "dataset_id": dataset.id,
                "row_index": next_row_index,
                "data_origin": rec.data_origin,
                "energy_cost_origin": rec.energy_cost_origin,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_energy_record(rec)


def update_energy_record(
    db: Session,
    ctx: OrganizationContext,
    record_id: str,
    payload: EnergyRecordUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> EnergyRecordResponse:
    """Correct a non-imported EnergyRecord while protecting observed CSV uploads."""
    rec = get_org_scoped_resource(db, EnergyRecord, record_id, ctx.organization.id, resource_name="Energy record")
    if rec.data_origin == "observed_upload":
        raise PowerWiseAPIError(
            status_code=409,
            code="IMMUTABLE_IMPORTED_RECORD",
            message="Imported CSV observations cannot be modified directly. Record a manual adjustment instead.",
        )

    fields_set = payload.model_fields_set
    _assert_same_facility_refs(
        db,
        ctx.organization.id,
        rec.facility_id,
        equipment_id=payload.equipment_id if "equipment_id" in fields_set else None,
        shift_id=payload.shift_id if "shift_id" in fields_set else None,
        energy_source_id=payload.energy_source_id if "energy_source_id" in fields_set else None,
        tariff_id=payload.tariff_id if "tariff_id" in fields_set else None,
        production_order_id=payload.production_order_ref_id if "production_order_ref_id" in fields_set else None,
    )

    changed_fields: list[str] = []
    for field_name in sorted(fields_set):
        val = getattr(payload, field_name)
        if field_name in ("recorded_at", "production_deadline") and val is not None:
            val = _ensure_utc(val)
        if getattr(rec, field_name) != val:
            setattr(rec, field_name, val)
            changed_fields.append(field_name)

    if not changed_fields:
        return serialize_energy_record(rec)

    if any(f in fields_set for f in ("energy_cost", "energy_kwh", "tariff_rate")):
        explicit_cost = payload.energy_cost if "energy_cost" in fields_set else (
            rec.energy_cost if rec.energy_cost_origin in ("manual_entry", "estimated", "observed_upload") else None
        )
        new_cost, new_origin = _resolve_manual_cost_and_origin(
            energy_kwh=rec.energy_kwh,
            tariff_rate=rec.tariff_rate,
            explicit_cost=explicit_cost,
            data_origin=rec.data_origin,
        )
        rec.energy_cost = new_cost
        rec.energy_cost_origin = new_origin
        if "energy_cost_origin" not in changed_fields:
            changed_fields.append("energy_cost_origin")

    rec.record_hash = compute_energy_record_hash(_hash_payload_for_record(rec))
    rec.updated_at = utc_now()

    try:
        record_audit_event(
            db,
            action="energy_record.updated",
            entity_type="energy_record",
            entity_id=rec.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=rec.facility_id,
            summary="Non-imported energy observation updated.",
            changes_json={"updated_fields": sorted(changed_fields)},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_energy_record(rec)


def _to_decimal(value: Any, quant: Decimal | None = None) -> Decimal | None:
    if value is None:
        return None
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    return _round_dec(dec, quant) if quant is not None else dec


def _dialect_name(db: Session) -> str:
    bind = getattr(db, "bind", None)
    if bind is None:
        get_bind = getattr(db, "get_bind", None)
        if callable(get_bind):
            try:
                bind = get_bind()
            except Exception:
                bind = None
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", "postgresql")


def _time_bucket_expr(interval: str, dialect_name: str) -> Any:
    if dialect_name == "sqlite":
        fmt = {
            "hourly": "%Y-%m-%dT%H:00Z",
            "daily": "%Y-%m-%d",
            "weekly": "%Y-W%W",
            "monthly": "%Y-%m",
        }[interval]
        return func.strftime(fmt, EnergyRecord.recorded_at)
    # PostgreSQL (default): UTC-normalized date_trunc formatted to canonical bucket strings.
    ts_utc = func.timezone("UTC", EnergyRecord.recorded_at)
    if interval == "hourly":
        return func.to_char(func.date_trunc("hour", ts_utc), 'YYYY-MM-DD"T"HH24:00"Z"')
    if interval == "daily":
        return func.to_char(func.date_trunc("day", ts_utc), "YYYY-MM-DD")
    if interval == "weekly":
        return func.to_char(func.date_trunc("week", ts_utc), 'IYYY-"W"IW')
    return func.to_char(func.date_trunc("month", ts_utc), "YYYY-MM")


def _paired_intensity_condition() -> Any:
    return and_(
        EnergyRecord.energy_kwh.is_not(None),
        EnergyRecord.production_output.is_not(None),
        EnergyRecord.production_output > 0,
    )


def get_energy_analytics_summary(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    equipment_id: str | None = None,
    energy_source_id: str | None = None,
    shift_id: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> EnergyAnalyticsSummaryResponse:
    """Compute descriptive energy KPIs using database-side SQL aggregations.

    Preserves SQL NULL semantics (never fabricates zero for absent measurements) and
    groups monetary backup/downtime summaries strictly by currency_code.
    """
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    _validate_energy_filter_refs(
        db,
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
    )
    conditions = _build_energy_conditions(
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        start_at=norm_start,
        end_at=norm_end,
    )

    paired_cond = _paired_intensity_condition()
    disruption_present_cond = or_(
        EnergyRecord.grid_disruption_status.is_not(None),
        EnergyRecord.disruption_duration_min.is_not(None),
        EnergyRecord.is_disruption_event.is_(True),
    )

    kpi_row = (
        db.execute(
            select(
                func.count(EnergyRecord.id).label("record_count"),
                func.count(EnergyRecord.energy_kwh).label("valid_energy_count"),
                func.count(EnergyRecord.demand_kw).label("valid_demand_count"),
                func.count(EnergyRecord.production_output).label("valid_production_count"),
                func.count(EnergyRecord.energy_cost).label("valid_cost_count"),
                func.count(EnergyRecord.tariff_rate).label("valid_tariff_count"),
                func.sum(EnergyRecord.energy_kwh).label("total_energy_kwh"),
                func.avg(EnergyRecord.energy_kwh).label("avg_energy_kwh"),
                func.min(EnergyRecord.energy_kwh).label("min_energy_kwh"),
                func.max(EnergyRecord.energy_kwh).label("max_energy_kwh"),
                func.sum(EnergyRecord.production_output).label("total_production_output"),
                func.sum(EnergyRecord.energy_cost).label("total_energy_cost"),
                func.avg(EnergyRecord.tariff_rate).label("avg_tariff_rate"),
                func.max(EnergyRecord.demand_kw).label("peak_demand_kw"),
                func.sum(case((paired_cond, 1), else_=0)).label("paired_intensity_count"),
                func.sum(case((paired_cond, EnergyRecord.energy_kwh), else_=None)).label("paired_energy_sum"),
                func.sum(case((paired_cond, EnergyRecord.production_output), else_=None)).label("paired_prod_sum"),
                func.sum(case((disruption_present_cond, 1), else_=0)).label("disruption_present_count"),
                func.sum(case((EnergyRecord.is_disruption_event.is_(True), 1), else_=0)).label("disruption_event_count"),
                func.sum(EnergyRecord.disruption_duration_min).label("energy_record_disruption_minutes"),
                func.sum(EnergyRecord.backup_energy_kwh).label("energy_record_backup_kwh"),
                func.sum(EnergyRecord.backup_energy_cost).label("energy_record_backup_cost"),
                func.sum(EnergyRecord.downtime_duration_min).label("energy_record_downtime_minutes"),
                func.sum(EnergyRecord.lost_production_units).label("energy_record_lost_units"),
            ).where(*conditions)
        )
        .mappings()
        .one()
    )

    data_origin_rows = db.execute(
        select(EnergyRecord.data_origin, func.count(EnergyRecord.id))
        .where(*conditions)
        .group_by(EnergyRecord.data_origin)
    ).all()
    data_origin_counts = {str(origin): int(cnt) for origin, cnt in data_origin_rows}

    cost_origin_rows = db.execute(
        select(EnergyRecord.energy_cost_origin, func.count(EnergyRecord.id))
        .where(*conditions)
        .group_by(EnergyRecord.energy_cost_origin)
    ).all()
    cost_origin_counts = {str(origin): int(cnt) for origin, cnt in cost_origin_rows}

    paired_count = int(kpi_row["paired_intensity_count"] or 0)
    paired_energy_sum = _to_decimal(kpi_row["paired_energy_sum"])
    paired_prod_sum = _to_decimal(kpi_row["paired_prod_sum"])
    intensity = (
        _round_dec(paired_energy_sum / paired_prod_sum, _QUANT_4)
        if paired_count > 0 and paired_energy_sum is not None and paired_prod_sum is not None and paired_prod_sum > 0
        else None
    )
    peak_demand = _to_decimal(kpi_row["peak_demand_kw"])
    disruption_present_count = int(kpi_row["disruption_present_count"] or 0)

    # Operational tables aggregated separately in SQL to avoid double counting with CSV columns.
    disruption_conds: list[Any] = [
        GridDisruptionEvent.organization_id == organization_id,
        GridDisruptionEvent.archived_at.is_(None),
    ]
    backup_conds: list[Any] = [BackupEnergyLog.organization_id == organization_id]
    downtime_conds: list[Any] = [DowntimeRecord.organization_id == organization_id]
    if facility_id is not None:
        disruption_conds.append(GridDisruptionEvent.facility_id == facility_id)
        backup_conds.append(BackupEnergyLog.facility_id == facility_id)
        downtime_conds.append(DowntimeRecord.facility_id == facility_id)
    if dataset_id is not None:
        disruption_conds.append(GridDisruptionEvent.source_dataset_id == dataset_id)
        backup_conds.append(BackupEnergyLog.source_dataset_id == dataset_id)
        downtime_conds.append(DowntimeRecord.source_dataset_id == dataset_id)
    if norm_start is not None:
        disruption_conds.append(GridDisruptionEvent.started_at >= norm_start)
        backup_conds.append(BackupEnergyLog.started_at >= norm_start)
        downtime_conds.append(DowntimeRecord.started_at >= norm_start)
    if norm_end is not None:
        disruption_conds.append(GridDisruptionEvent.started_at <= norm_end)
        backup_conds.append(BackupEnergyLog.started_at <= norm_end)
        downtime_conds.append(DowntimeRecord.started_at <= norm_end)

    ev_row = (
        db.execute(
            select(
                func.count(GridDisruptionEvent.id).label("event_count"),
                func.count(GridDisruptionEvent.duration_minutes).label("events_with_duration_count"),
                func.sum(GridDisruptionEvent.duration_minutes).label("total_duration_minutes"),
            ).where(*disruption_conds)
        )
        .mappings()
        .one()
    )
    disruption_summary = OperationalDisruptionSummary(
        event_count=int(ev_row["event_count"] or 0),
        total_duration_minutes=_to_decimal(ev_row["total_duration_minutes"], Decimal("0.01")),
        events_with_duration_count=int(ev_row["events_with_duration_count"] or 0),
    )

    # Backup energy consumption aggregated separately from currency-grouped costs (no FX conversion).
    bk_totals = (
        db.execute(
            select(
                func.count(BackupEnergyLog.id).label("log_count"),
                func.sum(BackupEnergyLog.energy_kwh).label("total_energy_kwh"),
                func.count(BackupEnergyLog.total_cost).label("logs_with_cost_count"),
            ).where(*backup_conds)
        )
        .mappings()
        .one()
    )
    bk_grouped = db.execute(
        select(
            BackupEnergyLog.currency_code,
            BackupEnergyLog.cost_origin,
            func.count(BackupEnergyLog.id),
            func.count(BackupEnergyLog.total_cost),
            func.sum(BackupEnergyLog.total_cost),
        )
        .where(*backup_conds)
        .group_by(BackupEnergyLog.currency_code, BackupEnergyLog.cost_origin)
    ).all()

    bk_overall_origins: Counter[str] = Counter()
    bk_by_currency: dict[str, dict[str, Any]] = {}
    for currency_code, cost_origin, row_cnt, with_cost_cnt, cost_sum in bk_grouped:
        cur = str(currency_code or "").upper() or "UNK"
        origin_key = str(cost_origin)
        cnt_i = int(row_cnt or 0)
        wc_i = int(with_cost_cnt or 0)
        bk_overall_origins[origin_key] += cnt_i
        bucket = bk_by_currency.setdefault(
            cur,
            {
                "record_count": 0,
                "records_with_cost_count": 0,
                "total_cost": None,
                "cost_origin_counts": Counter(),
            },
        )
        bucket["record_count"] += cnt_i
        bucket["records_with_cost_count"] += wc_i
        bucket["cost_origin_counts"][origin_key] += cnt_i
        dec_sum = _to_decimal(cost_sum)
        if dec_sum is not None:
            bucket["total_cost"] = dec_sum if bucket["total_cost"] is None else (bucket["total_cost"] + dec_sum)

    bk_log_count = int(bk_totals["log_count"] or 0)
    bk_with_cost_count = int(bk_totals["logs_with_cost_count"] or 0)
    costs_by_currency = [
        CurrencyCostSummary(
            currency_code=cur,
            total_cost=_round_dec(data["total_cost"]) if data["total_cost"] is not None else None,
            record_count=data["record_count"],
            records_with_cost_count=data["records_with_cost_count"],
            missing_cost_count=max(0, data["record_count"] - data["records_with_cost_count"]),
            cost_origin_counts=dict(data["cost_origin_counts"]),
        )
        for cur, data in sorted(bk_by_currency.items())
    ]
    backup_summary = OperationalBackupSummary(
        log_count=bk_log_count,
        total_energy_kwh=_to_decimal(bk_totals["total_energy_kwh"], _QUANT_4),
        logs_with_cost_count=bk_with_cost_count,
        missing_cost_count=max(0, bk_log_count - bk_with_cost_count),
        cost_origin_counts=dict(bk_overall_origins),
        costs_by_currency=costs_by_currency,
    )

    # Downtime durations/lost units aggregated separately from currency-grouped financial losses.
    dt_totals = (
        db.execute(
            select(
                func.count(DowntimeRecord.id).label("record_count"),
                func.sum(DowntimeRecord.duration_minutes).label("total_duration_minutes"),
                func.count(DowntimeRecord.lost_production_units).label("records_with_lost_units_count"),
                func.sum(DowntimeRecord.lost_production_units).label("total_lost_production_units"),
                func.count(DowntimeRecord.estimated_financial_loss).label("records_with_financial_loss_count"),
            ).where(*downtime_conds)
        )
        .mappings()
        .one()
    )
    dt_currency_rows = db.execute(
        select(
            DowntimeRecord.currency_code,
            func.count(DowntimeRecord.id),
            func.count(DowntimeRecord.estimated_financial_loss),
            func.sum(DowntimeRecord.estimated_financial_loss),
        )
        .where(*downtime_conds)
        .group_by(DowntimeRecord.currency_code)
    ).all()

    dt_record_count = int(dt_totals["record_count"] or 0)
    dt_with_loss_count = int(dt_totals["records_with_financial_loss_count"] or 0)
    financial_loss_by_currency = [
        CurrencyLossSummary(
            currency_code=str(currency_code or "").upper() or "UNK",
            total_estimated_financial_loss=_to_decimal(loss_sum, _QUANT_4),
            record_count=int(cnt or 0),
            records_with_financial_loss_count=int(with_loss_cnt or 0),
            missing_financial_loss_count=max(0, int(cnt or 0) - int(with_loss_cnt or 0)),
        )
        for currency_code, cnt, with_loss_cnt, loss_sum in sorted(dt_currency_rows, key=lambda r: str(r[0] or ""))
    ]
    downtime_summary = OperationalDowntimeSummary(
        record_count=dt_record_count,
        total_duration_minutes=_to_decimal(dt_totals["total_duration_minutes"], Decimal("0.01")),
        total_lost_production_units=_to_decimal(dt_totals["total_lost_production_units"], _QUANT_4),
        records_with_lost_units_count=int(dt_totals["records_with_lost_units_count"] or 0),
        records_with_financial_loss_count=dt_with_loss_count,
        missing_financial_loss_count=max(0, dt_record_count - dt_with_loss_count),
        financial_loss_by_currency=financial_loss_by_currency,
    )

    return EnergyAnalyticsSummaryResponse(
        organization_id=organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        start_at=norm_start,
        end_at=norm_end,
        record_count=int(kpi_row["record_count"] or 0),
        valid_energy_count=int(kpi_row["valid_energy_count"] or 0),
        valid_demand_count=int(kpi_row["valid_demand_count"] or 0),
        valid_production_count=int(kpi_row["valid_production_count"] or 0),
        valid_cost_count=int(kpi_row["valid_cost_count"] or 0),
        valid_tariff_count=int(kpi_row["valid_tariff_count"] or 0),
        paired_intensity_count=paired_count,
        total_energy_kwh=_to_decimal(kpi_row["total_energy_kwh"], _QUANT_4),
        avg_energy_kwh=_to_decimal(kpi_row["avg_energy_kwh"], _QUANT_4),
        min_energy_kwh=_to_decimal(kpi_row["min_energy_kwh"]),
        max_energy_kwh=_to_decimal(kpi_row["max_energy_kwh"]),
        total_production_output=_to_decimal(kpi_row["total_production_output"], _QUANT_4),
        total_energy_cost=_to_decimal(kpi_row["total_energy_cost"], _QUANT_4),
        avg_tariff_rate=_to_decimal(kpi_row["avg_tariff_rate"], _QUANT_6),
        energy_intensity_kwh_per_unit=intensity,
        peak_demand_kw=peak_demand,
        peak_demand_source="measured" if peak_demand is not None else None,
        energy_record_disruption_count=int(kpi_row["disruption_event_count"] or 0) if disruption_present_count > 0 else None,
        energy_record_disruption_minutes=_to_decimal(kpi_row["energy_record_disruption_minutes"], Decimal("0.01")),
        energy_record_backup_kwh=_to_decimal(kpi_row["energy_record_backup_kwh"], _QUANT_4),
        energy_record_backup_cost=_to_decimal(kpi_row["energy_record_backup_cost"], _QUANT_4),
        energy_record_downtime_minutes=_to_decimal(kpi_row["energy_record_downtime_minutes"], Decimal("0.01")),
        energy_record_lost_units=_to_decimal(kpi_row["energy_record_lost_units"], _QUANT_4),
        data_origin_counts=data_origin_counts,
        cost_origin_counts=cost_origin_counts,
        disruption_events_summary=disruption_summary,
        backup_energy_logs_summary=backup_summary,
        downtime_records_summary=downtime_summary,
    )


def get_energy_time_series(
    db: Session,
    organization_id: str,
    *,
    interval: TimeSeriesInterval = "daily",
    facility_id: str | None = None,
    dataset_id: str | None = None,
    equipment_id: str | None = None,
    energy_source_id: str | None = None,
    shift_id: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    limit: int = 366,
) -> EnergyTimeSeriesResponse:
    """Return DB-aggregated time-bucketed energy series preserving None for missing metrics."""
    if interval not in _ALLOWED_INTERVALS:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_INTERVAL",
            message="interval must be one of: hourly, daily, weekly, monthly.",
        )
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    _validate_energy_filter_refs(
        db,
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
    )
    conditions = _build_energy_conditions(
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        start_at=norm_start,
        end_at=norm_end,
    )
    paired_cond = _paired_intensity_condition()
    bucket_expr = _time_bucket_expr(interval, _dialect_name(db))

    rows = (
        db.execute(
            select(
                bucket_expr.label("bucket"),
                func.count(EnergyRecord.id).label("record_count"),
                func.sum(EnergyRecord.energy_kwh).label("total_energy_kwh"),
                func.avg(EnergyRecord.energy_kwh).label("avg_energy_kwh"),
                func.max(EnergyRecord.demand_kw).label("peak_demand_kw"),
                func.sum(EnergyRecord.energy_cost).label("total_energy_cost"),
                func.sum(EnergyRecord.production_output).label("total_production_output"),
                func.sum(case((paired_cond, 1), else_=0)).label("paired_count"),
                func.sum(case((paired_cond, EnergyRecord.energy_kwh), else_=None)).label("paired_energy_sum"),
                func.sum(case((paired_cond, EnergyRecord.production_output), else_=None)).label("paired_prod_sum"),
            )
            .where(*conditions)
            .group_by(bucket_expr)
            .order_by(bucket_expr.asc())
            .limit(limit + 1)
        )
        .mappings()
        .all()
    )

    truncated = len(rows) > limit
    selected_rows = rows[:limit]
    points: list[EnergyTimeSeriesPoint] = []
    for row in selected_rows:
        paired_count = int(row["paired_count"] or 0)
        p_energy = _to_decimal(row["paired_energy_sum"])
        p_prod = _to_decimal(row["paired_prod_sum"])
        intensity = (
            _round_dec(p_energy / p_prod, _QUANT_4)
            if paired_count > 0 and p_energy is not None and p_prod is not None and p_prod > 0
            else None
        )
        points.append(
            EnergyTimeSeriesPoint(
                bucket=str(row["bucket"]),
                record_count=int(row["record_count"] or 0),
                total_energy_kwh=_to_decimal(row["total_energy_kwh"], _QUANT_4),
                avg_energy_kwh=_to_decimal(row["avg_energy_kwh"], _QUANT_4),
                peak_demand_kw=_to_decimal(row["peak_demand_kw"]),
                total_energy_cost=_to_decimal(row["total_energy_cost"], _QUANT_4),
                total_production_output=_to_decimal(row["total_production_output"], _QUANT_4),
                energy_intensity_kwh_per_unit=intensity,
            )
        )
    return EnergyTimeSeriesResponse(
        organization_id=organization_id,
        interval=interval,
        truncated=truncated,
        points=points,
    )


def _aggregate_breakdown_dimension(
    db: Session,
    organization_id: str,
    conditions: list[Any],
    *,
    id_col: Any,
    label_col: Any,
    name_model: type[Any],
) -> list[EnergyBreakdownItem]:
    """Run DB-side GROUP BY aggregation for equipment or energy source without loading raw rows."""
    paired_cond = _paired_intensity_condition()
    lower_label = func.lower(label_col)

    grouped_rows = (
        db.execute(
            select(
                id_col.label("ref_id"),
                lower_label.label("norm_label"),
                func.min(label_col).label("display_label"),
                func.count(EnergyRecord.id).label("record_count"),
                func.sum(EnergyRecord.energy_kwh).label("total_energy_kwh"),
                func.sum(EnergyRecord.energy_cost).label("total_energy_cost"),
                func.count(EnergyRecord.energy_cost).label("valid_cost_count"),
                func.sum(EnergyRecord.production_output).label("total_production_output"),
                func.max(EnergyRecord.demand_kw).label("peak_demand_kw"),
                func.sum(case((paired_cond, 1), else_=0)).label("paired_count"),
                func.sum(case((paired_cond, EnergyRecord.energy_kwh), else_=None)).label("paired_energy_sum"),
                func.sum(case((paired_cond, EnergyRecord.production_output), else_=None)).label("paired_prod_sum"),
            )
            .where(*conditions)
            .group_by(id_col, lower_label)
        )
        .mappings()
        .all()
    )

    origin_rows = db.execute(
        select(
            id_col,
            lower_label,
            EnergyRecord.energy_cost_origin,
            func.count(EnergyRecord.id),
        )
        .where(*conditions)
        .group_by(id_col, lower_label, EnergyRecord.energy_cost_origin)
    ).all()

    ref_ids = {str(r["ref_id"]) for r in grouped_rows if r["ref_id"] is not None}
    ref_names: dict[str, str] = {}
    if ref_ids:
        entity_rows = db.scalars(
            select(name_model).where(
                name_model.organization_id == organization_id,
                name_model.id.in_(list(ref_ids)),
            )
        ).all()
        ref_names = {e.id: e.name for e in entity_rows}

    def _merge_key(ref_id: Any, norm_label: Any) -> tuple[str, str | None]:
        if ref_id is not None:
            return f"id:{ref_id}", str(ref_id)
        if norm_label:
            return f"label:{norm_label}", None
        return "unspecified", None

    merged: dict[str, dict[str, Any]] = {}
    for row in grouped_rows:
        key, canonical_ref_id = _merge_key(row["ref_id"], row["norm_label"])
        if canonical_ref_id is not None:
            label = ref_names.get(canonical_ref_id, row["display_label"] or canonical_ref_id)
        elif row["display_label"]:
            label = str(row["display_label"])
        else:
            label = "Unspecified"

        g = merged.setdefault(
            key,
            {
                "label": label,
                "reference_id": canonical_ref_id,
                "record_count": 0,
                "total_energy_kwh": None,
                "total_energy_cost": None,
                "valid_cost_count": 0,
                "total_production_output": None,
                "peak_demand_kw": None,
                "paired_count": 0,
                "paired_energy_sum": None,
                "paired_prod_sum": None,
                "cost_origins": Counter(),
            },
        )
        g["record_count"] += int(row["record_count"] or 0)
        g["valid_cost_count"] += int(row["valid_cost_count"] or 0)
        g["paired_count"] += int(row["paired_count"] or 0)

        for field_name in ("total_energy_kwh", "total_energy_cost", "total_production_output", "paired_energy_sum", "paired_prod_sum"):
            dec_val = _to_decimal(row[field_name])
            if dec_val is not None:
                g[field_name] = dec_val if g[field_name] is None else (g[field_name] + dec_val)

        peak_val = _to_decimal(row["peak_demand_kw"])
        if peak_val is not None:
            g["peak_demand_kw"] = peak_val if g["peak_demand_kw"] is None else max(g["peak_demand_kw"], peak_val)

    for ref_id, norm_label, origin, cnt in origin_rows:
        key, _ = _merge_key(ref_id, norm_label)
        if key in merged:
            merged[key]["cost_origins"][str(origin)] += int(cnt or 0)

    items: list[EnergyBreakdownItem] = []
    for key, g in merged.items():
        p_energy = g["paired_energy_sum"]
        p_prod = g["paired_prod_sum"]
        intensity = (
            _round_dec(p_energy / p_prod, _QUANT_4)
            if g["paired_count"] > 0 and p_energy is not None and p_prod is not None and p_prod > 0
            else None
        )
        items.append(
            EnergyBreakdownItem(
                key=key,
                label=g["label"],
                reference_id=g["reference_id"],
                record_count=g["record_count"],
                total_energy_kwh=_round_dec(g["total_energy_kwh"]) if g["total_energy_kwh"] is not None else None,
                total_energy_cost=_round_dec(g["total_energy_cost"]) if g["total_energy_cost"] is not None else None,
                total_production_output=_round_dec(g["total_production_output"]) if g["total_production_output"] is not None else None,
                peak_demand_kw=g["peak_demand_kw"],
                energy_intensity_kwh_per_unit=intensity,
                valid_cost_count=g["valid_cost_count"],
                cost_origin_counts=dict(g["cost_origins"]),
            )
        )
    items.sort(
        key=lambda item: (
            item.total_energy_kwh is not None,
            item.total_energy_kwh if item.total_energy_kwh is not None else Decimal("-1"),
            item.record_count,
        ),
        reverse=True,
    )
    return items


def get_energy_breakdowns(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    equipment_id: str | None = None,
    energy_source_id: str | None = None,
    shift_id: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> EnergyBreakdownsResponse:
    """Return DB-aggregated equipment-wise and energy-source-wise energy breakdowns."""
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    _validate_energy_filter_refs(
        db,
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
    )
    conditions = _build_energy_conditions(
        organization_id,
        facility_id=facility_id,
        dataset_id=dataset_id,
        equipment_id=equipment_id,
        energy_source_id=energy_source_id,
        shift_id=shift_id,
        start_at=norm_start,
        end_at=norm_end,
    )
    return EnergyBreakdownsResponse(
        organization_id=organization_id,
        by_equipment=_aggregate_breakdown_dimension(
            db,
            organization_id,
            conditions,
            id_col=EnergyRecord.equipment_id,
            label_col=EnergyRecord.equipment_label,
            name_model=Equipment,
        ),
        by_energy_source=_aggregate_breakdown_dimension(
            db,
            organization_id,
            conditions,
            id_col=EnergyRecord.energy_source_id,
            label_col=EnergyRecord.energy_source_label,
            name_model=EnergySource,
        ),
    )


def list_energy_analytics_snapshots(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    dataset_id: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[EnergyAnalyticsSnapshotResponse], PaginationMeta]:
    """Read-only paginated access to existing EnergyAnalyticsSnapshot records."""
    _validate_energy_filter_refs(db, organization_id, facility_id=facility_id, dataset_id=dataset_id)
    conditions: list[Any] = [EnergyAnalyticsSnapshot.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(EnergyAnalyticsSnapshot.facility_id == facility_id)
    if dataset_id is not None:
        conditions.append(EnergyAnalyticsSnapshot.dataset_id == dataset_id)
    total = int(db.scalar(select(func.count(EnergyAnalyticsSnapshot.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(EnergyAnalyticsSnapshot)
        .where(*conditions)
        .order_by(EnergyAnalyticsSnapshot.computed_at.desc(), EnergyAnalyticsSnapshot.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    items = [
        EnergyAnalyticsSnapshotResponse(
            id=s.id,
            organization_id=s.organization_id,
            facility_id=s.facility_id,
            dataset_id=s.dataset_id,
            computed_by_user_id=s.computed_by_user_id,
            snapshot_key=s.snapshot_key,
            period_start=s.period_start,
            period_end=s.period_end,
            total_energy_kwh=s.total_energy_kwh,
            average_energy_kwh=s.average_energy_kwh,
            peak_demand_kw=s.peak_demand_kw,
            total_energy_cost=s.total_energy_cost,
            total_backup_energy_kwh=s.total_backup_energy_kwh,
            total_backup_cost=s.total_backup_cost,
            total_disruption_minutes=s.total_disruption_minutes,
            total_downtime_minutes=s.total_downtime_minutes,
            total_lost_units=s.total_lost_units,
            filters_json=s.filters_json,
            breakdown_json=s.breakdown_json,
            computed_at=s.computed_at,
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in rows
    ]
    return items, build_pagination_meta(page, page_size, total)
