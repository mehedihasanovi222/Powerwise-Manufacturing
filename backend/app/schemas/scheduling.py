"""Pydantic schemas for ScheduleRun, ScheduleAlternative, ScheduleSlot, and BusinessImpactComparison APIs (Phase 4.3.6)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import PaginationMeta

ScheduleMode = Literal["single_order", "multi_order_queue"]
ScheduleRunStatus = Literal["draft", "completed", "approved", "archived"]
StrategyKey = Literal["earliest", "cost_min", "peak_smooth", "priority_queue"]
DeadlineRiskLevel = Literal["low", "medium", "high", "missed"]
TariffBand = Literal["Flat", "Off-Peak", "Mid-Peak", "On-Peak", "Backup", "Unset"]

MAX_SCHEDULE_ALTERNATIVES_PER_REQUEST = 10
MAX_SCHEDULE_SLOTS_PER_REQUEST = 5000
MAX_IMPACT_COMPARISONS_PER_REQUEST = 20

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def _normalize_currency(value: str) -> str:
    cleaned = value.strip().upper()
    if not _CURRENCY_RE.match(cleaned):
        raise ValueError("currency_code must be a 3-letter uppercase ISO currency code (e.g. USD).")
    return cleaned


def _strip_required(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be blank.")
    return cleaned


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


class ScheduleAlternativeInput(BaseModel):
    """Strategy comparison result to persist under a server-validated ScheduleRun."""

    model_config = ConfigDict(extra="forbid")

    strategy_key: StrategyKey
    label: str = Field(..., min_length=1, max_length=120)
    is_recommended: bool = False
    is_feasible: bool = True
    meets_deadline: bool = True
    deadline_risk_level: DeadlineRiskLevel = "low"
    estimated_energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_peak_kw: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_total_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    currency_code: str = Field(default="USD", min_length=3, max_length=3)
    estimated_start_at: datetime | None = None
    estimated_finish_at: datetime | None = None
    rationale: str | None = Field(default=None, max_length=4000)
    metrics_json: dict[str, Any] | None = None

    @field_validator("label")
    @classmethod
    def _clean_label(cls, v: str) -> str:
        return _strip_required(v, "label")

    @field_validator("currency_code")
    @classmethod
    def _clean_currency(cls, v: str) -> str:
        return _normalize_currency(v)

    @field_validator("rationale")
    @classmethod
    def _clean_rationale(cls, v: str | None) -> str | None:
        return _strip_optional(v)

    @model_validator(mode="after")
    def _validate_window(self) -> "ScheduleAlternativeInput":
        if self.estimated_start_at is not None and self.estimated_finish_at is not None:
            if self.estimated_finish_at < self.estimated_start_at:
                raise ValueError("estimated_finish_at must be greater than or equal to estimated_start_at.")
        return self


class ScheduleSlotInput(BaseModel):
    """Allocated hourly/time slot to persist under a server-validated ScheduleRun."""

    model_config = ConfigDict(extra="forbid")

    alternative_id: str | None = Field(default=None, min_length=1, max_length=36)
    production_order_id: str | None = Field(default=None, min_length=1, max_length=36)
    equipment_id: str | None = Field(default=None, min_length=1, max_length=36)
    shift_id: str | None = Field(default=None, min_length=1, max_length=36)
    strategy_key: StrategyKey
    sequence_index: int = Field(..., ge=0)
    starts_at: datetime
    ends_at: datetime
    planned_units: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    allocated_energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_peak_kw: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    tariff_band: TariffBand | None = None
    is_backup_slot: bool = False
    is_deadline_risk: bool = False
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _strip_optional(v)

    @model_validator(mode="after")
    def _validate_window(self) -> "ScheduleSlotInput":
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be strictly greater than starts_at.")
        return self


class BusinessImpactComparisonCreateRequest(BaseModel):
    """Persist signed estimated baseline-vs-recommended deltas (recommended - baseline).

    Never stores realized savings as actuals; is_realized_actual must always be False.
    """

    model_config = ConfigDict(extra="forbid")

    baseline_alternative_id: str | None = Field(default=None, min_length=1, max_length=36)
    recommended_alternative_id: str | None = Field(default=None, min_length=1, max_length=36)
    baseline_label: str = Field(..., min_length=1, max_length=120)
    recommended_label: str = Field(..., min_length=1, max_length=120)
    currency_code: str = Field(default="USD", min_length=3, max_length=3)
    estimated_cost_delta: Decimal | None = Field(default=None, max_digits=14, decimal_places=4)
    estimated_cost_delta_pct: Decimal | None = Field(default=None, max_digits=8, decimal_places=4)
    estimated_peak_kw_delta: Decimal | None = Field(default=None, max_digits=14, decimal_places=4)
    estimated_peak_kw_delta_pct: Decimal | None = Field(default=None, max_digits=8, decimal_places=4)
    estimated_downtime_min_delta: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    estimated_energy_kwh_delta: Decimal | None = Field(default=None, max_digits=14, decimal_places=4)
    is_realized_actual: Literal[False] = False
    estimation_method: str = Field(
        default="deterministic_schedule_comparison",
        min_length=1,
        max_length=64,
    )
    assumptions_json: dict[str, Any] | None = None

    @field_validator("baseline_label")
    @classmethod
    def _clean_baseline_label(cls, v: str) -> str:
        return _strip_required(v, "baseline_label")

    @field_validator("recommended_label")
    @classmethod
    def _clean_recommended_label(cls, v: str) -> str:
        return _strip_required(v, "recommended_label")

    @field_validator("estimation_method")
    @classmethod
    def _clean_method(cls, v: str) -> str:
        return _strip_required(v, "estimation_method")

    @field_validator("currency_code")
    @classmethod
    def _clean_currency(cls, v: str) -> str:
        return _normalize_currency(v)

    @model_validator(mode="after")
    def _validate_distinct_alternatives(self) -> "BusinessImpactComparisonCreateRequest":
        if (
            self.baseline_alternative_id is not None
            and self.recommended_alternative_id is not None
            and self.baseline_alternative_id == self.recommended_alternative_id
        ):
            raise ValueError("baseline_alternative_id and recommended_alternative_id must be different.")
        return self


class InlineBusinessImpactComparisonInput(BaseModel):
    """Inline business impact comparison supplied when creating a ScheduleRun."""

    model_config = ConfigDict(extra="forbid")

    baseline_strategy_key: StrategyKey | None = None
    recommended_strategy_key: StrategyKey | None = None
    baseline_label: str = Field(..., min_length=1, max_length=120)
    recommended_label: str = Field(..., min_length=1, max_length=120)
    currency_code: str = Field(default="USD", min_length=3, max_length=3)
    estimated_cost_delta: Decimal | None = Field(default=None, max_digits=14, decimal_places=4)
    estimated_cost_delta_pct: Decimal | None = Field(default=None, max_digits=8, decimal_places=4)
    estimated_peak_kw_delta: Decimal | None = Field(default=None, max_digits=14, decimal_places=4)
    estimated_peak_kw_delta_pct: Decimal | None = Field(default=None, max_digits=8, decimal_places=4)
    estimated_downtime_min_delta: Decimal | None = Field(default=None, max_digits=12, decimal_places=2)
    estimated_energy_kwh_delta: Decimal | None = Field(default=None, max_digits=14, decimal_places=4)
    is_realized_actual: Literal[False] = False
    estimation_method: str = Field(
        default="deterministic_schedule_comparison",
        min_length=1,
        max_length=64,
    )
    assumptions_json: dict[str, Any] | None = None

    @field_validator("baseline_label")
    @classmethod
    def _clean_baseline_label(cls, v: str) -> str:
        return _strip_required(v, "baseline_label")

    @field_validator("recommended_label")
    @classmethod
    def _clean_recommended_label(cls, v: str) -> str:
        return _strip_required(v, "recommended_label")

    @field_validator("estimation_method")
    @classmethod
    def _clean_method(cls, v: str) -> str:
        return _strip_required(v, "estimation_method")

    @field_validator("currency_code")
    @classmethod
    def _clean_currency(cls, v: str) -> str:
        return _normalize_currency(v)

    @model_validator(mode="after")
    def _validate_distinct_strategies(self) -> "InlineBusinessImpactComparisonInput":
        if (
            self.baseline_strategy_key is not None
            and self.recommended_strategy_key is not None
            and self.baseline_strategy_key == self.recommended_strategy_key
        ):
            raise ValueError("baseline_strategy_key and recommended_strategy_key must be different.")
        return self


class ScheduleRunCreateRequest(BaseModel):
    """Create a ScheduleRun with optional inline alternatives, slots, and impact comparisons."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    source_dataset_id: str | None = Field(default=None, min_length=1, max_length=36)
    forecast_run_id: str | None = Field(default=None, min_length=1, max_length=36)
    name: str = Field(..., min_length=1, max_length=200)
    mode: ScheduleMode = "single_order"
    status: ScheduleRunStatus = "completed"
    engine_version: str = Field(default="js-stage3", min_length=1, max_length=32)
    recommended_strategy_key: StrategyKey | None = None
    inputs_snapshot_json: dict[str, Any] | None = None
    notes: str | None = Field(default=None, max_length=4000)
    alternatives: list[ScheduleAlternativeInput] | None = Field(
        default=None, max_length=MAX_SCHEDULE_ALTERNATIVES_PER_REQUEST
    )
    slots: list[ScheduleSlotInput] | None = Field(default=None, max_length=MAX_SCHEDULE_SLOTS_PER_REQUEST)
    impact_comparisons: list[InlineBusinessImpactComparisonInput] | None = Field(
        default=None, max_length=MAX_IMPACT_COMPARISONS_PER_REQUEST
    )

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        return _strip_required(v, "name")

    @field_validator("engine_version")
    @classmethod
    def _clean_engine_version(cls, v: str) -> str:
        return _strip_required(v, "engine_version")

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _strip_optional(v)

    @model_validator(mode="after")
    def _validate_inline_consistency(self) -> "ScheduleRunCreateRequest":
        alt_keys: set[str] = set()
        if self.status == "archived" and (self.alternatives or self.slots or self.impact_comparisons):
            raise ValueError("Cannot attach alternatives, slots, or comparisons to an archived schedule run.")

        if self.alternatives is not None:
            recommended_count = 0
            recommended_alt_key: str | None = None
            for alt in self.alternatives:
                if alt.strategy_key in alt_keys:
                    raise ValueError(f"Duplicate strategy_key '{alt.strategy_key}' in alternatives payload.")
                alt_keys.add(alt.strategy_key)
                if alt.is_recommended:
                    recommended_count += 1
                    recommended_alt_key = alt.strategy_key
            if recommended_count > 1:
                raise ValueError("Only one alternative can be marked is_recommended=true per schedule run.")
            if (
                self.recommended_strategy_key is not None
                and self.alternatives
                and self.recommended_strategy_key not in alt_keys
            ):
                raise ValueError(
                    f"recommended_strategy_key '{self.recommended_strategy_key}' does not match any supplied alternative."
                )
            if (
                self.recommended_strategy_key is not None
                and recommended_alt_key is not None
                and self.recommended_strategy_key != recommended_alt_key
            ):
                raise ValueError(
                    f"recommended_strategy_key '{self.recommended_strategy_key}' conflicts with "
                    f"alternative '{recommended_alt_key}' marked is_recommended=true."
                )

        if self.slots is not None:
            seen_slots: set[tuple[str, int]] = set()
            for slot in self.slots:
                if slot.alternative_id is not None:
                    raise ValueError(
                        "Cannot specify alternative_id on inline slots during run creation; "
                        "matching alternatives are linked server-side by strategy_key."
                    )
                key = (slot.strategy_key, slot.sequence_index)
                if key in seen_slots:
                    raise ValueError(
                        f"Duplicate slot (strategy_key='{slot.strategy_key}', sequence_index={slot.sequence_index})."
                    )
                seen_slots.add(key)

        if self.impact_comparisons is not None:
            for comp in self.impact_comparisons:
                if comp.baseline_strategy_key is not None and comp.baseline_strategy_key not in alt_keys:
                    raise ValueError(
                        f"baseline_strategy_key '{comp.baseline_strategy_key}' does not match any supplied alternative."
                    )
                if comp.recommended_strategy_key is not None and comp.recommended_strategy_key not in alt_keys:
                    raise ValueError(
                        f"recommended_strategy_key '{comp.recommended_strategy_key}' does not match any supplied alternative."
                    )
        return self


class ScheduleRunUpdateRequest(BaseModel):
    """Update permitted lifecycle metadata on an existing ScheduleRun."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    status: ScheduleRunStatus | None = None
    recommended_strategy_key: StrategyKey | None = None
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _strip_required(v, "name")

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _strip_optional(v)

    @model_validator(mode="after")
    def _validate_non_nullable(self) -> "ScheduleRunUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        for required_col in ("name", "status"):
            if required_col in self.model_fields_set and getattr(self, required_col) is None:
                raise ValueError(f"{required_col} cannot be null.")
        return self


class ScheduleAlternativesBatchRequest(BaseModel):
    """Bulk persist strategy alternatives under an existing ScheduleRun."""

    model_config = ConfigDict(extra="forbid")

    alternatives: list[ScheduleAlternativeInput] = Field(
        ..., min_length=1, max_length=MAX_SCHEDULE_ALTERNATIVES_PER_REQUEST
    )

    @model_validator(mode="after")
    def _validate_unique_strategies(self) -> "ScheduleAlternativesBatchRequest":
        seen: set[str] = set()
        recommended_count = 0
        for alt in self.alternatives:
            if alt.strategy_key in seen:
                raise ValueError(f"Duplicate strategy_key '{alt.strategy_key}' in alternatives payload.")
            seen.add(alt.strategy_key)
            if alt.is_recommended:
                recommended_count += 1
        if recommended_count > 1:
            raise ValueError("Only one alternative can be marked is_recommended=true per request.")
        return self


class ScheduleSlotsBatchRequest(BaseModel):
    """Bulk persist schedule slots under an existing ScheduleRun."""

    model_config = ConfigDict(extra="forbid")

    slots: list[ScheduleSlotInput] = Field(..., min_length=1, max_length=MAX_SCHEDULE_SLOTS_PER_REQUEST)

    @model_validator(mode="after")
    def _validate_unique_slots(self) -> "ScheduleSlotsBatchRequest":
        seen: set[tuple[str, int]] = set()
        for slot in self.slots:
            key = (slot.strategy_key, slot.sequence_index)
            if key in seen:
                raise ValueError(
                    f"Duplicate slot (strategy_key='{slot.strategy_key}', sequence_index={slot.sequence_index})."
                )
            seen.add(key)
        return self


class ScheduleAlternativeResponse(BaseModel):
    """Serialized ScheduleAlternative row."""

    id: str
    schedule_run_id: str
    strategy_key: StrategyKey
    label: str
    is_recommended: bool
    is_feasible: bool
    meets_deadline: bool
    deadline_risk_level: DeadlineRiskLevel
    estimated_energy_kwh: Decimal | None = None
    estimated_peak_kw: Decimal | None = None
    estimated_total_cost: Decimal | None = None
    currency_code: str
    estimated_start_at: datetime | None = None
    estimated_finish_at: datetime | None = None
    rationale: str | None = None
    metrics_json: dict[str, Any] | None = None
    slot_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class ScheduleAlternativeListResponse(BaseModel):
    """List of ScheduleAlternative records for a ScheduleRun."""

    schedule_run_id: str
    items: list[ScheduleAlternativeResponse]


class ScheduleSlotResponse(BaseModel):
    """Serialized ScheduleSlot row."""

    id: str
    schedule_run_id: str
    alternative_id: str | None = None
    production_order_id: str | None = None
    equipment_id: str | None = None
    shift_id: str | None = None
    strategy_key: StrategyKey
    sequence_index: int
    starts_at: datetime
    ends_at: datetime
    planned_units: Decimal | None = None
    allocated_energy_kwh: Decimal | None = None
    estimated_peak_kw: Decimal | None = None
    estimated_cost: Decimal | None = None
    tariff_band: TariffBand | None = None
    is_backup_slot: bool
    is_deadline_risk: bool
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class ScheduleSlotListResponse(BaseModel):
    """Paginated list of ScheduleSlot records for a ScheduleRun."""

    schedule_run_id: str
    items: list[ScheduleSlotResponse]
    meta: PaginationMeta


class ScheduleSlotsBatchResponse(BaseModel):
    """Summary returned after persisting a batch of ScheduleSlot rows."""

    schedule_run_id: str
    persisted_count: int = Field(ge=0)
    total_slot_count: int = Field(ge=0)


class BusinessImpactComparisonResponse(BaseModel):
    """Serialized BusinessImpactComparison row (planning estimate, never realized actual)."""

    id: str
    organization_id: str
    schedule_run_id: str
    baseline_alternative_id: str | None = None
    recommended_alternative_id: str | None = None
    baseline_label: str
    recommended_label: str
    currency_code: str
    estimated_cost_delta: Decimal | None = None
    estimated_cost_delta_pct: Decimal | None = None
    estimated_peak_kw_delta: Decimal | None = None
    estimated_peak_kw_delta_pct: Decimal | None = None
    estimated_downtime_min_delta: Decimal | None = None
    estimated_energy_kwh_delta: Decimal | None = None
    is_realized_actual: bool
    estimation_method: str
    assumptions_json: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class BusinessImpactComparisonListResponse(BaseModel):
    """Paginated list of BusinessImpactComparison records."""

    items: list[BusinessImpactComparisonResponse]
    meta: PaginationMeta


class ScheduleRunResponse(BaseModel):
    """Serialized ScheduleRun metadata with child record counts."""

    id: str
    organization_id: str
    facility_id: str
    source_dataset_id: str | None = None
    forecast_run_id: str | None = None
    created_by_user_id: str | None = None
    name: str
    mode: ScheduleMode
    status: ScheduleRunStatus
    engine_version: str
    recommended_strategy_key: StrategyKey | None = None
    inputs_snapshot_json: dict[str, Any] | None = None
    notes: str | None = None
    alternative_count: int = Field(default=0, ge=0)
    slot_count: int = Field(default=0, ge=0)
    comparison_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class ScheduleRunListResponse(BaseModel):
    """Paginated list of ScheduleRun records."""

    items: list[ScheduleRunResponse]
    meta: PaginationMeta
