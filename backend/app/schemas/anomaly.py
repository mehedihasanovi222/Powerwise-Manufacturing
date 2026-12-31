"""Pydantic schemas for AnomalyRun and AnomalyEvent persistence APIs (Phase 4.3.5)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import PaginationMeta
from app.schemas.forecast import MlModelSummary, ResultOrigin, RunStatus

AnomalySeverity = Literal["Low", "Moderate", "High"]
AnomalyDirection = Literal["high", "low"]
AnomalyClassification = Literal[
    "Unclassified",
    "Grid Disruption",
    "Backup Power Switch",
    "Equipment Issue",
    "Meter Issue",
]

MAX_ANOMALY_EVENTS_PER_REQUEST = 5000


class AnomalyEventInput(BaseModel):
    """Single detected anomaly event to persist under a server-validated AnomalyRun."""

    model_config = ConfigDict(extra="forbid")

    energy_record_id: str | None = Field(default=None, min_length=1, max_length=36)
    equipment_id: str | None = Field(default=None, min_length=1, max_length=36)
    detected_at: datetime
    metric_name: str = Field(default="energy_kwh", min_length=1, max_length=64)
    observed_value: Decimal = Field(..., max_digits=14, decimal_places=4)
    expected_value: Decimal | None = Field(default=None, max_digits=14, decimal_places=4)
    deviation_score: Decimal | None = Field(default=None, max_digits=10, decimal_places=4)
    deviation_pct: Decimal | None = Field(default=None, max_digits=10, decimal_places=4)
    severity: AnomalySeverity = "Moderate"
    direction: AnomalyDirection = "high"
    classification: AnomalyClassification = "Unclassified"
    review_notes: str | None = Field(default=None, max_length=4000)


class AnomalyRunCreateRequest(BaseModel):
    """Create an AnomalyRun record with optional inline AnomalyEvent results (atomic transaction)."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    dataset_id: str = Field(..., min_length=1, max_length=36)
    model_registry_id: str | None = Field(default=None, min_length=1, max_length=36)
    method_name: str = Field(default="z_score", min_length=1, max_length=80)
    result_origin: ResultOrigin = "statistical_engine"
    status: RunStatus = "completed"
    sensitivity_threshold: Decimal | None = Field(default=None, gt=0, max_digits=8, decimal_places=4)
    anomaly_count: int | None = Field(default=None, ge=0)
    parameters_json: dict[str, Any] | None = None
    summary_metrics_json: dict[str, Any] | None = None
    events: list[AnomalyEventInput] | None = Field(default=None, max_length=MAX_ANOMALY_EVENTS_PER_REQUEST)

    @model_validator(mode="after")
    def _validate_inline_events(self) -> "AnomalyRunCreateRequest":
        if self.status == "failed" and self.events:
            raise ValueError("Cannot attach anomaly events to a run created with status 'failed'.")
        if self.status == "running" and self.events is None and self.anomaly_count not in (None, 0):
            raise ValueError("A running anomaly run without inline events must start with anomaly_count of 0 or null.")
        if self.events is not None and self.anomaly_count is not None:
            if self.anomaly_count != len(self.events):
                raise ValueError(
                    f"anomaly_count ({self.anomaly_count}) must match the number of supplied events ({len(self.events)})."
                )
        return self


class AnomalyRunUpdateRequest(BaseModel):
    """Update permitted lifecycle metadata on an existing AnomalyRun."""

    model_config = ConfigDict(extra="forbid")

    status: RunStatus | None = None
    summary_metrics_json: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _require_any_field(self) -> "AnomalyRunUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status cannot be null.")
        return self


class AnomalyEventsBatchRequest(BaseModel):
    """Bulk persist anomaly events under an existing AnomalyRun."""

    model_config = ConfigDict(extra="forbid")

    events: list[AnomalyEventInput] = Field(..., min_length=1, max_length=MAX_ANOMALY_EVENTS_PER_REQUEST)


class AnomalyEventReviewRequest(BaseModel):
    """Update permitted operator review metadata on an AnomalyEvent.

    Detection measurements (observed/expected values, scores, severity, direction,
    detected_at, metric_name) are immutable to preserve historical integrity.
    """

    model_config = ConfigDict(extra="forbid")

    classification: AnomalyClassification | None = None
    review_notes: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _require_any_field(self) -> "AnomalyEventReviewRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one review field to update.")
        if "classification" in self.model_fields_set and self.classification is None:
            raise ValueError("classification cannot be null.")
        return self


class AnomalyEventResponse(BaseModel):
    """Serialized AnomalyEvent record preserving review and baseline fields."""

    id: str
    organization_id: str
    anomaly_run_id: str
    energy_record_id: str | None = None
    equipment_id: str | None = None
    reviewed_by_user_id: str | None = None
    detected_at: datetime
    metric_name: str
    observed_value: Decimal
    expected_value: Decimal | None = None
    deviation_score: Decimal | None = None
    deviation_pct: Decimal | None = None
    severity: AnomalySeverity
    direction: AnomalyDirection
    classification: AnomalyClassification
    review_notes: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AnomalyEventListResponse(BaseModel):
    """Paginated list of AnomalyEvent records."""

    anomaly_run_id: str | None = None
    items: list[AnomalyEventResponse]
    meta: PaginationMeta


class AnomalyEventsBatchResponse(BaseModel):
    """Summary returned after persisting a batch of AnomalyEvent records."""

    anomaly_run_id: str
    persisted_count: int = Field(ge=0)
    anomaly_count: int = Field(ge=0)


class AnomalyRunResponse(BaseModel):
    """Serialized AnomalyRun metadata preserving model/version and evaluation context."""

    id: str
    organization_id: str
    facility_id: str
    dataset_id: str
    model_registry_id: str | None = None
    model: MlModelSummary | None = None
    created_by_user_id: str | None = None
    method_name: str
    result_origin: ResultOrigin
    status: RunStatus
    sensitivity_threshold: Decimal | None = None
    anomaly_count: int
    parameters_json: dict[str, Any] | None = None
    summary_metrics_json: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class AnomalyRunListResponse(BaseModel):
    """Paginated list of AnomalyRun records."""

    items: list[AnomalyRunResponse]
    meta: PaginationMeta
