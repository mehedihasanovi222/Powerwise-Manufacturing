"""Domain E — Analytics snapshots, forecast runs/points, anomaly runs/events, and ML registry metadata."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import (
    ANOMALY_CLASSIFICATIONS,
    ANOMALY_DIRECTIONS,
    ANOMALY_SEVERITIES,
    JSONDoc,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    in_values,
)

MODEL_TASKS: tuple[str, ...] = ("demand_forecast", "anomaly_detection", "schedule_optimization")
MODEL_STATUSES: tuple[str, ...] = ("registered", "shadow", "active", "retired")
RESULT_ORIGINS: tuple[str, ...] = ("statistical_engine", "ml_model")
RUN_STATUSES: tuple[str, ...] = ("running", "completed", "failed")
FORECAST_INTERVALS: tuple[str, ...] = ("hourly", "daily", "weekly")


class MlModelRegistry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Metadata-only registry placeholder for future Stage 5 ML models (no ML implemented in Stage 4)."""

    __tablename__ = "ml_model_registry"
    __table_args__ = (
        UniqueConstraint(
            "model_key",
            "version",
            name="uq_ml_model_registry_model_key_version",
        ),
        CheckConstraint(in_values("task_type", MODEL_TASKS), name="task_type_valid"),
        CheckConstraint(in_values("status", MODEL_STATUSES), name="status_valid"),
        Index("ix_ml_model_registry_organization_id", "organization_id"),
        Index("ix_ml_model_registry_task_type_status", "task_type", "status"),
    )

    # Nullable for global/shared platform models in future stages
    organization_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    model_key: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[str] = mapped_column(String(48), nullable=False)
    task_type: Mapped[str] = mapped_column(String(40), nullable=False)
    algorithm_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="registered")
    metrics_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    hyperparameters_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    training_dataset_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class EnergyAnalyticsSnapshot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persisted KPI summary snapshot derived from a dataset over a chosen window."""

    __tablename__ = "energy_analytics_snapshots"
    __table_args__ = (
        CheckConstraint(
            "period_end IS NULL OR period_start IS NULL OR period_end >= period_start",
            name="period_window_valid",
        ),
        CheckConstraint(
            "total_energy_kwh IS NULL OR total_energy_kwh >= 0",
            name="total_energy_non_negative",
        ),
        CheckConstraint(
            "peak_demand_kw IS NULL OR peak_demand_kw >= 0",
            name="peak_demand_non_negative",
        ),
        CheckConstraint(
            "total_energy_cost IS NULL OR total_energy_cost >= 0",
            name="total_cost_non_negative",
        ),
        Index("ix_energy_analytics_snapshots_organization_id", "organization_id"),
        Index("ix_energy_analytics_snapshots_dataset_id", "dataset_id"),
        Index("ix_energy_analytics_snapshots_computed_at", "computed_at"),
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
    computed_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    snapshot_key: Mapped[str] = mapped_column(String(120), nullable=False)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    average_energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    peak_demand_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    total_energy_cost: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    total_backup_energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    total_backup_cost: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    total_disruption_minutes: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    total_downtime_minutes: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    total_lost_units: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    filters_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    breakdown_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ForecastRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Demand/energy forecast execution (statistical_engine in Stage 1–4, ml_model in Stage 5)."""

    __tablename__ = "forecast_runs"
    __table_args__ = (
        CheckConstraint(in_values("result_origin", RESULT_ORIGINS), name="result_origin_valid"),
        CheckConstraint(in_values("status", RUN_STATUSES), name="status_valid"),
        CheckConstraint(
            in_values("interval_granularity", FORECAST_INTERVALS),
            name="interval_granularity_valid",
        ),
        CheckConstraint("horizon_steps > 0", name="horizon_steps_positive"),
        CheckConstraint(
            "peak_risk_threshold_kw IS NULL OR peak_risk_threshold_kw > 0",
            name="peak_threshold_positive",
        ),
        Index("ix_forecast_runs_organization_id", "organization_id"),
        Index("ix_forecast_runs_dataset_id", "dataset_id"),
        Index("ix_forecast_runs_facility_id_created_at", "facility_id", "created_at"),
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
    model_registry_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("ml_model_registry.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    method_name: Mapped[str] = mapped_column(String(80), nullable=False, default="holt_linear")
    result_origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default="statistical_engine"
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    target_metric: Mapped[str] = mapped_column(String(32), nullable=False, default="energy_kwh")
    interval_granularity: Mapped[str] = mapped_column(String(16), nullable=False, default="daily")
    horizon_steps: Mapped[int] = mapped_column(Integer, nullable=False)
    peak_risk_threshold_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    parameters_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    summary_metrics_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)

    points: Mapped[list[ForecastPoint]] = relationship(
        back_populates="forecast_run",
        cascade="all, delete-orphan",
    )


class ForecastPoint(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Individual forecasted interval point with optional prediction bounds and peak-risk flag."""

    __tablename__ = "forecast_points"
    __table_args__ = (
        UniqueConstraint(
            "forecast_run_id",
            "step_index",
            name="uq_forecast_points_forecast_run_id_step_index",
        ),
        CheckConstraint("step_index >= 0", name="step_index_non_negative"),
        CheckConstraint("predicted_value >= 0", name="predicted_value_non_negative"),
        CheckConstraint(
            "lower_bound IS NULL OR upper_bound IS NULL OR upper_bound >= lower_bound",
            name="bounds_order_valid",
        ),
        Index("ix_forecast_points_forecast_run_id_target_timestamp", "forecast_run_id", "target_timestamp"),
    )

    forecast_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("forecast_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    target_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    predicted_value: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    lower_bound: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    upper_bound: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    is_peak_risk: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    peak_risk_level: Mapped[str | None] = mapped_column(String(24), nullable=True)

    forecast_run: Mapped[ForecastRun] = relationship(back_populates="points")


class AnomalyRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Anomaly detection execution (statistical_engine in Stage 1–4, ml_model in Stage 5)."""

    __tablename__ = "anomaly_runs"
    __table_args__ = (
        CheckConstraint(in_values("result_origin", RESULT_ORIGINS), name="result_origin_valid"),
        CheckConstraint(in_values("status", RUN_STATUSES), name="status_valid"),
        CheckConstraint("anomaly_count >= 0", name="anomaly_count_non_negative"),
        Index("ix_anomaly_runs_organization_id", "organization_id"),
        Index("ix_anomaly_runs_dataset_id", "dataset_id"),
        Index("ix_anomaly_runs_facility_id_created_at", "facility_id", "created_at"),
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
    model_registry_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("ml_model_registry.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    method_name: Mapped[str] = mapped_column(String(80), nullable=False, default="z_score")
    result_origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default="statistical_engine"
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    sensitivity_threshold: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    anomaly_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parameters_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    summary_metrics_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)

    events: Mapped[list[AnomalyEvent]] = relationship(
        back_populates="anomaly_run",
        cascade="all, delete-orphan",
    )


class AnomalyEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Detected anomaly event with operator review classification and notes."""

    __tablename__ = "anomaly_events"
    __table_args__ = (
        CheckConstraint(in_values("severity", ANOMALY_SEVERITIES), name="severity_valid"),
        CheckConstraint(in_values("direction", ANOMALY_DIRECTIONS), name="direction_valid"),
        CheckConstraint(
            in_values("classification", ANOMALY_CLASSIFICATIONS),
            name="classification_valid",
        ),
        Index("ix_anomaly_events_organization_id", "organization_id"),
        Index("ix_anomaly_events_anomaly_run_id", "anomaly_run_id"),
        Index("ix_anomaly_events_classification", "classification"),
        Index("ix_anomaly_events_detected_at", "detected_at"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    anomaly_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("anomaly_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    energy_record_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("energy_records.id", ondelete="SET NULL"),
        nullable=True,
    )
    equipment_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("equipment.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False, default="energy_kwh")
    observed_value: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    expected_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    deviation_score: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    deviation_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="Moderate")
    direction: Mapped[str] = mapped_column(String(8), nullable=False, default="high")

    # Operator review metadata (mirrors AnomalyDetectionPage classification tags)
    classification: Mapped[str] = mapped_column(String(32), nullable=False, default="Unclassified")
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    anomaly_run: Mapped[AnomalyRun] = relationship(back_populates="events")
