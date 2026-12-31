"""Pydantic schemas for Reports, Exports, and read-only Audit Log APIs (Phase 4.3.7)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import PaginationMeta

ReportCategory = Literal[
    "energy",
    "cost_efficiency",
    "forecast",
    "anomaly",
    "production",
    "disruption_impact",
]
ReportFormat = Literal["summary_json", "csv", "pdf_snapshot", "print_view"]
SupportedExportFormat = Literal["csv", "json"]


def _strip_required(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be blank.")
    return cleaned


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


class ReportCreateRequest(BaseModel):
    """Payload to create a report record from persisted data or supplied metadata.

    Security: organization_id, created_by_user_id, storage_ref, and archived_at
    are strictly server-managed and forbidden in client input.
    """

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    dataset_id: str | None = Field(default=None, min_length=1, max_length=36)
    schedule_run_id: str | None = Field(default=None, min_length=1, max_length=36)
    title: str = Field(..., min_length=1, max_length=220)
    category: ReportCategory
    format: ReportFormat = "summary_json"
    period_start: datetime | None = None
    period_end: datetime | None = None
    filters_json: dict[str, Any] | None = None
    summary_payload_json: dict[str, Any] | None = None
    assemble_from_persisted: bool = True

    @field_validator("facility_id", "title")
    @classmethod
    def _clean_required(cls, value: str, info: Any) -> str:
        return _strip_required(value, info.field_name)

    @field_validator("dataset_id", "schedule_run_id")
    @classmethod
    def _clean_optional_id(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @model_validator(mode="after")
    def _validate_period_window(self) -> ReportCreateRequest:
        if (
            self.period_start is not None
            and self.period_end is not None
            and self.period_end < self.period_start
        ):
            raise ValueError("period_end must be greater than or equal to period_start.")
        return self


class ReportUpdateRequest(BaseModel):
    """Permitted metadata updates on a non-archived Report."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=220)
    format: ReportFormat | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    filters_json: dict[str, Any] | None = None
    summary_payload_json: dict[str, Any] | None = None

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_required(value, "title")

    @model_validator(mode="after")
    def _validate_has_updates_and_window(self) -> ReportUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if (
            self.period_start is not None
            and self.period_end is not None
            and self.period_end < self.period_start
        ):
            raise ValueError("period_end must be greater than or equal to period_start.")
        return self


class ReportResponse(BaseModel):
    """Public Report representation without exposing internal server filesystem paths."""

    id: str
    organization_id: str
    facility_id: str
    dataset_id: str | None = None
    schedule_run_id: str | None = None
    created_by_user_id: str | None = None
    title: str
    category: ReportCategory
    format: ReportFormat
    period_start: datetime | None = None
    period_end: datetime | None = None
    filters_json: dict[str, Any] | None = None
    summary_payload_json: dict[str, Any] | None = None
    has_stored_export: bool = False
    stored_export_format: SupportedExportFormat | None = None
    export_filename: str
    generated_at: datetime
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ReportListResponse(BaseModel):
    """Paginated organization-scoped report listing."""

    items: list[ReportResponse]
    meta: PaginationMeta


class ReportExportMetadataResponse(BaseModel):
    """Result returned after generating and storing a report export snapshot server-side."""

    report: ReportResponse
    export_format: SupportedExportFormat
    filename: str
    content_type: str
    size_bytes: int = Field(ge=0)
    row_count: int | None = Field(default=None, ge=0)
    generated_at: datetime


class AuditLogResponse(BaseModel):
    """Read-only, redacted AuditLog entry scoped to the caller's organization."""

    id: str
    organization_id: str
    facility_id: str | None = None
    actor_user_id: str | None = None
    action: str
    entity_type: str
    entity_id: str | None = None
    summary: str | None = None
    changes_json: dict[str, Any] | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    created_at: datetime
    updated_at: datetime


class AuditLogListResponse(BaseModel):
    """Paginated read-only organization audit log listing."""

    items: list[AuditLogResponse]
    meta: PaginationMeta
