"""Domain F1 — Production scheduling runs, strategy alternatives, slots, and impact estimates."""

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
    JSONDoc,
    STRATEGY_KEYS,
    TARIFF_BANDS,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    in_values,
)

SCHEDULE_MODES: tuple[str, ...] = ("single_order", "multi_order_queue")
SCHEDULE_RUN_STATUSES: tuple[str, ...] = ("draft", "completed", "approved", "archived")
DEADLINE_RISK_LEVELS: tuple[str, ...] = ("low", "medium", "high", "missed")


class ScheduleRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persisted production scheduling run (single-order or multi-order queue)."""

    __tablename__ = "schedule_runs"
    __table_args__ = (
        CheckConstraint(in_values("mode", SCHEDULE_MODES), name="mode_valid"),
        CheckConstraint(in_values("status", SCHEDULE_RUN_STATUSES), name="status_valid"),
        CheckConstraint(
            in_values("recommended_strategy_key", STRATEGY_KEYS)
            + " OR recommended_strategy_key IS NULL",
            name="recommended_strategy_valid",
        ),
        Index("ix_schedule_runs_organization_id", "organization_id"),
        Index("ix_schedule_runs_facility_id_created_at", "facility_id", "created_at"),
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
    source_dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("datasets.id", ondelete="SET NULL"),
        nullable=True,
    )
    forecast_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("forecast_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="single_order")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False, default="js-stage3")
    recommended_strategy_key: Mapped[str | None] = mapped_column(String(24), nullable=True)
    inputs_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    alternatives: Mapped[list[ScheduleAlternative]] = relationship(
        back_populates="schedule_run",
        cascade="all, delete-orphan",
    )
    slots: Mapped[list[ScheduleSlot]] = relationship(
        back_populates="schedule_run",
        cascade="all, delete-orphan",
    )
    impact_comparisons: Mapped[list[BusinessImpactComparison]] = relationship(
        back_populates="schedule_run",
        cascade="all, delete-orphan",
    )


class ScheduleAlternative(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Candidate scheduling strategy comparison result inside a ScheduleRun."""

    __tablename__ = "schedule_alternatives"
    __table_args__ = (
        UniqueConstraint(
            "schedule_run_id",
            "strategy_key",
            name="uq_schedule_alternatives_schedule_run_id_strategy_key",
        ),
        CheckConstraint(in_values("strategy_key", STRATEGY_KEYS), name="strategy_key_valid"),
        CheckConstraint(
            in_values("deadline_risk_level", DEADLINE_RISK_LEVELS),
            name="deadline_risk_level_valid",
        ),
        CheckConstraint(
            "estimated_total_cost IS NULL OR estimated_total_cost >= 0",
            name="est_cost_non_negative",
        ),
        CheckConstraint(
            "estimated_peak_kw IS NULL OR estimated_peak_kw >= 0",
            name="est_peak_non_negative",
        ),
        CheckConstraint(
            "estimated_energy_kwh IS NULL OR estimated_energy_kwh >= 0",
            name="est_energy_non_negative",
        ),
        Index("ix_schedule_alternatives_schedule_run_id", "schedule_run_id"),
    )

    schedule_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("schedule_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    strategy_key: Mapped[str] = mapped_column(String(24), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    is_recommended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_feasible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    meets_deadline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    deadline_risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    estimated_energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_peak_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_total_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    estimated_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    estimated_finish_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    metrics_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)

    schedule_run: Mapped[ScheduleRun] = relationship(back_populates="alternatives")
    slots: Mapped[list[ScheduleSlot]] = relationship(
        back_populates="alternative",
        cascade="all, delete-orphan",
    )


class ScheduleSlot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Allocated time window (typically 1-hour slot) for a production order under a strategy."""

    __tablename__ = "schedule_slots"
    __table_args__ = (
        UniqueConstraint(
            "schedule_run_id",
            "strategy_key",
            "sequence_index",
            name="uq_schedule_slots_run_strategy_sequence",
        ),
        CheckConstraint(in_values("strategy_key", STRATEGY_KEYS), name="strategy_key_valid"),
        CheckConstraint(
            "tariff_band IS NULL OR " + in_values("tariff_band", TARIFF_BANDS),
            name="tariff_band_valid",
        ),
        CheckConstraint("sequence_index >= 0", name="sequence_index_non_negative"),
        CheckConstraint("ends_at > starts_at", name="window_valid"),
        CheckConstraint(
            "planned_units IS NULL OR planned_units >= 0",
            name="planned_units_non_negative",
        ),
        CheckConstraint(
            "allocated_energy_kwh IS NULL OR allocated_energy_kwh >= 0",
            name="alloc_energy_non_negative",
        ),
        CheckConstraint(
            "estimated_cost IS NULL OR estimated_cost >= 0",
            name="est_cost_non_negative",
        ),
        CheckConstraint(
            "estimated_peak_kw IS NULL OR estimated_peak_kw >= 0",
            name="est_peak_non_negative",
        ),
        Index("ix_schedule_slots_schedule_run_id", "schedule_run_id"),
        Index("ix_schedule_slots_alternative_id", "alternative_id"),
        Index("ix_schedule_slots_equipment_id", "equipment_id"),
    )

    schedule_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("schedule_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    alternative_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("schedule_alternatives.id", ondelete="CASCADE"),
        nullable=True,
    )
    production_order_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("production_orders.id", ondelete="SET NULL"),
        nullable=True,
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

    strategy_key: Mapped[str] = mapped_column(String(24), nullable=False)
    sequence_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    planned_units: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    allocated_energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_peak_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    tariff_band: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_backup_slot: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_deadline_risk: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    schedule_run: Mapped[ScheduleRun] = relationship(back_populates="slots")
    alternative: Mapped[ScheduleAlternative | None] = relationship(back_populates="slots")


class BusinessImpactComparison(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Estimated baseline-vs-recommended deltas. Never stores realized savings as actuals."""

    __tablename__ = "business_impact_comparisons"
    __table_args__ = (
        CheckConstraint("NOT is_realized_actual", name="not_realized_actual"),
        Index("ix_business_impact_comparisons_organization_id", "organization_id"),
        Index("ix_business_impact_comparisons_schedule_run_id", "schedule_run_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    schedule_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("schedule_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    baseline_alternative_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "schedule_alternatives.id",
            name="fk_business_impact_comparisons_baseline_alt_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    recommended_alternative_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "schedule_alternatives.id",
            name="fk_business_impact_comparisons_recommended_alt_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    baseline_label: Mapped[str] = mapped_column(String(120), nullable=False)
    recommended_label: Mapped[str] = mapped_column(String(120), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")

    # Signed estimated deltas: (recommended - baseline); negative indicates reduction vs baseline.
    # Note: frontend computeBusinessImpact().costSavingsPct uses the opposite sign (positive = savings).
    estimated_cost_delta: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_cost_delta_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    estimated_peak_kw_delta: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_peak_kw_delta_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    estimated_downtime_min_delta: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    estimated_energy_kwh_delta: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)

    # Guardrail enforcing all values here are deterministic planning estimates, not realized actuals
    is_realized_actual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    estimation_method: Mapped[str] = mapped_column(
        String(64), nullable=False, default="deterministic_schedule_comparison"
    )
    assumptions_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)

    schedule_run: Mapped[ScheduleRun] = relationship(back_populates="impact_comparisons")
    baseline_alternative: Mapped[ScheduleAlternative | None] = relationship(
        foreign_keys=[baseline_alternative_id]
    )
    recommended_alternative: Mapped[ScheduleAlternative | None] = relationship(
        foreign_keys=[recommended_alternative_id]
    )
