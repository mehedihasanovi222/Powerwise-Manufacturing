"""Pydantic schemas for personal user preferences and shared factory settings (Phase 4.3.2)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_CURRENCY_CODE_RE = re.compile(r"^[A-Z]{3}$")

EnergyUnit = Literal["kWh", "MWh", "GJ"]
DateFormat = Literal["YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY"]
TimeFormat = Literal["24h", "12h"]


class UserPreferenceResponse(BaseModel):
    """Per-user UI display and notification preferences."""

    id: str
    user_id: str
    default_organization_id: str | None = None
    default_facility_id: str | None = None
    display_energy_unit: EnergyUnit
    date_format: DateFormat
    time_format: TimeFormat
    locale: str
    notify_in_app: bool
    notify_anomaly_alerts: bool
    notify_demand_alerts: bool
    notify_disruption_alerts: bool
    sidebar_collapsed: bool
    created_at: datetime
    updated_at: datetime


class UserPreferenceUpdateRequest(BaseModel):
    """Permitted personal preference updates strictly scoped to the authenticated user."""

    model_config = ConfigDict(extra="forbid")

    default_organization_id: str | None = Field(default=None, max_length=36)
    default_facility_id: str | None = Field(default=None, max_length=36)
    display_energy_unit: EnergyUnit | None = None
    date_format: DateFormat | None = None
    time_format: TimeFormat | None = None
    locale: str | None = Field(default=None, min_length=2, max_length=16)
    notify_in_app: bool | None = None
    notify_anomaly_alerts: bool | None = None
    notify_demand_alerts: bool | None = None
    notify_disruption_alerts: bool | None = None
    sidebar_collapsed: bool | None = None

    @field_validator("default_organization_id", "default_facility_id")
    @classmethod
    def _clean_optional_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("locale")
    @classmethod
    def _validate_locale(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Locale must not be null.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Locale must not be blank.")
        return cleaned

    @field_validator(
        "display_energy_unit",
        "date_format",
        "time_format",
        "notify_in_app",
        "notify_anomaly_alerts",
        "notify_demand_alerts",
        "notify_disruption_alerts",
        "sidebar_collapsed",
    )
    @classmethod
    def _reject_null_required_pref(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("This preference field must not be null.")
        return value


class FactorySettingsResponse(BaseModel):
    """Shared per-facility operational defaults backed by factory_settings."""

    id: str | None = None
    organization_id: str
    facility_id: str
    default_currency: str
    default_energy_unit: EnergyUnit
    operating_hours_per_day: Decimal
    default_demand_limit_kw: Decimal | None = None
    default_tariff_rate: Decimal | None = None
    backup_tariff_rate: Decimal | None = None
    anomaly_z_threshold: Decimal | None = None
    production_calendar_json: dict[str, Any] | None = None
    is_initialized: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None


class FactorySettingsUpdateRequest(BaseModel):
    """Permitted facility operational setting updates matching DB check constraints."""

    model_config = ConfigDict(extra="forbid")

    default_currency: str | None = Field(default=None, min_length=3, max_length=3)
    default_energy_unit: EnergyUnit | None = None
    operating_hours_per_day: Decimal | None = Field(
        default=None, ge=Decimal("1"), le=Decimal("24"), max_digits=4, decimal_places=2
    )
    default_demand_limit_kw: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=14, decimal_places=4
    )
    default_tariff_rate: Decimal | None = Field(
        default=None, ge=Decimal("0"), max_digits=12, decimal_places=6
    )
    backup_tariff_rate: Decimal | None = Field(
        default=None, ge=Decimal("0"), max_digits=12, decimal_places=6
    )
    anomaly_z_threshold: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=6, decimal_places=3
    )
    production_calendar_json: dict[str, Any] | None = None

    @field_validator("default_currency")
    @classmethod
    def _validate_currency(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Default currency must not be null.")
        cleaned = value.strip().upper()
        if not _CURRENCY_CODE_RE.match(cleaned):
            raise ValueError("Currency code must be a 3-letter ISO code (e.g., USD).")
        return cleaned

    @field_validator("default_energy_unit", "operating_hours_per_day")
    @classmethod
    def _reject_null_required_setting(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("This operational setting must not be null.")
        return value
