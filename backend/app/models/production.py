"""Domain D — Production orders, maintenance windows, downtime records, and queue items."""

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
    PRIORITIES,
    SoftArchiveMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    in_values,
)

ORDER_STATUSES: tuple[str, ...] = (
    "incomplete",
    "draft",
    "queued",
    "scheduled",
    "in_progress",
    "completed",
    "cancelled",
)
ORDER_ORIGINS: tuple[str, ...] = ("manual_entry", "imported_dataset")
MAINTENANCE_TYPES: tuple[str, ...] = ("preventive", "corrective", "inspection", "calibration")
MAINTENANCE_STATUSES: tuple[str, ...] = ("planned", "in_progress", "completed", "cancelled")
INTERRUPTION_TYPES: tuple[str, ...] = (
    "grid_outage",
    "load_shedding",
    "voltage_sag",
    "backup_switchover",
    "equipment_fault",
    "maintenance",
    "material_shortage",
    "operator_delay",
    "other",
)
DOWNTIME_ORIGINS: tuple[str, ...] = ("observed_upload", "manual_entry", "estimated")
QUEUE_ITEM_STATUSES: tuple[str, ...] = ("queued", "active", "scheduled", "completed", "deferred")


class ProductionOrder(UUIDPrimaryKeyMixin, TimestampMixin, SoftArchiveMixin, Base):
    """Production order (allows nullable qty/duration/capacity for incomplete CSV imports)."""

    __tablename__ = "production_orders"
    __table_args__ = (
        UniqueConstraint(
            "facility_id",
            "order_code",
            name="uq_production_orders_facility_id_order_code",
        ),
        CheckConstraint(in_values("priority", PRIORITIES), name="priority_valid"),
        CheckConstraint(in_values("status", ORDER_STATUSES), name="status_valid"),
        CheckConstraint(in_values("source_origin", ORDER_ORIGINS), name="source_origin_valid"),
        CheckConstraint(
            "required_quantity IS NULL OR required_quantity > 0",
            name="required_qty_positive",
        ),
        CheckConstraint(
            "production_duration_hours IS NULL OR production_duration_hours > 0",
            name="duration_hours_positive",
        ),
        CheckConstraint(
            "available_capacity_per_hr IS NULL OR available_capacity_per_hr > 0",
            name="capacity_positive",
        ),
        CheckConstraint(
            "estimated_energy_kwh IS NULL OR estimated_energy_kwh >= 0",
            name="est_energy_non_negative",
        ),
        CheckConstraint(
            "estimated_peak_kw IS NULL OR estimated_peak_kw >= 0",
            name="est_peak_non_negative",
        ),
        CheckConstraint(
            "estimated_tariff_rate IS NULL OR estimated_tariff_rate >= 0",
            name="est_tariff_non_negative",
        ),
        Index("ix_production_orders_organization_id", "organization_id"),
        Index("ix_production_orders_facility_id_status", "facility_id", "status"),
        Index("ix_production_orders_due_at", "due_at"),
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
    source_dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("datasets.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    order_code: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    product_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    source_origin: Mapped[str] = mapped_column(String(24), nullable=False, default="manual_entry")

    # Nullable to support ProductionPlannerPage importing incomplete orders from datasets
    required_quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    production_duration_hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    available_capacity_per_hr: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)

    earliest_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    allowed_shifts_json: Mapped[list[str] | None] = mapped_column(JSONDoc, nullable=True)

    estimated_energy_kwh: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_peak_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    estimated_tariff_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    queue_items: Mapped[list[ProductionQueueItem]] = relationship(back_populates="production_order")


class MaintenanceWindow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Scheduled equipment maintenance window affecting machine availability."""

    __tablename__ = "maintenance_windows"
    __table_args__ = (
        CheckConstraint(
            in_values("maintenance_type", MAINTENANCE_TYPES),
            name="maintenance_type_valid",
        ),
        CheckConstraint(in_values("status", MAINTENANCE_STATUSES), name="status_valid"),
        CheckConstraint("ends_at > starts_at", name="window_valid"),
        Index("ix_maintenance_windows_organization_id", "organization_id"),
        Index("ix_maintenance_windows_facility_id_starts_at", "facility_id", "starts_at"),
        Index("ix_maintenance_windows_equipment_id", "equipment_id"),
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
    equipment_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("equipment.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    maintenance_type: Mapped[str] = mapped_column(String(24), nullable=False, default="preventive")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="planned")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    blocks_production: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class DowntimeRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Unified downtime, interruption, and lost production units record."""

    __tablename__ = "downtime_records"
    __table_args__ = (
        CheckConstraint(
            in_values("interruption_type", INTERRUPTION_TYPES),
            name="interruption_type_valid",
        ),
        CheckConstraint(in_values("data_origin", DOWNTIME_ORIGINS), name="data_origin_valid"),
        CheckConstraint("duration_minutes >= 0", name="duration_non_negative"),
        CheckConstraint(
            "lost_production_units IS NULL OR lost_production_units >= 0",
            name="lost_units_non_negative",
        ),
        CheckConstraint(
            "estimated_financial_loss IS NULL OR estimated_financial_loss >= 0",
            name="est_loss_non_negative",
        ),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="window_valid"),
        Index("ix_downtime_records_organization_id", "organization_id"),
        Index("ix_downtime_records_facility_id_started_at", "facility_id", "started_at"),
        Index("ix_downtime_records_disruption_event_id", "disruption_event_id"),
        Index("ix_downtime_records_production_order_id", "production_order_id"),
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
    production_order_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("production_orders.id", ondelete="SET NULL"),
        nullable=True,
    )
    disruption_event_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("grid_disruption_events.id", ondelete="SET NULL"),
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

    interruption_type: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_minutes: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    lost_production_units: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    estimated_financial_loss: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    data_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_entry")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProductionQueueItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explicit queue ordering and prioritization entry for a production order."""

    __tablename__ = "production_queue_items"
    __table_args__ = (
        UniqueConstraint(
            "facility_id",
            "production_order_id",
            name="uq_production_queue_items_facility_id_production_order_id",
        ),
        CheckConstraint("queue_position >= 0", name="queue_position_non_negative"),
        CheckConstraint(in_values("priority_override", PRIORITIES) + " OR priority_override IS NULL", name="priority_override_valid"),
        CheckConstraint(in_values("queue_status", QUEUE_ITEM_STATUSES), name="queue_status_valid"),
        Index("ix_production_queue_items_organization_id", "organization_id"),
        Index("ix_production_queue_items_facility_id_queue_position", "facility_id", "queue_position"),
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
    production_order_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("production_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    updated_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    queue_position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    priority_override: Mapped[str | None] = mapped_column(String(16), nullable=True)
    queue_status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    deadline_risk_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    production_order: Mapped[ProductionOrder] = relationship(back_populates="queue_items")
