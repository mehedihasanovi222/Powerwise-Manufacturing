"""Pydantic schemas for dataset upload, mapping, history, and management (Phase 4.3.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import PaginationMeta

DatasetCategory = Literal["energy", "production", "combined"]
DatasetReviewStatus = Literal["pending_review", "ready_for_analysis"]
DatasetEnergyUnit = Literal["kWh", "MWh", "GJ"]
UploadStatus = Literal["pending", "validated", "imported", "failed", "rejected"]

# Exact 18 column-mapping roles matching src/utils/csvParser.js ROLE_ORDER.
CSV_MAPPING_ROLES: tuple[str, ...] = (
    "timestamp",
    "energy",
    "demand",
    "production",
    "energySource",
    "gridDisruptionStatus",
    "disruptionDurationMin",
    "downtimeDurationMin",
    "lostProductionUnits",
    "backupEnergyKwh",
    "backupEnergyCost",
    "productionOrderId",
    "productionDeadline",
    "equipment",
    "shift",
    "category",
    "tariff",
    "cost",
)


def _clean_required_name(value: str | None, field_name: str) -> str:
    if value is None:
        raise ValueError(f"{field_name} must not be null.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank.")
    return cleaned


class ColumnMappingModel(BaseModel):
    """Exact 18-role CSV column mapping contract matching frontend csvParser.js."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str | None = None
    energy: str | None = None
    demand: str | None = None
    production: str | None = None
    energySource: str | None = None
    gridDisruptionStatus: str | None = None
    disruptionDurationMin: str | None = None
    downtimeDurationMin: str | None = None
    lostProductionUnits: str | None = None
    backupEnergyKwh: str | None = None
    backupEnergyCost: str | None = None
    productionOrderId: str | None = None
    productionDeadline: str | None = None
    equipment: str | None = None
    shift: str | None = None
    category: str | None = None
    tariff: str | None = None
    cost: str | None = None

    @field_validator("*", mode="before")
    @classmethod
    def _clean_header_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Mapped column name must be a string or null.")
        cleaned = value.strip()
        return cleaned or None


class DatasetResponse(BaseModel):
    """Safe organization-scoped dataset representation (never leaks host file paths)."""

    id: str
    organization_id: str
    facility_id: str
    uploaded_by_user_id: str | None = None
    name: str
    source_filename: str | None = None
    category: DatasetCategory
    review_status: DatasetReviewStatus
    energy_unit: DatasetEnergyUnit
    record_count: int = Field(ge=0)
    column_schema_json: list[str] | None = None
    column_mapping_json: dict[str, Any] | None = None
    validation_summary_json: dict[str, Any] | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    is_active: bool
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DatasetListResponse(BaseModel):
    """Paginated list of datasets scoped to an organization."""

    items: list[DatasetResponse]
    meta: PaginationMeta


class DatasetUpdateRequest(BaseModel):
    """Permitted dataset metadata updates.

    Uses extra='forbid' so clients cannot overwrite id, organization_id, facility_id,
    record_count, source_filename, validation_summary_json, or archived_at directly.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: DatasetCategory | None = None
    energy_unit: DatasetEnergyUnit | None = None
    review_status: DatasetReviewStatus | None = None
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str:
        return _clean_required_name(value, "Dataset name")

    @field_validator("category", "energy_unit", "review_status", "is_active")
    @classmethod
    def _reject_null_required_fields(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("This dataset metadata field must not be null.")
        return value


class DatasetMappingUpdateRequest(BaseModel):
    """Request to remap CSV columns to PowerWise's 18-role schema and re-validate."""

    model_config = ConfigDict(extra="forbid")

    column_mapping: ColumnMappingModel


class DatasetUploadHistoryResponse(BaseModel):
    """Immutable upload/ingestion audit entry matching dataset_upload_history."""

    id: str
    organization_id: str
    facility_id: str
    dataset_id: str
    uploaded_by_user_id: str | None = None
    original_filename: str
    file_size_bytes: int | None = None
    content_checksum: str | None = None
    upload_status: UploadStatus
    rows_total: int = Field(ge=0)
    rows_imported: int = Field(ge=0)
    rows_rejected: int = Field(ge=0)
    error_summary_json: dict[str, Any] | None = None
    uploaded_at: datetime
    created_at: datetime


class DatasetUploadHistoryListResponse(BaseModel):
    """Paginated upload history for a dataset."""

    items: list[DatasetUploadHistoryResponse]
    meta: PaginationMeta


class DatasetUploadResponse(BaseModel):
    """Combined response returned after a validated CSV upload."""

    dataset: DatasetResponse
    upload_history: DatasetUploadHistoryResponse


class DatasetQualitySummaryResponse(BaseModel):
    """Dataset readiness status and data-quality summary."""

    dataset_id: str
    organization_id: str
    facility_id: str
    name: str
    category: DatasetCategory
    review_status: DatasetReviewStatus
    record_count: int = Field(ge=0)
    imported_record_count: int = Field(default=0, ge=0)
    period_start: datetime | None = None
    period_end: datetime | None = None
    column_schema_json: list[str] | None = None
    column_mapping_json: dict[str, Any] | None = None
    validation_summary: dict[str, Any]
    latest_upload_status: UploadStatus | None = None
    latest_uploaded_at: datetime | None = None


SourceEnergyUnit = Literal["auto", "kWh", "MWh"]


class DatasetIngestRequest(BaseModel):
    """Optional parameters controlling validated CSV -> EnergyRecord ingestion."""

    model_config = ConfigDict(extra="forbid")

    source_energy_unit: SourceEnergyUnit = "auto"
    equipment_id: str | None = Field(default=None, max_length=36)
    shift_id: str | None = Field(default=None, max_length=36)
    energy_source_id: str | None = Field(default=None, max_length=36)
    tariff_id: str | None = Field(default=None, max_length=36)
    production_order_ref_id: str | None = Field(default=None, max_length=36)

    @field_validator(
        "equipment_id",
        "shift_id",
        "energy_source_id",
        "tariff_id",
        "production_order_ref_id",
    )
    @classmethod
    def _clean_optional_fk(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class DatasetIngestResponse(BaseModel):
    """Summary returned after bounded-memory EnergyRecord ingestion."""

    dataset: DatasetResponse
    upload_history: DatasetUploadHistoryResponse
    rows_total: int = Field(ge=0)
    rows_imported: int = Field(ge=0)
    rows_rejected: int = Field(ge=0)
    duplicate_rows_skipped: int = Field(ge=0)
    total_imported_records: int = Field(ge=0)
    source_energy_unit_applied: Literal["kWh", "MWh", "not_applicable"]
    row_errors_sample: list[dict[str, Any]] = Field(default_factory=list)
