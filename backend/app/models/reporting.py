"""Domain F2 — Reports, notifications, factory operational settings, and audit logs."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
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
    ENERGY_UNITS,
    JSONDoc,
    REPORT_CATEGORIES,
    SoftArchiveMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    in_values,
)

if TYPE_CHECKING:
    from app.models.identity import Facility

REPORT_FORMATS: tuple[str, ...] = ("summary_json", "csv", "pdf_snapshot", "print_view")
NOTIFICATION_SEVERITIES: tuple[str, ...] = ("info", "warning", "critical")
NOTIFICATION_TYPES: tuple[str, ...] = (
    "anomaly_alert",
    "demand_limit_warning",
    "grid_disruption",
    "deadline_risk",
    "dataset_ready",
    "report_ready",
    "system",
)


class Report(UUIDPrimaryKeyMixin, TimestampMixin, SoftArchiveMixin, Base):
    """Saved analytical or executive report metadata matching ReportsPage categories."""

    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint(in_values("category", REPORT_CATEGORIES), name="category_valid"),
        CheckConstraint(in_values("format", REPORT_FORMATS), name="format_valid"),
        CheckConstraint(
            "period_end IS NULL OR period_start IS NULL OR period_end >= period_start",
            name="period_window_valid",
        ),
        Index("ix_reports_organization_id", "organization_id"),
        Index("ix_reports_facility_id_category", "facility_id", "category"),
        Index("ix_reports_generated_at", "generated_at"),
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
    dataset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("datasets.id", ondelete="SET NULL"),
        nullable=True,
    )
    schedule_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("schedule_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    title: Mapped[str] = mapped_column(String(220), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    format: Mapped[str] = mapped_column(String(24), nullable=False, default="summary_json")
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    filters_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    summary_payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    storage_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """In-app operational notification surfaced in NotificationPanel."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(in_values("severity", NOTIFICATION_SEVERITIES), name="severity_valid"),
        CheckConstraint(
            in_values("notification_type", NOTIFICATION_TYPES),
            name="notification_type_valid",
        ),
        Index("ix_notifications_organization_id", "organization_id"),
        Index("ix_notifications_recipient_user_id_is_read", "recipient_user_id", "is_read"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="SET NULL"),
        nullable=True,
    )
    recipient_user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    notification_type: Mapped[str] = mapped_column(String(32), nullable=False, default="system")
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    related_entity_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    related_entity_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FactorySettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-facility operational defaults (consolidated workspace/factory settings)."""

    __tablename__ = "factory_settings"
    __table_args__ = (
        CheckConstraint(in_values("default_energy_unit", ENERGY_UNITS), name="energy_unit_valid"),
        CheckConstraint(
            "operating_hours_per_day >= 1 AND operating_hours_per_day <= 24",
            name="operating_hours_range",
        ),
        CheckConstraint(
            "default_demand_limit_kw IS NULL OR default_demand_limit_kw > 0",
            name="demand_limit_positive",
        ),
        CheckConstraint(
            "default_tariff_rate IS NULL OR default_tariff_rate >= 0",
            name="tariff_rate_non_negative",
        ),
        CheckConstraint(
            "backup_tariff_rate IS NULL OR backup_tariff_rate >= 0",
            name="backup_rate_non_negative",
        ),
        CheckConstraint(
            "anomaly_z_threshold IS NULL OR anomaly_z_threshold > 0",
            name="anomaly_threshold_positive",
        ),
        Index("ix_factory_settings_organization_id", "organization_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    facility_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    default_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    default_energy_unit: Mapped[str] = mapped_column(String(8), nullable=False, default="kWh")
    operating_hours_per_day: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, default=Decimal("24.00")
    )
    default_demand_limit_kw: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    default_tariff_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    backup_tariff_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    anomaly_z_threshold: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    production_calendar_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)

    facility: Mapped[Facility] = relationship(back_populates="settings")


class AuditLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only operational and security audit log."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint("length(trim(action)) > 0", name="action_not_blank"),
        CheckConstraint("length(trim(entity_type)) > 0", name="entity_type_not_blank"),
        Index("ix_audit_logs_organization_id_created_at", "organization_id", "created_at"),
        Index("ix_audit_logs_actor_user_id", "actor_user_id"),
        Index("ix_audit_logs_entity_type_entity_id", "entity_type", "entity_id"),
    )

    # Nullable for pre-authentication or system-level events
    organization_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    facility_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    changes_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
