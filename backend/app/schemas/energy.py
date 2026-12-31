"""Pydantic schemas for EnergyRecord CRUD and Energy Analytics endpoints (Phase 4.3.4)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import PaginationMeta

EnergyDataOrigin = Literal["observed_upload", "manual_entry", "imported_backup", "estimated"]
EnergyCostOrigin = Literal[
    "observed_upload",
    "computed_from_tariff",
    "manual_entry",
    "estimated",
    "missing",
]
EnergyDisruptionStatus = Literal[
    "normal",
    "planned_outage",
    "unplanned_outage",
    "load_shedding",
    "voltage_sag",
    "brownout",
    "blackout",
    "disrupted",
    "backup_active",
    "unknown",
]
TimeSeriesInterval = Literal["hourly", "daily", "weekly", "monthly"]
PeakDemandSource = Literal["measured"]


class EnergyRecordCreateRequest(BaseModel):
    """Create a manual or estimated EnergyRecord observation linked to an org-scoped dataset."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    dataset_id: str = Field(..., min_length=1, max_length=36)
    equipment_id: str | None = Field(default=None, min_length=1, max_length=36)
    shift_id: str | None = Field(default=None, min_length=1, max_length=36)
    energy_source_id: str | None = Field(default=None, min_length=1, max_length=36)
    tariff_id: str | None = Field(default=None, min_length=1, max_length=36)
    production_order_ref_id: str | None = Field(default=None, min_length=1, max_length=36)

    recorded_at: datetime
    energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    demand_kw: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    production_output: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    energy_source_label: str | None = Field(default=None, max_length=120)
    grid_disruption_status: EnergyDisruptionStatus | None = None
    is_disruption_event: bool = False
    disruption_duration_min: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    downtime_duration_min: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    lost_production_units: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    backup_energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    backup_energy_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    production_order_code: str | None = Field(default=None, max_length=120)
    production_deadline: datetime | None = None
    equipment_label: str | None = Field(default=None, max_length=160)
    shift_label: str | None = Field(default=None, max_length=80)
    operational_category: str | None = Field(default=None, max_length=120)
    tariff_rate: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    energy_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    # Only non-upload origins are permitted on manual API creation.
    data_origin: Literal["manual_entry", "estimated"] = "manual_entry"
    is_interpolated: bool = False


class EnergyRecordUpdateRequest(BaseModel):
    """Correct permitted fields on non-imported (manual/estimated) EnergyRecord observations."""

    model_config = ConfigDict(extra="forbid")

    equipment_id: str | None = Field(default=None, min_length=1, max_length=36)
    shift_id: str | None = Field(default=None, min_length=1, max_length=36)
    energy_source_id: str | None = Field(default=None, min_length=1, max_length=36)
    tariff_id: str | None = Field(default=None, min_length=1, max_length=36)
    production_order_ref_id: str | None = Field(default=None, min_length=1, max_length=36)

    recorded_at: datetime | None = None
    energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    demand_kw: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    production_output: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    energy_source_label: str | None = Field(default=None, max_length=120)
    grid_disruption_status: EnergyDisruptionStatus | None = None
    is_disruption_event: bool | None = None
    disruption_duration_min: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    downtime_duration_min: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    lost_production_units: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    backup_energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    backup_energy_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    production_order_code: str | None = Field(default=None, max_length=120)
    production_deadline: datetime | None = None
    equipment_label: str | None = Field(default=None, max_length=160)
    shift_label: str | None = Field(default=None, max_length=80)
    operational_category: str | None = Field(default=None, max_length=120)
    tariff_rate: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    energy_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    is_interpolated: bool | None = None

    @model_validator(mode="after")
    def _ensure_at_least_one_field(self) -> "EnergyRecordUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class EnergyRecordResponse(BaseModel):
    """Canonical serialized EnergyRecord preserving provenance fields."""

    id: str
    organization_id: str
    facility_id: str
    dataset_id: str
    equipment_id: str | None = None
    shift_id: str | None = None
    energy_source_id: str | None = None
    tariff_id: str | None = None
    production_order_ref_id: str | None = None
    row_index: int
    record_hash: str | None = None
    recorded_at: datetime
    energy_kwh: Decimal | None = None
    demand_kw: Decimal | None = None
    production_output: Decimal | None = None
    energy_source_label: str | None = None
    grid_disruption_status: str | None = None
    is_disruption_event: bool
    disruption_duration_min: Decimal | None = None
    downtime_duration_min: Decimal | None = None
    lost_production_units: Decimal | None = None
    backup_energy_kwh: Decimal | None = None
    backup_energy_cost: Decimal | None = None
    production_order_code: str | None = None
    production_deadline: datetime | None = None
    equipment_label: str | None = None
    shift_label: str | None = None
    operational_category: str | None = None
    tariff_rate: Decimal | None = None
    energy_cost: Decimal | None = None
    data_origin: EnergyDataOrigin
    energy_cost_origin: EnergyCostOrigin
    is_interpolated: bool
    raw_row_json: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class EnergyRecordListResponse(BaseModel):
    """Paginated EnergyRecord list response."""

    items: list[EnergyRecordResponse]
    meta: PaginationMeta


class OperationalDisruptionSummary(BaseModel):
    """Disruption event totals derived strictly from non-archived GridDisruptionEvent rows."""

    event_count: int = Field(ge=0)
    total_duration_minutes: Decimal | None = None
    events_with_duration_count: int = Field(ge=0)


class CurrencyCostSummary(BaseModel):
    """Backup energy cost totals isolated to a single currency_code (no FX conversion)."""

    currency_code: str
    total_cost: Decimal | None = None
    record_count: int = Field(ge=0)
    records_with_cost_count: int = Field(ge=0)
    missing_cost_count: int = Field(ge=0)
    cost_origin_counts: dict[str, int] = Field(default_factory=dict)


class CurrencyLossSummary(BaseModel):
    """Downtime estimated financial loss totals isolated to a single currency_code (no FX conversion)."""

    currency_code: str
    total_estimated_financial_loss: Decimal | None = None
    record_count: int = Field(ge=0)
    records_with_financial_loss_count: int = Field(ge=0)
    missing_financial_loss_count: int = Field(ge=0)


class OperationalBackupSummary(BaseModel):
    """Backup energy totals derived strictly from BackupEnergyLog rows.

    Energy consumption (kWh) is aggregated independently from monetary costs.
    Monetary costs are grouped by currency_code and never summed across currencies.
    """

    log_count: int = Field(ge=0)
    total_energy_kwh: Decimal | None = None
    logs_with_cost_count: int = Field(ge=0)
    missing_cost_count: int = Field(ge=0)
    cost_origin_counts: dict[str, int] = Field(default_factory=dict)
    costs_by_currency: list[CurrencyCostSummary] = Field(default_factory=list)


class OperationalDowntimeSummary(BaseModel):
    """Downtime totals derived strictly from DowntimeRecord rows.

    Durations and lost production units are aggregated independently from monetary losses.
    Estimated financial losses are grouped by currency_code and never summed across currencies.
    """

    record_count: int = Field(ge=0)
    total_duration_minutes: Decimal | None = None
    total_lost_production_units: Decimal | None = None
    records_with_lost_units_count: int = Field(ge=0)
    records_with_financial_loss_count: int = Field(ge=0)
    missing_financial_loss_count: int = Field(ge=0)
    financial_loss_by_currency: list[CurrencyLossSummary] = Field(default_factory=list)


class EnergyAnalyticsSummaryResponse(BaseModel):
    """Descriptive energy analytics summary distinguishing missing values from zeros."""

    organization_id: str
    facility_id: str | None = None
    dataset_id: str | None = None
    equipment_id: str | None = None
    energy_source_id: str | None = None
    shift_id: str | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None

    record_count: int = Field(ge=0)
    valid_energy_count: int = Field(ge=0)
    valid_demand_count: int = Field(ge=0)
    valid_production_count: int = Field(ge=0)
    valid_cost_count: int = Field(ge=0)
    valid_tariff_count: int = Field(ge=0)
    paired_intensity_count: int = Field(ge=0)

    total_energy_kwh: Decimal | None = None
    avg_energy_kwh: Decimal | None = None
    min_energy_kwh: Decimal | None = None
    max_energy_kwh: Decimal | None = None
    total_production_output: Decimal | None = None
    total_energy_cost: Decimal | None = None
    avg_tariff_rate: Decimal | None = None
    energy_intensity_kwh_per_unit: Decimal | None = None
    peak_demand_kw: Decimal | None = None
    peak_demand_source: PeakDemandSource | None = None

    # Embedded CSV-column summaries on energy_records (kept separate from operational tables)
    energy_record_disruption_count: int | None = None
    energy_record_disruption_minutes: Decimal | None = None
    energy_record_backup_kwh: Decimal | None = None
    energy_record_backup_cost: Decimal | None = None
    energy_record_downtime_minutes: Decimal | None = None
    energy_record_lost_units: Decimal | None = None

    data_origin_counts: dict[str, int] = Field(default_factory=dict)
    cost_origin_counts: dict[str, int] = Field(default_factory=dict)

    # Separate operational table summaries (never double-counted with energy_records CSV fields)
    disruption_events_summary: OperationalDisruptionSummary
    backup_energy_logs_summary: OperationalBackupSummary
    downtime_records_summary: OperationalDowntimeSummary


class EnergyTimeSeriesPoint(BaseModel):
    """Single aggregated time bucket preserving None for absent measurements."""

    bucket: str
    record_count: int = Field(ge=0)
    total_energy_kwh: Decimal | None = None
    avg_energy_kwh: Decimal | None = None
    peak_demand_kw: Decimal | None = None
    total_energy_cost: Decimal | None = None
    total_production_output: Decimal | None = None
    energy_intensity_kwh_per_unit: Decimal | None = None


class EnergyTimeSeriesResponse(BaseModel):
    """Aggregated time-series response for descriptive analytics."""

    organization_id: str
    interval: TimeSeriesInterval
    truncated: bool = False
    points: list[EnergyTimeSeriesPoint]


class EnergyBreakdownItem(BaseModel):
    """Grouped energy metrics by equipment or energy source."""

    key: str
    label: str
    reference_id: str | None = None
    record_count: int = Field(ge=0)
    total_energy_kwh: Decimal | None = None
    total_energy_cost: Decimal | None = None
    total_production_output: Decimal | None = None
    peak_demand_kw: Decimal | None = None
    energy_intensity_kwh_per_unit: Decimal | None = None
    valid_cost_count: int = Field(ge=0)
    cost_origin_counts: dict[str, int] = Field(default_factory=dict)


class EnergyBreakdownsResponse(BaseModel):
    """Equipment-wise and energy-source-wise descriptive energy breakdowns."""

    organization_id: str
    by_equipment: list[EnergyBreakdownItem]
    by_energy_source: list[EnergyBreakdownItem]


class EnergyAnalyticsSnapshotResponse(BaseModel):
    """Read-only serializer for existing EnergyAnalyticsSnapshot rows."""

    id: str
    organization_id: str
    facility_id: str
    dataset_id: str
    computed_by_user_id: str | None = None
    snapshot_key: str
    period_start: datetime | None = None
    period_end: datetime | None = None
    total_energy_kwh: Decimal | None = None
    average_energy_kwh: Decimal | None = None
    peak_demand_kw: Decimal | None = None
    total_energy_cost: Decimal | None = None
    total_backup_energy_kwh: Decimal | None = None
    total_backup_cost: Decimal | None = None
    total_disruption_minutes: Decimal | None = None
    total_downtime_minutes: Decimal | None = None
    total_lost_units: Decimal | None = None
    filters_json: dict[str, Any] | None = None
    breakdown_json: dict[str, Any] | None = None
    computed_at: datetime
    created_at: datetime
    updated_at: datetime


class EnergyAnalyticsSnapshotListResponse(BaseModel):
    """Paginated read-only list of EnergyAnalyticsSnapshot records."""

    items: list[EnergyAnalyticsSnapshotResponse]
    meta: PaginationMeta
