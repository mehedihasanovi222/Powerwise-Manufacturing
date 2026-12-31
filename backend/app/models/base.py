"""Shared SQLAlchemy 2.x column types, UTC helpers, and mixins."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column


def utc_now() -> datetime:
    """Return timezone-aware current UTC timestamp (Python 3.12 safe)."""
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    """Generate a canonical lowercase UUID4 string portable across PostgreSQL and SQLite."""
    return str(uuid.uuid4())


# Portable JSON column: JSONB on PostgreSQL, JSON/TEXT on SQLite.
JSONDoc = JSON().with_variant(postgresql.JSONB(astext_type=None), "postgresql")


class UUIDPrimaryKeyMixin:
    """Provides a string UUID primary key portable across PostgreSQL and SQLite."""

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)


class TimestampMixin:
    """Provides timezone-aware created_at and updated_at columns."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class SoftArchiveMixin:
    """Marks historical industrial records archived instead of hard-deleting them."""

    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )


def in_values(column_name: str, values: tuple[str, ...]) -> str:
    """Format a portable SQL IN (...) check constraint expression."""
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column_name} IN ({quoted})"


# Reusable domain value tuples kept consistent with Stage 1–3 frontend code.
ENERGY_UNITS: tuple[str, ...] = ("kWh", "MWh", "GJ")
DATE_FORMATS: tuple[str, ...] = ("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY")
TIME_FORMATS: tuple[str, ...] = ("24h", "12h")
DATASET_CATEGORIES: tuple[str, ...] = ("energy", "production", "combined")
REVIEW_STATUSES: tuple[str, ...] = ("pending_review", "ready_for_analysis")
PRIORITIES: tuple[str, ...] = ("low", "medium", "high", "urgent")
AVAILABILITY_STATUSES: tuple[str, ...] = ("available", "limited", "unavailable")
ANOMALY_SEVERITIES: tuple[str, ...] = ("Low", "Moderate", "High")
ANOMALY_DIRECTIONS: tuple[str, ...] = ("high", "low")
ANOMALY_CLASSIFICATIONS: tuple[str, ...] = (
    "Unclassified",
    "Grid Disruption",
    "Backup Power Switch",
    "Equipment Issue",
    "Meter Issue",
)
REPORT_CATEGORIES: tuple[str, ...] = (
    "energy",
    "cost_efficiency",
    "forecast",
    "anomaly",
    "production",
    "disruption_impact",
)
STRATEGY_KEYS: tuple[str, ...] = ("earliest", "cost_min", "peak_smooth", "priority_queue")
TARIFF_BANDS: tuple[str, ...] = ("Flat", "Off-Peak", "Mid-Peak", "On-Peak", "Backup", "Unset")

__all__ = [
    "Any",
    "JSONDoc",
    "UUIDPrimaryKeyMixin",
    "TimestampMixin",
    "SoftArchiveMixin",
    "in_values",
    "utc_now",
    "new_uuid",
    "ENERGY_UNITS",
    "DATE_FORMATS",
    "TIME_FORMATS",
    "DATASET_CATEGORIES",
    "REVIEW_STATUSES",
    "PRIORITIES",
    "AVAILABILITY_STATUSES",
    "ANOMALY_SEVERITIES",
    "ANOMALY_DIRECTIONS",
    "ANOMALY_CLASSIFICATIONS",
    "REPORT_CATEGORIES",
    "STRATEGY_KEYS",
    "TARIFF_BANDS",
]
