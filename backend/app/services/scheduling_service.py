"""Organization-scoped ScheduleRun, ScheduleAlternative, ScheduleSlot, and BusinessImpactComparison services (Phase 4.3.6).

Persists outputs produced by external/frontend deterministic scheduling engines without
implementing or duplicating scheduling algorithms or fabricating recommendations.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.analytics import ForecastRun
from app.models.base import utc_now
from app.models.energy import Dataset, Equipment, ProductionShift
from app.models.identity import Facility
from app.models.production import ProductionOrder
from app.models.scheduling import (
    BusinessImpactComparison,
    ScheduleAlternative,
    ScheduleRun,
    ScheduleSlot,
)
from app.schemas.common import PaginationMeta
from app.schemas.scheduling import (
    BusinessImpactComparisonCreateRequest,
    BusinessImpactComparisonResponse,
    InlineBusinessImpactComparisonInput,
    ScheduleAlternativeInput,
    ScheduleAlternativeResponse,
    ScheduleAlternativesBatchRequest,
    ScheduleRunCreateRequest,
    ScheduleRunResponse,
    ScheduleRunUpdateRequest,
    ScheduleSlotInput,
    ScheduleSlotResponse,
    ScheduleSlotsBatchRequest,
    ScheduleSlotsBatchResponse,
)
from app.services.auth_service import record_audit_event
from app.services.organization_service import build_pagination_meta

PERSIST_BATCH_SIZE = 500

_ALLOWED_RUN_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"draft", "completed", "archived"}),
    "completed": frozenset({"completed", "approved", "archived"}),
    "approved": frozenset({"approved", "archived"}),
    "archived": frozenset({"archived"}),
}


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_date_range(
    start_at: datetime | None,
    end_at: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    norm_start = _ensure_utc(start_at) if start_at is not None else None
    norm_end = _ensure_utc(end_at) if end_at is not None else None
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message="end_at must be greater than or equal to start_at.",
        )
    return norm_start, norm_end


def _validate_run_status_transition(current_status: str, target_status: str) -> None:
    allowed = _ALLOWED_RUN_STATUS_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise PowerWiseAPIError(
            status_code=409,
            code="INVALID_RUN_STATUS_TRANSITION",
            message=f"Cannot transition schedule run status from '{current_status}' to '{target_status}'.",
        )


def _assert_run_accepts_results(run: ScheduleRun) -> None:
    if run.status == "archived":
        raise PowerWiseAPIError(
            status_code=409,
            code="RUN_NOT_ACCEPTING_RESULTS",
            message="Cannot attach alternatives, slots, or comparisons to an archived schedule run.",
        )


def _validate_facility_refs_for_run(
    db: Session,
    organization_id: str,
    facility_id: str,
    source_dataset_id: str | None,
    forecast_run_id: str | None,
) -> tuple[Facility, Dataset | None, ForecastRun | None]:
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        organization_id,
        resource_name="Facility",
        allow_archived=False,
    )
    dataset: Dataset | None = None
    if source_dataset_id is not None:
        dataset = get_org_scoped_resource(
            db,
            Dataset,
            source_dataset_id,
            organization_id,
            resource_name="Dataset",
            allow_archived=False,
        )
        if dataset.facility_id != facility.id:
            raise PowerWiseAPIError(
                status_code=400,
                code="FACILITY_DATASET_MISMATCH",
                message="The specified dataset does not belong to the specified facility.",
            )
    forecast_run: ForecastRun | None = None
    if forecast_run_id is not None:
        forecast_run = get_org_scoped_resource(
            db,
            ForecastRun,
            forecast_run_id,
            organization_id,
            resource_name="Forecast run",
        )
        if forecast_run.facility_id != facility.id:
            raise PowerWiseAPIError(
                status_code=400,
                code="FORECAST_RUN_FACILITY_MISMATCH",
                message="The specified forecast run does not belong to the specified facility.",
            )
    return facility, dataset, forecast_run


def _batch_count_by_run(
    db: Session,
    model: type[Any],
    run_ids: list[str],
) -> dict[str, int]:
    if not run_ids:
        return {}
    rows = db.execute(
        select(model.schedule_run_id, func.count(model.id))
        .where(model.schedule_run_id.in_(run_ids))
        .group_by(model.schedule_run_id)
    ).all()
    return {str(run_id): int(cnt or 0) for run_id, cnt in rows}


def _batch_slot_counts_by_alternative(
    db: Session,
    alternative_ids: list[str],
) -> dict[str, int]:
    if not alternative_ids:
        return {}
    rows = db.execute(
        select(ScheduleSlot.alternative_id, func.count(ScheduleSlot.id))
        .where(ScheduleSlot.alternative_id.in_(alternative_ids))
        .group_by(ScheduleSlot.alternative_id)
    ).all()
    return {str(alt_id): int(cnt or 0) for alt_id, cnt in rows if alt_id is not None}


def _batch_validate_org_facility_refs(
    db: Session,
    model: type[Any],
    ref_ids: set[str],
    *,
    organization_id: str,
    facility_id: str,
    resource_name: str,
    mismatch_code: str,
    allow_archived: bool = False,
) -> None:
    if not ref_ids:
        return
    conditions: list[Any] = [
        model.organization_id == organization_id,
        model.id.in_(list(ref_ids)),
    ]
    if not allow_archived and hasattr(model, "archived_at"):
        conditions.append(model.archived_at.is_(None))
    rows = db.scalars(select(model).where(*conditions)).all()
    found = {r.id: r for r in rows}
    if len(found) != len(ref_ids):
        raise PowerWiseAPIError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message=f"One or more {resource_name.lower()} references were not found in this organization.",
        )
    for entity in found.values():
        if entity.facility_id != facility_id:
            raise PowerWiseAPIError(
                status_code=400,
                code=mismatch_code,
                message=f"All {resource_name.lower()} references must belong to the schedule run's facility.",
            )


def _load_run_alternative_or_404(
    db: Session,
    run_id: str,
    alternative_id: str,
) -> ScheduleAlternative:
    alt = db.scalar(
        select(ScheduleAlternative).where(
            ScheduleAlternative.id == alternative_id,
            ScheduleAlternative.schedule_run_id == run_id,
        )
    )
    if alt is None:
        raise PowerWiseAPIError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Schedule alternative was not found for this schedule run.",
        )
    return alt


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def serialize_alternative(
    alt: ScheduleAlternative,
    *,
    slot_count: int = 0,
) -> ScheduleAlternativeResponse:
    return ScheduleAlternativeResponse(
        id=alt.id,
        schedule_run_id=alt.schedule_run_id,
        strategy_key=alt.strategy_key,
        label=alt.label,
        is_recommended=alt.is_recommended,
        is_feasible=alt.is_feasible,
        meets_deadline=alt.meets_deadline,
        deadline_risk_level=alt.deadline_risk_level,
        estimated_energy_kwh=alt.estimated_energy_kwh,
        estimated_peak_kw=alt.estimated_peak_kw,
        estimated_total_cost=alt.estimated_total_cost,
        currency_code=alt.currency_code,
        estimated_start_at=alt.estimated_start_at,
        estimated_finish_at=alt.estimated_finish_at,
        rationale=alt.rationale,
        metrics_json=alt.metrics_json,
        slot_count=slot_count,
        created_at=alt.created_at,
        updated_at=alt.updated_at,
    )


def serialize_slot(slot: ScheduleSlot) -> ScheduleSlotResponse:
    return ScheduleSlotResponse(
        id=slot.id,
        schedule_run_id=slot.schedule_run_id,
        alternative_id=slot.alternative_id,
        production_order_id=slot.production_order_id,
        equipment_id=slot.equipment_id,
        shift_id=slot.shift_id,
        strategy_key=slot.strategy_key,
        sequence_index=slot.sequence_index,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        planned_units=slot.planned_units,
        allocated_energy_kwh=slot.allocated_energy_kwh,
        estimated_peak_kw=slot.estimated_peak_kw,
        estimated_cost=slot.estimated_cost,
        tariff_band=slot.tariff_band,
        is_backup_slot=slot.is_backup_slot,
        is_deadline_risk=slot.is_deadline_risk,
        notes=slot.notes,
        created_at=slot.created_at,
        updated_at=slot.updated_at,
    )


def serialize_impact_comparison(
    comp: BusinessImpactComparison,
) -> BusinessImpactComparisonResponse:
    return BusinessImpactComparisonResponse(
        id=comp.id,
        organization_id=comp.organization_id,
        schedule_run_id=comp.schedule_run_id,
        baseline_alternative_id=comp.baseline_alternative_id,
        recommended_alternative_id=comp.recommended_alternative_id,
        baseline_label=comp.baseline_label,
        recommended_label=comp.recommended_label,
        currency_code=comp.currency_code,
        estimated_cost_delta=comp.estimated_cost_delta,
        estimated_cost_delta_pct=comp.estimated_cost_delta_pct,
        estimated_peak_kw_delta=comp.estimated_peak_kw_delta,
        estimated_peak_kw_delta_pct=comp.estimated_peak_kw_delta_pct,
        estimated_downtime_min_delta=comp.estimated_downtime_min_delta,
        estimated_energy_kwh_delta=comp.estimated_energy_kwh_delta,
        is_realized_actual=False,
        estimation_method=comp.estimation_method,
        assumptions_json=comp.assumptions_json,
        created_at=comp.created_at,
        updated_at=comp.updated_at,
    )


def serialize_schedule_run(
    run: ScheduleRun,
    *,
    alternative_count: int = 0,
    slot_count: int = 0,
    comparison_count: int = 0,
) -> ScheduleRunResponse:
    return ScheduleRunResponse(
        id=run.id,
        organization_id=run.organization_id,
        facility_id=run.facility_id,
        source_dataset_id=run.source_dataset_id,
        forecast_run_id=run.forecast_run_id,
        created_by_user_id=run.created_by_user_id,
        name=run.name,
        mode=run.mode,
        status=run.status,
        engine_version=run.engine_version,
        recommended_strategy_key=run.recommended_strategy_key,
        inputs_snapshot_json=run.inputs_snapshot_json,
        notes=run.notes,
        alternative_count=alternative_count,
        slot_count=slot_count,
        comparison_count=comparison_count,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


# ---------------------------------------------------------------------------
# Internal persistence helpers
# ---------------------------------------------------------------------------


def _persist_alternatives(
    db: Session,
    run: ScheduleRun,
    alternatives: list[ScheduleAlternativeInput],
    *,
    check_existing: bool,
) -> list[ScheduleAlternative]:
    _assert_run_accepts_results(run)
    seen_keys: set[str] = set()
    incoming_recommended = 0
    for alt in alternatives:
        if alt.strategy_key in seen_keys:
            raise PowerWiseAPIError(
                status_code=400,
                code="DUPLICATE_STRATEGY_KEY",
                message=f"Duplicate strategy_key '{alt.strategy_key}' in alternatives payload.",
            )
        seen_keys.add(alt.strategy_key)
        if alt.is_recommended:
            incoming_recommended += 1
    if incoming_recommended > 1:
        raise PowerWiseAPIError(
            status_code=400,
            code="MULTIPLE_RECOMMENDED_ALTERNATIVES",
            message="Only one alternative may be marked is_recommended=true per schedule run.",
        )

    if check_existing:
        existing_alts = db.scalars(
            select(ScheduleAlternative).where(ScheduleAlternative.schedule_run_id == run.id)
        ).all()
        existing_keys = {a.strategy_key for a in existing_alts}
        overlap = seen_keys & existing_keys
        if overlap:
            raise PowerWiseAPIError(
                status_code=409,
                code="DUPLICATE_STRATEGY_KEY",
                message=f"Strategy key(s) already exist for this schedule run: {', '.join(sorted(overlap))}.",
            )
        if incoming_recommended > 0 and any(a.is_recommended for a in existing_alts):
            raise PowerWiseAPIError(
                status_code=409,
                code="MULTIPLE_RECOMMENDED_ALTERNATIVES",
                message="A recommended alternative already exists for this schedule run.",
            )

    created: list[ScheduleAlternative] = []
    for alt in alternatives:
        model = ScheduleAlternative(
            schedule_run_id=run.id,
            strategy_key=alt.strategy_key,
            label=alt.label,
            is_recommended=alt.is_recommended,
            is_feasible=alt.is_feasible,
            meets_deadline=alt.meets_deadline,
            deadline_risk_level=alt.deadline_risk_level,
            estimated_energy_kwh=alt.estimated_energy_kwh,
            estimated_peak_kw=alt.estimated_peak_kw,
            estimated_total_cost=alt.estimated_total_cost,
            currency_code=alt.currency_code,
            estimated_start_at=_ensure_utc(alt.estimated_start_at) if alt.estimated_start_at else None,
            estimated_finish_at=_ensure_utc(alt.estimated_finish_at) if alt.estimated_finish_at else None,
            rationale=alt.rationale,
            metrics_json=alt.metrics_json,
        )
        created.append(model)
    db.add_all(created)
    db.flush()
    return created


def _persist_slots_batched(
    db: Session,
    run: ScheduleRun,
    slots: list[ScheduleSlotInput],
    *,
    inline_alt_map: dict[str, ScheduleAlternative] | None = None,
    check_existing: bool,
) -> int:
    _assert_run_accepts_results(run)

    # Validate unique (strategy_key, sequence_index) within request payload.
    seen_pairs: set[tuple[str, int]] = set()
    order_ids: set[str] = set()
    equipment_ids: set[str] = set()
    shift_ids: set[str] = set()
    alt_ids: set[str] = set()
    for slot in slots:
        pair = (slot.strategy_key, slot.sequence_index)
        if pair in seen_pairs:
            raise PowerWiseAPIError(
                status_code=400,
                code="DUPLICATE_SLOT_SEQUENCE",
                message=(
                    f"Duplicate slot (strategy_key='{slot.strategy_key}', "
                    f"sequence_index={slot.sequence_index}) in payload."
                ),
            )
        seen_pairs.add(pair)
        if slot.production_order_id is not None:
            order_ids.add(slot.production_order_id)
        if slot.equipment_id is not None:
            equipment_ids.add(slot.equipment_id)
        if slot.shift_id is not None:
            shift_ids.add(slot.shift_id)
        if slot.alternative_id is not None:
            alt_ids.add(slot.alternative_id)

    # Batch-validate cross-table references belong to the same org and facility.
    _batch_validate_org_facility_refs(
        db,
        ProductionOrder,
        order_ids,
        organization_id=run.organization_id,
        facility_id=run.facility_id,
        resource_name="Production order",
        mismatch_code="PRODUCTION_ORDER_FACILITY_MISMATCH",
    )
    _batch_validate_org_facility_refs(
        db,
        Equipment,
        equipment_ids,
        organization_id=run.organization_id,
        facility_id=run.facility_id,
        resource_name="Equipment",
        mismatch_code="EQUIPMENT_FACILITY_MISMATCH",
    )
    _batch_validate_org_facility_refs(
        db,
        ProductionShift,
        shift_ids,
        organization_id=run.organization_id,
        facility_id=run.facility_id,
        resource_name="Production shift",
        mismatch_code="SHIFT_FACILITY_MISMATCH",
    )

    alt_by_id: dict[str, ScheduleAlternative] = {}
    if alt_ids:
        loaded_alts = db.scalars(
            select(ScheduleAlternative).where(
                ScheduleAlternative.schedule_run_id == run.id,
                ScheduleAlternative.id.in_(list(alt_ids)),
            )
        ).all()
        alt_by_id = {a.id: a for a in loaded_alts}
        if len(alt_by_id) != len(alt_ids):
            raise PowerWiseAPIError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="One or more alternative_id references were not found for this schedule run.",
            )
        for slot in slots:
            if slot.alternative_id is not None:
                alt = alt_by_id[slot.alternative_id]
                if alt.strategy_key != slot.strategy_key:
                    raise PowerWiseAPIError(
                        status_code=400,
                        code="ALTERNATIVE_STRATEGY_MISMATCH",
                        message=(
                            f"Slot strategy_key '{slot.strategy_key}' does not match "
                            f"alternative '{alt.id}' strategy_key '{alt.strategy_key}'."
                        ),
                    )

    if check_existing and seen_pairs:
        seqs_by_strategy: dict[str, list[int]] = {}
        for strategy_key, seq_idx in sorted(seen_pairs):
            seqs_by_strategy.setdefault(strategy_key, []).append(seq_idx)
        for strategy_key, seq_list in seqs_by_strategy.items():
            for i in range(0, len(seq_list), PERSIST_BATCH_SIZE):
                chunk = seq_list[i : i + PERSIST_BATCH_SIZE]
                existing_seq = db.scalar(
                    select(ScheduleSlot.sequence_index).where(
                        ScheduleSlot.schedule_run_id == run.id,
                        ScheduleSlot.strategy_key == strategy_key,
                        ScheduleSlot.sequence_index.in_(chunk),
                    )
                )
                if existing_seq is not None:
                    raise PowerWiseAPIError(
                        status_code=409,
                        code="DUPLICATE_SLOT_SEQUENCE",
                        message=(
                            f"Schedule slot (strategy_key='{strategy_key}', sequence_index={existing_seq}) "
                            "already exists for this schedule run."
                        ),
                    )

    for idx in range(0, len(slots), PERSIST_BATCH_SIZE):
        batch_models: list[ScheduleSlot] = []
        for slot in slots[idx : idx + PERSIST_BATCH_SIZE]:
            resolved_alt_id = slot.alternative_id
            if resolved_alt_id is None and inline_alt_map is not None:
                matched_alt = inline_alt_map.get(slot.strategy_key)
                resolved_alt_id = matched_alt.id if matched_alt is not None else None
            batch_models.append(
                ScheduleSlot(
                    schedule_run_id=run.id,
                    alternative_id=resolved_alt_id,
                    production_order_id=slot.production_order_id,
                    equipment_id=slot.equipment_id,
                    shift_id=slot.shift_id,
                    strategy_key=slot.strategy_key,
                    sequence_index=slot.sequence_index,
                    starts_at=_ensure_utc(slot.starts_at),
                    ends_at=_ensure_utc(slot.ends_at),
                    planned_units=slot.planned_units,
                    allocated_energy_kwh=slot.allocated_energy_kwh,
                    estimated_peak_kw=slot.estimated_peak_kw,
                    estimated_cost=slot.estimated_cost,
                    tariff_band=slot.tariff_band,
                    is_backup_slot=slot.is_backup_slot,
                    is_deadline_risk=slot.is_deadline_risk,
                    notes=slot.notes,
                )
            )
        db.add_all(batch_models)
        db.flush()

    return len(slots)


# ---------------------------------------------------------------------------
# ScheduleRun services
# ---------------------------------------------------------------------------


def create_schedule_run(
    db: Session,
    ctx: OrganizationContext,
    payload: ScheduleRunCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ScheduleRunResponse:
    """Create a ScheduleRun and optional inline alternatives, slots, and impact comparisons atomically."""
    org_id = ctx.organization.id
    facility, dataset, forecast_run = _validate_facility_refs_for_run(
        db,
        org_id,
        payload.facility_id,
        payload.source_dataset_id,
        payload.forecast_run_id,
    )

    run = ScheduleRun(
        organization_id=org_id,
        facility_id=facility.id,
        source_dataset_id=dataset.id if dataset is not None else None,
        forecast_run_id=forecast_run.id if forecast_run is not None else None,
        created_by_user_id=ctx.user.id,
        name=payload.name,
        mode=payload.mode,
        status=payload.status,
        engine_version=payload.engine_version,
        recommended_strategy_key=payload.recommended_strategy_key,
        inputs_snapshot_json=payload.inputs_snapshot_json,
        notes=payload.notes,
    )

    alt_count = 0
    slot_count = 0
    comp_count = 0
    try:
        db.add(run)
        db.flush()

        alt_map: dict[str, ScheduleAlternative] = {}
        if payload.alternatives:
            created_alts = _persist_alternatives(db, run, payload.alternatives, check_existing=False)
            alt_map = {a.strategy_key: a for a in created_alts}
            alt_count = len(created_alts)

        if payload.slots:
            slot_count = _persist_slots_batched(
                db,
                run,
                payload.slots,
                inline_alt_map=alt_map,
                check_existing=False,
            )

        if payload.impact_comparisons:
            created_comps = _persist_inline_comparisons(db, run, payload.impact_comparisons, alt_map)
            comp_count = len(created_comps)

        record_audit_event(
            db,
            action="schedule_run.created",
            entity_type="schedule_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Schedule run metadata persisted.",
            changes_json={
                "name": run.name,
                "mode": run.mode,
                "status": run.status,
                "engine_version": run.engine_version,
                "recommended_strategy_key": run.recommended_strategy_key,
                "alternative_count": alt_count,
                "slot_count": slot_count,
                "comparison_count": comp_count,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        if alt_count > 0:
            record_audit_event(
                db,
                action="schedule_alternatives.persisted",
                entity_type="schedule_run",
                entity_id=run.id,
                actor_user_id=ctx.user.id,
                organization_id=org_id,
                facility_id=facility.id,
                summary="Schedule alternatives persisted with run creation.",
                changes_json={
                    "strategy_keys": sorted(alt_map.keys()),
                    "count": alt_count,
                },
                ip_address=ip_address,
                user_agent=user_agent,
            )
        if slot_count > 0:
            record_audit_event(
                db,
                action="schedule_slots.persisted",
                entity_type="schedule_run",
                entity_id=run.id,
                actor_user_id=ctx.user.id,
                organization_id=org_id,
                facility_id=facility.id,
                summary="Schedule slots persisted with run creation.",
                changes_json={"slot_count": slot_count},
                ip_address=ip_address,
                user_agent=user_agent,
            )
        if comp_count > 0:
            record_audit_event(
                db,
                action="business_impact_comparison.created",
                entity_type="schedule_run",
                entity_id=run.id,
                actor_user_id=ctx.user.id,
                organization_id=org_id,
                facility_id=facility.id,
                summary="Estimated business impact comparisons persisted with run creation (non-actual).",
                changes_json={"comparison_count": comp_count, "is_realized_actual": False},
                ip_address=ip_address,
                user_agent=user_agent,
            )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PowerWiseAPIError(
            status_code=409,
            code="SCHEDULE_RUN_CONFLICT",
            message="Schedule run could not be persisted due to a conflicting record. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return serialize_schedule_run(
        run,
        alternative_count=alt_count,
        slot_count=slot_count,
        comparison_count=comp_count,
    )


def _persist_inline_comparisons(
    db: Session,
    run: ScheduleRun,
    comparisons: list[InlineBusinessImpactComparisonInput],
    alt_map: dict[str, ScheduleAlternative],
) -> list[BusinessImpactComparison]:
    models: list[BusinessImpactComparison] = []
    for comp in comparisons:
        baseline_alt = alt_map.get(comp.baseline_strategy_key) if comp.baseline_strategy_key else None
        rec_alt = alt_map.get(comp.recommended_strategy_key) if comp.recommended_strategy_key else None
        models.append(
            BusinessImpactComparison(
                organization_id=run.organization_id,
                schedule_run_id=run.id,
                baseline_alternative_id=baseline_alt.id if baseline_alt is not None else None,
                recommended_alternative_id=rec_alt.id if rec_alt is not None else None,
                baseline_label=comp.baseline_label,
                recommended_label=comp.recommended_label,
                currency_code=comp.currency_code,
                estimated_cost_delta=comp.estimated_cost_delta,
                estimated_cost_delta_pct=comp.estimated_cost_delta_pct,
                estimated_peak_kw_delta=comp.estimated_peak_kw_delta,
                estimated_peak_kw_delta_pct=comp.estimated_peak_kw_delta_pct,
                estimated_downtime_min_delta=comp.estimated_downtime_min_delta,
                estimated_energy_kwh_delta=comp.estimated_energy_kwh_delta,
                is_realized_actual=False,
                estimation_method=comp.estimation_method,
                assumptions_json=comp.assumptions_json,
            )
        )
    db.add_all(models)
    db.flush()
    return models


def list_schedule_runs(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    source_dataset_id: str | None = None,
    forecast_run_id: str | None = None,
    mode: str | None = None,
    status: str | None = None,
    recommended_strategy_key: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[ScheduleRunResponse], PaginationMeta]:
    """List paginated ScheduleRun records strictly scoped to organization_id."""
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(
            db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True
        )
    if source_dataset_id is not None:
        get_org_scoped_resource(
            db, Dataset, source_dataset_id, organization_id, resource_name="Dataset", allow_archived=True
        )
    if forecast_run_id is not None:
        get_org_scoped_resource(
            db, ForecastRun, forecast_run_id, organization_id, resource_name="Forecast run"
        )

    conditions: list[Any] = [ScheduleRun.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(ScheduleRun.facility_id == facility_id)
    if source_dataset_id is not None:
        conditions.append(ScheduleRun.source_dataset_id == source_dataset_id)
    if forecast_run_id is not None:
        conditions.append(ScheduleRun.forecast_run_id == forecast_run_id)
    if mode is not None:
        conditions.append(ScheduleRun.mode == mode)
    if status is not None:
        conditions.append(ScheduleRun.status == status)
    if recommended_strategy_key is not None:
        conditions.append(ScheduleRun.recommended_strategy_key == recommended_strategy_key)
    if norm_start is not None:
        conditions.append(ScheduleRun.created_at >= norm_start)
    if norm_end is not None:
        conditions.append(ScheduleRun.created_at <= norm_end)

    total = int(db.scalar(select(func.count(ScheduleRun.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(ScheduleRun)
        .where(*conditions)
        .order_by(ScheduleRun.created_at.desc(), ScheduleRun.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    run_ids = [r.id for r in rows]
    alt_counts = _batch_count_by_run(db, ScheduleAlternative, run_ids)
    slot_counts = _batch_count_by_run(db, ScheduleSlot, run_ids)
    comp_counts = _batch_count_by_run(db, BusinessImpactComparison, run_ids)

    items = [
        serialize_schedule_run(
            r,
            alternative_count=alt_counts.get(r.id, 0),
            slot_count=slot_counts.get(r.id, 0),
            comparison_count=comp_counts.get(r.id, 0),
        )
        for r in rows
    ]
    return items, build_pagination_meta(page, page_size, total)


def get_schedule_run(
    db: Session,
    organization_id: str,
    run_id: str,
) -> ScheduleRunResponse:
    """Retrieve a single ScheduleRun strictly scoped to organization_id."""
    run = get_org_scoped_resource(db, ScheduleRun, run_id, organization_id, resource_name="Schedule run")
    alt_count = int(
        db.scalar(select(func.count(ScheduleAlternative.id)).where(ScheduleAlternative.schedule_run_id == run.id)) or 0
    )
    slot_count = int(
        db.scalar(select(func.count(ScheduleSlot.id)).where(ScheduleSlot.schedule_run_id == run.id)) or 0
    )
    comp_count = int(
        db.scalar(
            select(func.count(BusinessImpactComparison.id)).where(
                BusinessImpactComparison.schedule_run_id == run.id
            )
        )
        or 0
    )
    return serialize_schedule_run(
        run,
        alternative_count=alt_count,
        slot_count=slot_count,
        comparison_count=comp_count,
    )


def update_schedule_run(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: ScheduleRunUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ScheduleRunResponse:
    """Update permitted lifecycle metadata (name, status, recommended_strategy_key, notes) on a ScheduleRun."""
    run = get_org_scoped_resource(db, ScheduleRun, run_id, ctx.organization.id, resource_name="Schedule run")
    fields_set = payload.model_fields_set
    changed_fields: list[str] = []

    if run.status == "archived":
        # Preserve archived runs as immutable historical records; reject non-status mutations.
        if (
            ("status" in fields_set and payload.status is not None and payload.status != "archived")
            or ("name" in fields_set and payload.name is not None and payload.name != run.name)
            or (
                "recommended_strategy_key" in fields_set
                and payload.recommended_strategy_key != run.recommended_strategy_key
            )
            or ("notes" in fields_set and payload.notes != run.notes)
        ):
            raise PowerWiseAPIError(
                status_code=409,
                code="RUN_ARCHIVED",
                message="Archived schedule runs are read-only and cannot be modified.",
            )
        return get_schedule_run(db, ctx.organization.id, run.id)

    if "status" in fields_set and payload.status is not None and payload.status != run.status:
        _validate_run_status_transition(run.status, payload.status)
        run.status = payload.status
        changed_fields.append("status")

    if "name" in fields_set and payload.name is not None and payload.name != run.name:
        run.name = payload.name
        changed_fields.append("name")

    if "recommended_strategy_key" in fields_set and payload.recommended_strategy_key != run.recommended_strategy_key:
        if payload.recommended_strategy_key is not None:
            existing_alts = db.scalars(
                select(ScheduleAlternative).where(ScheduleAlternative.schedule_run_id == run.id)
            ).all()
            if existing_alts and payload.recommended_strategy_key not in {a.strategy_key for a in existing_alts}:
                raise PowerWiseAPIError(
                    status_code=400,
                    code="UNKNOWN_RECOMMENDED_STRATEGY",
                    message=(
                        f"Strategy '{payload.recommended_strategy_key}' does not match any persisted "
                        "alternative for this schedule run."
                    ),
                )
        run.recommended_strategy_key = payload.recommended_strategy_key
        changed_fields.append("recommended_strategy_key")

    if "notes" in fields_set and payload.notes != run.notes:
        run.notes = payload.notes
        changed_fields.append("notes")

    if not changed_fields:
        return get_schedule_run(db, ctx.organization.id, run.id)

    run.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="schedule_run.updated",
            entity_type="schedule_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Schedule run metadata updated.",
            changes_json={"updated_fields": sorted(changed_fields), "status": run.status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return get_schedule_run(db, ctx.organization.id, run.id)


# ---------------------------------------------------------------------------
# ScheduleAlternative services
# ---------------------------------------------------------------------------


def add_schedule_alternatives(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: ScheduleAlternativesBatchRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> list[ScheduleAlternativeResponse]:
    """Persist one or more strategy alternatives under an existing org-scoped ScheduleRun."""
    run = get_org_scoped_resource(db, ScheduleRun, run_id, ctx.organization.id, resource_name="Schedule run")
    try:
        created = _persist_alternatives(db, run, payload.alternatives, check_existing=True)
        record_audit_event(
            db,
            action="schedule_alternatives.persisted",
            entity_type="schedule_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Schedule alternatives persisted.",
            changes_json={
                "strategy_keys": [a.strategy_key for a in created],
                "count": len(created),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PowerWiseAPIError(
            status_code=409,
            code="DUPLICATE_STRATEGY_KEY",
            message="One or more schedule alternatives conflict with existing strategy keys for this run.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return [serialize_alternative(a, slot_count=0) for a in created]


def list_schedule_alternatives(
    db: Session,
    organization_id: str,
    run_id: str,
    *,
    strategy_key: str | None = None,
) -> list[ScheduleAlternativeResponse]:
    """List ScheduleAlternative rows scoped through their parent org-owned ScheduleRun."""
    run = get_org_scoped_resource(db, ScheduleRun, run_id, organization_id, resource_name="Schedule run")
    conditions: list[Any] = [ScheduleAlternative.schedule_run_id == run.id]
    if strategy_key is not None:
        conditions.append(ScheduleAlternative.strategy_key == strategy_key)
    rows = db.scalars(
        select(ScheduleAlternative)
        .where(*conditions)
        .order_by(ScheduleAlternative.is_recommended.desc(), ScheduleAlternative.strategy_key.asc())
    ).all()
    counts = _batch_slot_counts_by_alternative(db, [a.id for a in rows])
    return [serialize_alternative(a, slot_count=counts.get(a.id, 0)) for a in rows]


# ---------------------------------------------------------------------------
# ScheduleSlot services
# ---------------------------------------------------------------------------


def add_schedule_slots(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: ScheduleSlotsBatchRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ScheduleSlotsBatchResponse:
    """Bulk persist ScheduleSlot rows in bounded batches under an org-scoped ScheduleRun."""
    run = get_org_scoped_resource(db, ScheduleRun, run_id, ctx.organization.id, resource_name="Schedule run")
    try:
        persisted_count = _persist_slots_batched(db, run, payload.slots, check_existing=True)
        total_count = int(
            db.scalar(select(func.count(ScheduleSlot.id)).where(ScheduleSlot.schedule_run_id == run.id)) or 0
        )
        record_audit_event(
            db,
            action="schedule_slots.persisted",
            entity_type="schedule_run",
            entity_id=run.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Bulk schedule slots persisted.",
            changes_json={
                "persisted_count": persisted_count,
                "total_slot_count": total_count,
                "strategies": sorted({s.strategy_key for s in payload.slots}),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PowerWiseAPIError(
            status_code=409,
            code="DUPLICATE_SLOT_SEQUENCE",
            message="One or more schedule slots conflict with existing sequence indexes for this run.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return ScheduleSlotsBatchResponse(
        schedule_run_id=run.id,
        persisted_count=persisted_count,
        total_slot_count=total_count,
    )


def list_schedule_slots(
    db: Session,
    organization_id: str,
    run_id: str,
    *,
    strategy_key: str | None = None,
    alternative_id: str | None = None,
    production_order_id: str | None = None,
    equipment_id: str | None = None,
    tariff_band: str | None = None,
    is_backup_slot: bool | None = None,
    is_deadline_risk: bool | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 100,
) -> tuple[list[ScheduleSlotResponse], PaginationMeta]:
    """List paginated ScheduleSlot rows scoped through their parent org-owned ScheduleRun."""
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    run = get_org_scoped_resource(db, ScheduleRun, run_id, organization_id, resource_name="Schedule run")

    if alternative_id is not None:
        _load_run_alternative_or_404(db, run.id, alternative_id)
    if production_order_id is not None:
        get_org_scoped_resource(
            db,
            ProductionOrder,
            production_order_id,
            organization_id,
            resource_name="Production order",
            allow_archived=True,
        )
    if equipment_id is not None:
        get_org_scoped_resource(
            db, Equipment, equipment_id, organization_id, resource_name="Equipment", allow_archived=True
        )

    conditions: list[Any] = [ScheduleSlot.schedule_run_id == run.id]
    if strategy_key is not None:
        conditions.append(ScheduleSlot.strategy_key == strategy_key)
    if alternative_id is not None:
        conditions.append(ScheduleSlot.alternative_id == alternative_id)
    if production_order_id is not None:
        conditions.append(ScheduleSlot.production_order_id == production_order_id)
    if equipment_id is not None:
        conditions.append(ScheduleSlot.equipment_id == equipment_id)
    if tariff_band is not None:
        conditions.append(ScheduleSlot.tariff_band == tariff_band)
    if is_backup_slot is not None:
        conditions.append(ScheduleSlot.is_backup_slot.is_(is_backup_slot))
    if is_deadline_risk is not None:
        conditions.append(ScheduleSlot.is_deadline_risk.is_(is_deadline_risk))
    if norm_start is not None:
        conditions.append(ScheduleSlot.starts_at >= norm_start)
    if norm_end is not None:
        conditions.append(ScheduleSlot.ends_at <= norm_end)

    total = int(db.scalar(select(func.count(ScheduleSlot.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(ScheduleSlot)
        .where(*conditions)
        .order_by(ScheduleSlot.strategy_key.asc(), ScheduleSlot.sequence_index.asc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_slot(s) for s in rows], build_pagination_meta(page, page_size, total)


# ---------------------------------------------------------------------------
# BusinessImpactComparison services
# ---------------------------------------------------------------------------


def create_impact_comparison(
    db: Session,
    ctx: OrganizationContext,
    run_id: str,
    payload: BusinessImpactComparisonCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> BusinessImpactComparisonResponse:
    """Persist a BusinessImpactComparison estimate (is_realized_actual strictly False)."""
    run = get_org_scoped_resource(db, ScheduleRun, run_id, ctx.organization.id, resource_name="Schedule run")
    _assert_run_accepts_results(run)

    baseline_alt = (
        _load_run_alternative_or_404(db, run.id, payload.baseline_alternative_id)
        if payload.baseline_alternative_id is not None
        else None
    )
    recommended_alt = (
        _load_run_alternative_or_404(db, run.id, payload.recommended_alternative_id)
        if payload.recommended_alternative_id is not None
        else None
    )

    comp = BusinessImpactComparison(
        organization_id=ctx.organization.id,
        schedule_run_id=run.id,
        baseline_alternative_id=baseline_alt.id if baseline_alt is not None else None,
        recommended_alternative_id=recommended_alt.id if recommended_alt is not None else None,
        baseline_label=payload.baseline_label,
        recommended_label=payload.recommended_label,
        currency_code=payload.currency_code,
        estimated_cost_delta=payload.estimated_cost_delta,
        estimated_cost_delta_pct=payload.estimated_cost_delta_pct,
        estimated_peak_kw_delta=payload.estimated_peak_kw_delta,
        estimated_peak_kw_delta_pct=payload.estimated_peak_kw_delta_pct,
        estimated_downtime_min_delta=payload.estimated_downtime_min_delta,
        estimated_energy_kwh_delta=payload.estimated_energy_kwh_delta,
        is_realized_actual=False,
        estimation_method=payload.estimation_method,
        assumptions_json=payload.assumptions_json,
    )
    try:
        db.add(comp)
        db.flush()
        record_audit_event(
            db,
            action="business_impact_comparison.created",
            entity_type="business_impact_comparison",
            entity_id=comp.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=run.facility_id,
            summary="Estimated business impact comparison persisted (non-actual).",
            changes_json={
                "schedule_run_id": run.id,
                "baseline_label": comp.baseline_label,
                "recommended_label": comp.recommended_label,
                "currency_code": comp.currency_code,
                "is_realized_actual": False,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return serialize_impact_comparison(comp)


def list_impact_comparisons_for_run(
    db: Session,
    organization_id: str,
    run_id: str,
    *,
    currency_code: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[BusinessImpactComparisonResponse], PaginationMeta]:
    """List paginated BusinessImpactComparison records for a single org-scoped ScheduleRun."""
    run = get_org_scoped_resource(db, ScheduleRun, run_id, organization_id, resource_name="Schedule run")
    conditions: list[Any] = [
        BusinessImpactComparison.organization_id == organization_id,
        BusinessImpactComparison.schedule_run_id == run.id,
    ]
    if currency_code is not None:
        conditions.append(BusinessImpactComparison.currency_code == currency_code.strip().upper())

    total = int(db.scalar(select(func.count(BusinessImpactComparison.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(BusinessImpactComparison)
        .where(*conditions)
        .order_by(BusinessImpactComparison.created_at.desc(), BusinessImpactComparison.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_impact_comparison(c) for c in rows], build_pagination_meta(page, page_size, total)


def list_impact_comparisons(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    schedule_run_id: str | None = None,
    currency_code: str | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[BusinessImpactComparisonResponse], PaginationMeta]:
    """List paginated BusinessImpactComparison records strictly scoped to organization_id."""
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(
            db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True
        )
    if schedule_run_id is not None:
        get_org_scoped_resource(
            db, ScheduleRun, schedule_run_id, organization_id, resource_name="Schedule run"
        )

    conditions: list[Any] = [BusinessImpactComparison.organization_id == organization_id]
    if schedule_run_id is not None:
        conditions.append(BusinessImpactComparison.schedule_run_id == schedule_run_id)
    if currency_code is not None:
        conditions.append(BusinessImpactComparison.currency_code == currency_code.strip().upper())
    if norm_start is not None:
        conditions.append(BusinessImpactComparison.created_at >= norm_start)
    if norm_end is not None:
        conditions.append(BusinessImpactComparison.created_at <= norm_end)

    count_stmt = select(func.count(BusinessImpactComparison.id))
    data_stmt = select(BusinessImpactComparison)
    if facility_id is not None:
        count_stmt = count_stmt.join(
            ScheduleRun, ScheduleRun.id == BusinessImpactComparison.schedule_run_id
        )
        data_stmt = data_stmt.join(
            ScheduleRun, ScheduleRun.id == BusinessImpactComparison.schedule_run_id
        )
        conditions.append(ScheduleRun.organization_id == organization_id)
        conditions.append(ScheduleRun.facility_id == facility_id)

    total = int(db.scalar(count_stmt.where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        data_stmt.where(*conditions)
        .order_by(BusinessImpactComparison.created_at.desc(), BusinessImpactComparison.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_impact_comparison(c) for c in rows], build_pagination_meta(page, page_size, total)
