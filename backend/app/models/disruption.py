"""Domain C — Grid disruptions (planned/unplanned outages), investigations, and backup energy."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import (
    SoftArchiveMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    in_values,
)

DISRUPTION_EVENT_TYPES: tuple[str, ...] = (
    "planned_outage",
    "unplanned_outage",
    "load_shedding",
    "voltage_sag",
    "frequency_instability",
    "utility_curtailment",
)
DISRUPTION_SEVERITIES: tuple[str, ...] = ("low", "medium", "high", "critical")
INVESTIGATION_STATUSES: tuple[str, ...] = ("open", "in_progress", "resolved", "closed")
ORIGIN_TYPES: tuple[str, ...] = ("observed_upload", "manual_entry", "estimated")
BACKUP_COST_ORIGINS: tuple[str, ...] = (
    "observed_upload",
    "computed_from_tariff",
    "manual_entry",
    "estimated",
    "missing",
)


class GridDisruptionEvent(UUIDPrimaryKeyMixin, TimestampMixin, SoftArchiveMixin, Base):
    """Unified table covering grid disruptions plus planned and unplanned outages."""

    __tablename__ = "grid_disruption_events"
    __table_args__ = (
        CheckConstraint(in_values("event_type", DISRUPTION_EVENT_TYPES), name="event_type_valid"),
        CheckConstraint(in_values("severity", DISRUPTION_SEVERITIES), name="severity_valid"),
        CheckConstraint(in_values("data_origin", ORIGIN_TYPES), name="data_origin_valid"),
        CheckConstraint(
            "duration_minutes IS NULL OR duration_minutes >= 0",
            name="duration_non_negative",
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="window_valid",
        ),
        Index("ix_grid_disruption_events_organization_id", "organization_id"),
        Index("ix_grid_disruption_events_facility_id_started_at", "facility_id", "started_at"),
        Index("ix_grid_disruption_events_event_type", "event_type"),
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
    source_energy_record_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "energy_records.id",
            name="fk_grid_disruption_events_source_energy_record_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_minutes: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    utility_notice_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    affected_area: Mapped[str | None] = mapped_column(String(160), nullable=True)
    data_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_entry")

    investigations: Mapped[list[DisruptionInvestigation]] = relationship(
        back_populates="disruption_event"
    )
    backup_energy_logs: Mapped[list[BackupEnergyLog]] = relationship(
        back_populates="disruption_event"
    )


class DisruptionInvestigation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Root-cause analysis and corrective-action follow-up for a disruption event."""

    __tablename__ = "disruption_investigations"
    __table_args__ = (
        CheckConstraint(in_values("status", INVESTIGATION_STATUSES), name="status_valid"),
        Index("ix_disruption_investigations_organization_id", "organization_id"),
        Index("ix_disruption_investigations_disruption_event_id", "disruption_event_id"),
        Index("ix_disruption_investigations_status", "status"),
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
    disruption_event_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "grid_disruption_events.id",
            name="fk_disruption_investigations_disruption_event_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    assigned_to_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
    root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    findings_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    corrective_actions: Mapped[str | None] = mapped_column(Text, nullable=True)
    preventive_recommendations: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    disruption_event: Mapped[GridDisruptionEvent] = relationship(back_populates="investigations")


class BackupEnergyLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Combined backup energy usage and backup energy cost log."""

    __tablename__ = "backup_energy_logs"
    __table_args__ = (
        CheckConstraint("energy_kwh >= 0", name="energy_kwh_non_negative"),
        CheckConstraint("fuel_liters IS NULL OR fuel_liters >= 0", name="fuel_liters_non_negative"),
        CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="unit_cost_non_negative"),
        CheckConstraint("total_cost IS NULL OR total_cost >= 0", name="total_cost_non_negative"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="window_valid"),
        CheckConstraint(in_values("cost_origin", BACKUP_COST_ORIGINS), name="cost_origin_valid"),
        CheckConstraint(in_values("data_origin", ORIGIN_TYPES), name="data_origin_valid"),
        Index("ix_backup_energy_logs_organization_id", "organization_id"),
        Index("ix_backup_energy_logs_facility_id_started_at", "facility_id", "started_at"),
        Index("ix_backup_energy_logs_disruption_event_id", "disruption_event_id"),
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
    energy_source_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("energy_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    disruption_event_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "grid_disruption_events.id",
            name="fk_backup_energy_logs_disruption_event_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    source_dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("datasets.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_energy_record_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("energy_records.id", ondelete="SET NULL"),
        nullable=True,
    )
    recorded_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    energy_kwh: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    fuel_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fuel_liters: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    total_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    cost_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_entry")
    data_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_entry")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    disruption_event: Mapped[GridDisruptionEvent | None] = relationship(
        back_populates="backup_energy_logs"
    )
