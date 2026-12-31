"""Pydantic schemas for ForecastRun, ForecastPoint, and MlModelRegistry persistence APIs (Phase 4.3.5)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import PaginationMeta

ResultOrigin = Literal["statistical_engine", "ml_model"]
RunStatus = Literal["running", "completed", "failed"]
ForecastInterval = Literal["hourly", "daily", "weekly"]
ModelTaskType = Literal["demand_forecast", "anomaly_detection", "schedule_optimization"]
ModelStatus = Literal["registered", "shadow", "active", "retired"]

MAX_FORECAST_POINTS_PER_REQUEST = 5000


class MlModelSummary(BaseModel):
    """Read-only ML model registry metadata attached to persisted forecast/anomaly runs."""

    id: str
    organization_id: str | None = None
    model_key: str
    version: str
    task_type: ModelTaskType
    algorithm_name: str
    status: ModelStatus
    metrics_json: dict[str, Any] | None = None
    hyperparameters_json: dict[str, Any] | None = None
    training_dataset_ref: str | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class MlModelListResponse(BaseModel):
    """Paginated read-only list of authorized ML model registry entries."""

    items: list[MlModelSummary]
    meta: PaginationMeta


class ForecastPointInput(BaseModel):
    """Single forecast interval point to persist under a server-validated ForecastRun."""

    model_config = ConfigDict(extra="forbid")

    step_index: int = Field(..., ge=0)
    target_timestamp: datetime
    predicted_value: Decimal = Field(..., ge=0, max_digits=14, decimal_places=4)
    lower_bound: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    upper_bound: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    is_peak_risk: bool = False
    peak_risk_level: str | None = Field(default=None, min_length=1, max_length=24)

    @model_validator(mode="after")
    def _validate_prediction_bounds(self) -> "ForecastPointInput":
        if self.lower_bound is not None and self.upper_bound is not None:
            if self.upper_bound < self.lower_bound:
                raise ValueError("upper_bound must be greater than or equal to lower_bound.")
        if self.lower_bound is not None and self.lower_bound > self.predicted_value:
            raise ValueError("lower_bound must be less than or equal to predicted_value.")
        if self.upper_bound is not None and self.upper_bound < self.predicted_value:
            raise ValueError("upper_bound must be greater than or equal to predicted_value.")
        return self


class ForecastRunCreateRequest(BaseModel):
    """Create a ForecastRun record with optional inline ForecastPoint results (atomic transaction)."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    dataset_id: str = Field(..., min_length=1, max_length=36)
    model_registry_id: str | None = Field(default=None, min_length=1, max_length=36)
    method_name: str = Field(default="holt_linear", min_length=1, max_length=80)
    result_origin: ResultOrigin = "statistical_engine"
    status: RunStatus = "completed"
    target_metric: str = Field(default="energy_kwh", min_length=1, max_length=32)
    interval_granularity: ForecastInterval = "daily"
    horizon_steps: int = Field(..., ge=1, le=MAX_FORECAST_POINTS_PER_REQUEST)
    peak_risk_threshold_kw: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    parameters_json: dict[str, Any] | None = None
    summary_metrics_json: dict[str, Any] | None = None
    points: list[ForecastPointInput] | None = Field(default=None, max_length=MAX_FORECAST_POINTS_PER_REQUEST)

    @model_validator(mode="after")
    def _validate_inline_points(self) -> "ForecastRunCreateRequest":
        if self.status == "failed" and self.points:
            raise ValueError("Cannot attach forecast points to a run created with status 'failed'.")
        if self.points is not None:
            seen: set[int] = set()
            for pt in self.points:
                if pt.step_index >= self.horizon_steps:
                    raise ValueError(
                        f"Forecast point step_index {pt.step_index} must be less than horizon_steps ({self.horizon_steps})."
                    )
                if pt.step_index in seen:
                    raise ValueError(f"Duplicate step_index {pt.step_index} in request payload.")
                seen.add(pt.step_index)
        return self


class ForecastRunUpdateRequest(BaseModel):
    """Update permitted lifecycle metadata on an existing ForecastRun."""

    model_config = ConfigDict(extra="forbid")

    status: RunStatus | None = None
    summary_metrics_json: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _require_any_field(self) -> "ForecastRunUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status cannot be null.")
        return self


class ForecastPointsBatchRequest(BaseModel):
    """Bulk persist forecast points under an existing ForecastRun."""

    model_config = ConfigDict(extra="forbid")

    points: list[ForecastPointInput] = Field(..., min_length=1, max_length=MAX_FORECAST_POINTS_PER_REQUEST)

    @model_validator(mode="after")
    def _validate_unique_steps(self) -> "ForecastPointsBatchRequest":
        seen: set[int] = set()
        for pt in self.points:
            if pt.step_index in seen:
                raise ValueError(f"Duplicate step_index {pt.step_index} in request payload.")
            seen.add(pt.step_index)
        return self


class ForecastPointResponse(BaseModel):
    """Serialized ForecastPoint row."""

    id: str
    forecast_run_id: str
    step_index: int
    target_timestamp: datetime
    predicted_value: Decimal
    lower_bound: Decimal | None = None
    upper_bound: Decimal | None = None
    is_peak_risk: bool
    peak_risk_level: str | None = None
    created_at: datetime
    updated_at: datetime


class ForecastPointListResponse(BaseModel):
    """Paginated list of ForecastPoint records."""

    forecast_run_id: str
    items: list[ForecastPointResponse]
    meta: PaginationMeta


class ForecastPointsBatchResponse(BaseModel):
    """Summary returned after persisting a batch of ForecastPoint records."""

    forecast_run_id: str
    persisted_count: int = Field(ge=0)
    total_point_count: int = Field(ge=0)


class ForecastRunResponse(BaseModel):
    """Serialized ForecastRun metadata preserving model/version and evaluation context."""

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
    target_metric: str
    interval_granularity: ForecastInterval
    horizon_steps: int
    peak_risk_threshold_kw: Decimal | None = None
    parameters_json: dict[str, Any] | None = None
    summary_metrics_json: dict[str, Any] | None = None
    point_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class ForecastRunListResponse(BaseModel):
    """Paginated list of ForecastRun records."""

    items: list[ForecastRunResponse]
    meta: PaginationMeta


MAX_PREDICT_HISTORY_HOURS = 2000


class ForecastPredictNextHourRequest(BaseModel):
    """Request a one-step-ahead (next 1 hour) ML energy consumption prediction from stored history.

    This model strictly supports one-step-ahead hourly prediction only; multi-hour
    horizons and daily/weekly intervals are intentionally rejected.
    """

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    dataset_id: str = Field(..., min_length=1, max_length=36)
    equipment_id: str | None = Field(default=None, min_length=1, max_length=36)
    model_registry_id: str | None = Field(default=None, min_length=1, max_length=36)
    cutoff_at: datetime | None = None
    history_hours: int = Field(default=168, ge=168, le=MAX_PREDICT_HISTORY_HOURS)
    interval_granularity: Literal["hourly"] = "hourly"
    horizon_steps: Literal[1] = 1
    target_metric: Literal["energy_kwh"] = "energy_kwh"
    peak_risk_threshold_kw: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    persist: bool = True


class ForecastPredictNextHourResponse(BaseModel):
    """Response for a one-step-ahead hourly ML energy prediction."""

    prediction_type: Literal["one-step-ahead"] = "one-step-ahead"
    prediction_timestamp: datetime
    predicted_energy_kwh: Decimal = Field(ge=0)
    unit: Literal["kWh"] = "kWh"
    frequency: str = "1 hour"
    interval_granularity: Literal["hourly"] = "hourly"
    forecast_horizon_steps: Literal[1] = 1
    target_metric: Literal["energy_kwh"] = "energy_kwh"
    feature_count: int = Field(ge=1)
    model_name: str
    model_version: str
    algorithm_name: str
    model_sha256: str
    model_registry_id: str | None = None
    history_start_at: datetime
    history_end_at: datetime
    history_record_count: int = Field(ge=168)
    equipment_id: str | None = None
    is_peak_risk: bool = False
    peak_risk_level: str | None = None
    persisted: bool
    forecast_run_id: str | None = None
    forecast_run: ForecastRunResponse | None = None

