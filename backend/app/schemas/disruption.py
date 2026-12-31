"""Pydantic schemas for GridDisruptionEvent, DisruptionInvestigation, and BackupEnergyLog APIs."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import PaginationMeta

DisruptionEventType = Literal[
    "planned_outage",
    "unplanned_outage",
    "load_shedding",
    "voltage_sag",
    "frequency_instability",
    "utility_curtailment",
]
DisruptionSeverity = Literal["low", "medium", "high", "critical"]
InvestigationStatus = Literal["open", "in_progress", "resolved", "closed"]
RecordDataOrigin = Literal["observed_upload", "manual_entry", "estimated"]
BackupCostOrigin = Literal[
    "observed_upload",
    "computed_from_tariff",
    "manual_entry",
    "estimated",
    "missing",
]


class GridDisruptionCreateRequest(BaseModel):
    """Create a planned or unplanned grid disruption event scoped to the organization."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    source_dataset_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_energy_record_id: str | None = Field(default=None, min_length=1, max_length=36)
    event_type: DisruptionEventType
    severity: DisruptionSeverity = "medium"
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    started_at: datetime
    ended_at: datetime | None = None
    duration_minutes: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    utility_notice_ref: str | None = Field(default=None, max_length=120)
    affected_area: str | None = Field(default=None, max_length=160)
    data_origin: Literal["manual_entry", "estimated"] = "manual_entry"

    @model_validator(mode="after")
    def _validate_window(self) -> "GridDisruptionCreateRequest":
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at must be greater than or equal to started_at.")
        return self


class GridDisruptionUpdateRequest(BaseModel):
    """Update permitted fields on an active (non-archived) GridDisruptionEvent."""

    model_config = ConfigDict(extra="forbid")

    source_dataset_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_energy_record_id: str | None = Field(default=None, min_length=1, max_length=36)
    event_type: DisruptionEventType | None = None
    severity: DisruptionSeverity | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_minutes: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    utility_notice_ref: str | None = Field(default=None, max_length=120)
    affected_area: str | None = Field(default=None, max_length=160)
    data_origin: Literal["manual_entry", "estimated"] | None = None

    @model_validator(mode="after")
    def _ensure_non_empty(self) -> "GridDisruptionUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class GridDisruptionResponse(BaseModel):
    """Serialized GridDisruptionEvent."""

    id: str
    organization_id: str
    facility_id: str
    source_dataset_id: str | None = None
    source_energy_record_id: str | None = None
    created_by_user_id: str | None = None
    event_type: DisruptionEventType
    severity: DisruptionSeverity
    title: str
    description: str | None = None
    started_at: datetime
    ended_at: datetime | None = None
    duration_minutes: Decimal | None = None
    utility_notice_ref: str | None = None
    affected_area: str | None = None
    data_origin: RecordDataOrigin
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class GridDisruptionListResponse(BaseModel):
    """Paginated GridDisruptionEvent list response."""

    items: list[GridDisruptionResponse]
    meta: PaginationMeta


class DisruptionInvestigationCreateRequest(BaseModel):
    """Create a root-cause investigation linked to an existing org-scoped disruption event."""

    model_config = ConfigDict(extra="forbid")

    assigned_to_user_id: str | None = Field(default=None, min_length=1, max_length=36)
    status: InvestigationStatus = "open"
    root_cause: str | None = None
    findings_summary: str | None = None
    corrective_actions: str | None = None
    preventive_recommendations: str | None = None
    resolved_at: datetime | None = None


class DisruptionInvestigationUpdateRequest(BaseModel):
    """Update investigation findings, assignment, or status."""

    model_config = ConfigDict(extra="forbid")

    assigned_to_user_id: str | None = Field(default=None, min_length=1, max_length=36)
    status: InvestigationStatus | None = None
    root_cause: str | None = None
    findings_summary: str | None = None
    corrective_actions: str | None = None
    preventive_recommendations: str | None = None
    resolved_at: datetime | None = None

    @model_validator(mode="after")
    def _ensure_non_empty(self) -> "DisruptionInvestigationUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class DisruptionInvestigationResponse(BaseModel):
    """Serialized DisruptionInvestigation."""

    id: str
    organization_id: str
    facility_id: str
    disruption_event_id: str
    assigned_to_user_id: str | None = None
    status: InvestigationStatus
    root_cause: str | None = None
    findings_summary: str | None = None
    corrective_actions: str | None = None
    preventive_recommendations: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DisruptionInvestigationListResponse(BaseModel):
    """Paginated DisruptionInvestigation list response."""

    items: list[DisruptionInvestigationResponse]
    meta: PaginationMeta


class BackupEnergyLogCreateRequest(BaseModel):
    """Create a backup energy usage and cost log scoped to the organization."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    energy_source_id: str | None = Field(default=None, min_length=1, max_length=36)
    disruption_event_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_dataset_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_energy_record_id: str | None = Field(default=None, min_length=1, max_length=36)

    started_at: datetime
    ended_at: datetime | None = None
    energy_kwh: Decimal = Field(..., ge=0, max_digits=14, decimal_places=4)
    fuel_type: str | None = Field(default=None, max_length=64)
    fuel_liters: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    currency_code: str = Field(default="USD", min_length=3, max_length=3)
    unit_cost: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    total_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    data_origin: Literal["manual_entry", "estimated"] = "manual_entry"
    notes: str | None = None

    @model_validator(mode="after")
    def _validate_window(self) -> "BackupEnergyLogCreateRequest":
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at must be greater than or equal to started_at.")
        return self


class BackupEnergyLogUpdateRequest(BaseModel):
    """Update permitted fields on a non-imported BackupEnergyLog."""

    model_config = ConfigDict(extra="forbid")

    energy_source_id: str | None = Field(default=None, min_length=1, max_length=36)
    disruption_event_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_dataset_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_energy_record_id: str | None = Field(default=None, min_length=1, max_length=36)

    started_at: datetime | None = None
    ended_at: datetime | None = None
    energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    fuel_type: str | None = Field(default=None, max_length=64)
    fuel_liters: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    unit_cost: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    total_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    notes: str | None = None

    @model_validator(mode="after")
    def _ensure_non_empty(self) -> "BackupEnergyLogUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class BackupEnergyLogResponse(BaseModel):
    """Serialized BackupEnergyLog preserving provenance and cost origin."""

    id: str
    organization_id: str
    facility_id: str
    energy_source_id: str | None = None
    disruption_event_id: str | None = None
    source_dataset_id: str | None = None
    source_energy_record_id: str | None = None
    recorded_by_user_id: str | None = None
    started_at: datetime
    ended_at: datetime | None = None
    energy_kwh: Decimal
    fuel_type: str | None = None
    fuel_liters: Decimal | None = None
    currency_code: str
    unit_cost: Decimal | None = None
    total_cost: Decimal | None = None
    cost_origin: BackupCostOrigin
    data_origin: RecordDataOrigin
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class BackupEnergyLogListResponse(BaseModel):
    """Paginated BackupEnergyLog list response."""

    items: list[BackupEnergyLogResponse]
    meta: PaginationMeta
