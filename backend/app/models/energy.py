"""Domain B — Energy sources, equipment, shifts, tariffs, demand limits, and datasets."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import (
    AVAILABILITY_STATUSES,
    DATASET_CATEGORIES,
    ENERGY_UNITS,
    JSONDoc,
    REVIEW_STATUSES,
    SoftArchiveMixin,
    TARIFF_BANDS,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    in_values,
)

ENERGY_SOURCE_TYPES: tuple[str, ...] = (
    "grid",
    "diesel_generator",
    "gas_generator",
    "solar",
    "battery_storage",
    "hybrid",
    "other",
)
TARIFF_STRUCTURES: tuple[str, ...] = ("flat", "tou", "tiered", "demand_plus_energy", "backup")
UPLOAD_STATUSES: tuple[str, ...] = ("pending", "validated", "imported", "failed", "rejected")
DATA_ORIGINS: tuple[str, ...] = ("observed_upload", "manual_entry", "imported_backup", "estimated")
COST_ORIGINS: tuple[str, ...] = (
    "observed_upload",
    "computed_from_tariff",
    "manual_entry",
    "estimated",
    "missing",
)
DISRUPTION_STATUSES: tuple[str, ...] = (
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
)


class EnergySource(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Facility energy supply source (grid, generator, solar, battery, hybrid)."""

    __tablename__ = "energy_sources"
    __table_args__ = (
        UniqueConstraint("facility_id", "code", name="uq_energy_sources_facility_id_code"),
        CheckConstraint(in_values("source_type", ENERGY_SOURCE_TYPES), name="source_type_valid"),
        CheckConstraint(
            "rated_capacity_kw IS NULL OR rated_capacity_kw >= 0",
            name="rated_capacity_non_negative",
        ),
        CheckConstraint(
            "emission_factor_kg_per_kwh IS NULL OR emission_factor_kg_per_kwh >= 0",
            name="emission_factor_non_negative",
        ),
        Index("ix_energy_sources_organization_id", "organization_id"),
        Index("ix_energy_sources_facility_id", "facility_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="grid")
    is_backup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rated_capacity_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    fuel_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    emission_factor_kg_per_kwh: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class Equipment(UUIDPrimaryKeyMixin, TimestampMixin, SoftArchiveMixin, Base):
    """Production machine, line, or energy-consuming asset within a facility."""

    __tablename__ = "equipment"
    __table_args__ = (
        UniqueConstraint("facility_id", "name", name="uq_equipment_facility_id_name"),
        CheckConstraint(
            in_values("availability_status", AVAILABILITY_STATUSES),
            name="availability_status_valid",
        ),
        CheckConstraint(
            "rated_power_kw IS NULL OR rated_power_kw >= 0",
            name="rated_power_non_negative",
        ),
        CheckConstraint(
            "max_capacity_units_per_hr IS NULL OR max_capacity_units_per_hr >= 0",
            name="max_capacity_non_negative",
        ),
        Index("ix_equipment_organization_id", "organization_id"),
        Index("ix_equipment_facility_id", "facility_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    asset_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    production_line: Mapped[str | None] = mapped_column(String(120), nullable=True)
    rated_power_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    max_capacity_units_per_hr: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    availability_status: Mapped[str] = mapped_column(String(24), nullable=False, default="available")
    is_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)


class ProductionShift(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Named factory shift window used for energy attribution and scheduling."""

    __tablename__ = "production_shifts"
    __table_args__ = (
        UniqueConstraint("facility_id", "name", name="uq_production_shifts_facility_id_name"),
        CheckConstraint("tariff_multiplier > 0", name="tariff_multiplier_positive"),
        Index("ix_production_shifts_organization_id", "organization_id"),
        Index("ix_production_shifts_facility_id", "facility_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    start_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    end_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    crosses_midnight: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tariff_multiplier: Mapped[Decimal] = mapped_column(
        Numeric(8, 4), nullable=False, default=Decimal("1.0000")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ElectricityTariff(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Electricity tariff schedule and rate metadata (flat, TOU, tiered, backup)."""

    __tablename__ = "electricity_tariffs"
    __table_args__ = (
        CheckConstraint(in_values("tariff_structure", TARIFF_STRUCTURES), name="structure_valid"),
        CheckConstraint(in_values("tariff_band", TARIFF_BANDS), name="band_valid"),
        CheckConstraint("base_rate_per_kwh >= 0", name="base_rate_non_negative"),
        CheckConstraint(
            "peak_rate_per_kwh IS NULL OR peak_rate_per_kwh >= 0",
            name="peak_rate_non_negative",
        ),
        CheckConstraint(
            "off_peak_rate_per_kwh IS NULL OR off_peak_rate_per_kwh >= 0",
            name="off_peak_rate_non_negative",
        ),
        CheckConstraint(
            "demand_charge_per_kw IS NULL OR demand_charge_per_kw >= 0",
            name="demand_charge_non_negative",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="effective_window_valid",
        ),
        CheckConstraint(
            "tou_peak_start_hour IS NULL OR (tou_peak_start_hour >= 0 AND tou_peak_start_hour <= 23)",
            name="tou_start_valid",
        ),
        CheckConstraint(
            "tou_peak_end_hour IS NULL OR (tou_peak_end_hour >= 0 AND tou_peak_end_hour <= 23)",
            name="tou_end_valid",
        ),
        Index("ix_electricity_tariffs_organization_id", "organization_id"),
        Index("ix_electricity_tariffs_facility_id", "facility_id"),
        Index("ix_electricity_tariffs_effective_from", "effective_from"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    utility_provider: Mapped[str | None] = mapped_column(String(160), nullable=True)
    tariff_structure: Mapped[str] = mapped_column(String(32), nullable=False, default="flat")
    tariff_band: Mapped[str] = mapped_column(String(16), nullable=False, default="Flat")
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    base_rate_per_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    peak_rate_per_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    off_peak_rate_per_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    demand_charge_per_kw: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    tou_peak_start_hour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tou_peak_end_hour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class DemandLimit(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Contracted or operational peak demand threshold for a facility or asset."""

    __tablename__ = "demand_limits"
    __table_args__ = (
        CheckConstraint("limit_kw > 0", name="limit_kw_positive"),
        CheckConstraint(
            "warning_threshold_pct IS NULL OR (warning_threshold_pct > 0 AND warning_threshold_pct <= 100)",
            name="warning_pct_range",
        ),
        CheckConstraint(
            "penalty_rate_per_kw IS NULL OR penalty_rate_per_kw >= 0",
            name="penalty_rate_non_negative",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="effective_window_valid",
        ),
        Index("ix_demand_limits_organization_id", "organization_id"),
        Index("ix_demand_limits_facility_id", "facility_id"),
        Index("ix_demand_limits_equipment_id", "equipment_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    equipment_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("equipment.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    limit_kw: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    warning_threshold_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    penalty_rate_per_kw: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Dataset(UUIDPrimaryKeyMixin, TimestampMixin, SoftArchiveMixin, Base):
    """Uploaded or manually registered operational dataset (allows header-only record_count=0)."""

    __tablename__ = "datasets"
    __table_args__ = (
        CheckConstraint(in_values("category", DATASET_CATEGORIES), name="category_valid"),
        CheckConstraint(in_values("review_status", REVIEW_STATUSES), name="review_status_valid"),
        CheckConstraint(in_values("energy_unit", ENERGY_UNITS), name="energy_unit_valid"),
        CheckConstraint("record_count >= 0", name="record_count_non_negative"),
        CheckConstraint(
            "period_end IS NULL OR period_start IS NULL OR period_end >= period_start",
            name="period_window_valid",
        ),
        Index("ix_datasets_organization_id", "organization_id"),
        Index("ix_datasets_facility_id", "facility_id"),
        Index("ix_datasets_review_status", "review_status"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uploaded_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="combined")
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_review")
    energy_unit: Mapped[str] = mapped_column(String(8), nullable=False, default="kWh")
    record_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    column_schema_json: Mapped[list[str] | None] = mapped_column(JSONDoc, nullable=True)
    column_mapping_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    validation_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    upload_history: Mapped[list[DatasetUploadHistory]] = relationship(back_populates="dataset")
    records: Mapped[list[EnergyRecord]] = relationship(back_populates="dataset")


class DatasetUploadHistory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable audit record for each dataset file upload or ingestion attempt."""

    __tablename__ = "dataset_upload_history"
    __table_args__ = (
        CheckConstraint(in_values("upload_status", UPLOAD_STATUSES), name="upload_status_valid"),
        CheckConstraint("rows_total >= 0", name="rows_total_non_negative"),
        CheckConstraint("rows_imported >= 0", name="rows_imported_non_negative"),
        CheckConstraint("rows_rejected >= 0", name="rows_rejected_non_negative"),
        CheckConstraint(
            "file_size_bytes IS NULL OR file_size_bytes >= 0",
            name="file_size_non_negative",
        ),
        Index("ix_dataset_upload_history_organization_id", "organization_id"),
        Index("ix_dataset_upload_history_dataset_id", "dataset_id"),
        Index("ix_dataset_upload_history_uploaded_at", "uploaded_at"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    dataset_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("datasets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uploaded_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    upload_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_imported: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    dataset: Mapped[Dataset] = relationship(back_populates="upload_history")


class EnergyRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Time-series energy/production row matching the full 18-column frontend CSV schema."""

    __tablename__ = "energy_records"
    __table_args__ = (
        UniqueConstraint("dataset_id", "row_index", name="uq_energy_records_dataset_id_row_index"),
        CheckConstraint("row_index >= 0", name="row_index_non_negative"),
        CheckConstraint("energy_kwh IS NULL OR energy_kwh >= 0", name="energy_kwh_non_negative"),
        CheckConstraint("demand_kw IS NULL OR demand_kw >= 0", name="demand_kw_non_negative"),
        CheckConstraint(
            "production_output IS NULL OR production_output >= 0",
            name="production_output_non_negative",
        ),
        CheckConstraint(
            "disruption_duration_min IS NULL OR disruption_duration_min >= 0",
            name="disruption_dur_non_negative",
        ),
        CheckConstraint(
            "downtime_duration_min IS NULL OR downtime_duration_min >= 0",
            name="downtime_dur_non_negative",
        ),
        CheckConstraint(
            "lost_production_units IS NULL OR lost_production_units >= 0",
            name="lost_units_non_negative",
        ),
        CheckConstraint(
            "backup_energy_kwh IS NULL OR backup_energy_kwh >= 0",
            name="backup_kwh_non_negative",
        ),
        CheckConstraint(
            "backup_energy_cost IS NULL OR backup_energy_cost >= 0",
            name="backup_cost_non_negative",
        ),
        CheckConstraint("tariff_rate IS NULL OR tariff_rate >= 0", name="tariff_rate_non_negative"),
        CheckConstraint("energy_cost IS NULL OR energy_cost >= 0", name="energy_cost_non_negative"),
        CheckConstraint(in_values("data_origin", DATA_ORIGINS), name="data_origin_valid"),
        CheckConstraint(
            in_values("energy_cost_origin", COST_ORIGINS),
            name="energy_cost_origin_valid",
        ),
        CheckConstraint(
            "grid_disruption_status IS NULL OR "
            + in_values("grid_disruption_status", DISRUPTION_STATUSES),
            name="grid_disruption_status_valid",
        ),
        Index("ix_energy_records_organization_id", "organization_id"),
        Index("ix_energy_records_facility_id_recorded_at", "facility_id", "recorded_at"),
        Index("ix_energy_records_dataset_id_recorded_at", "dataset_id", "recorded_at"),
        Index("ix_energy_records_equipment_id", "equipment_id"),
        Index("ix_energy_records_shift_id", "shift_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    dataset_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("datasets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    equipment_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("equipment.id", ondelete="SET NULL"),
        nullable=True,
    )
    shift_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("production_shifts.id", ondelete="SET NULL"),
        nullable=True,
    )
    energy_source_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("energy_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    tariff_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("electricity_tariffs.id", ondelete="SET NULL"),
        nullable=True,
    )
    production_order_ref_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("production_orders.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Row position & deduplication metadata
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    record_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Core 18-column frontend CSV fields
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Nullable to support category='production' CSV datasets that omit energy consumption
    energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    demand_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    production_output: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    energy_source_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    grid_disruption_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_disruption_event: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    disruption_duration_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    downtime_duration_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    lost_production_units: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    backup_energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    backup_energy_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    production_order_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    production_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    equipment_label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    shift_label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    operational_category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tariff_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    energy_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)

    # Provenance fields distinguishing observed vs estimated vs missing values
    data_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="observed_upload")
    energy_cost_origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default="observed_upload"
    )
    is_interpolated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raw_row_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)

    dataset: Mapped[Dataset] = relationship(back_populates="records")
