"""Pydantic schemas for ProductionOrder and ProductionQueueItem APIs (Phase 4.3.6)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import PaginationMeta

PriorityLevel = Literal["low", "medium", "high", "urgent"]
OrderStatus = Literal[
    "incomplete",
    "draft",
    "queued",
    "scheduled",
    "in_progress",
    "completed",
    "cancelled",
]
OrderOrigin = Literal["manual_entry", "imported_dataset"]
QueueItemStatus = Literal["queued", "active", "scheduled", "completed", "deferred"]

MAX_ALLOWED_SHIFTS = 16
MAX_REORDER_ITEMS = 500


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


class ProductionOrderCreateRequest(BaseModel):
    """Create a tenant-scoped ProductionOrder without fabricating missing quantities."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    equipment_id: str | None = Field(default=None, min_length=1, max_length=36)
    source_dataset_id: str | None = Field(default=None, min_length=1, max_length=36)
    order_code: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=200)
    product_name: str | None = Field(default=None, max_length=160)
    priority: PriorityLevel = "medium"
    status: OrderStatus = "draft"
    source_origin: OrderOrigin = "manual_entry"
    required_quantity: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    production_duration_hours: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=4)
    available_capacity_per_hr: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    earliest_start_at: datetime | None = None
    due_at: datetime | None = None
    allowed_shifts_json: list[str] | None = Field(default=None, max_length=MAX_ALLOWED_SHIFTS)
    estimated_energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_peak_kw: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_tariff_rate: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("order_code")
    @classmethod
    def _clean_order_code(cls, v: str) -> str:
        return _strip_required(v, "order_code")

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        return _strip_required(v, "name")

    @field_validator("product_name", "notes")
    @classmethod
    def _clean_optional_text(cls, v: str | None) -> str | None:
        return _strip_optional(v)

    @field_validator("allowed_shifts_json")
    @classmethod
    def _clean_allowed_shifts(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in v:
            token = item.strip()
            if not token:
                raise ValueError("allowed_shifts_json entries cannot be blank.")
            if len(token) > 80:
                raise ValueError("allowed_shifts_json entry exceeds maximum length of 80 characters.")
            if token not in seen:
                cleaned.append(token)
                seen.add(token)
        return cleaned

    @model_validator(mode="after")
    def _validate_order_consistency(self) -> "ProductionOrderCreateRequest":
        if self.earliest_start_at is not None and self.due_at is not None:
            if self.due_at < self.earliest_start_at:
                raise ValueError("due_at must be greater than or equal to earliest_start_at.")
        if self.source_origin == "imported_dataset" and self.source_dataset_id is None:
            raise ValueError("source_dataset_id is required when source_origin is 'imported_dataset'.")
        return self


class ProductionOrderUpdateRequest(BaseModel):
    """Update permitted mutable fields on an existing non-archived ProductionOrder."""

    model_config = ConfigDict(extra="forbid")

    equipment_id: str | None = Field(default=None, min_length=1, max_length=36)
    order_code: str | None = Field(default=None, min_length=1, max_length=120)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    product_name: str | None = Field(default=None, max_length=160)
    priority: PriorityLevel | None = None
    status: OrderStatus | None = None
    required_quantity: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    production_duration_hours: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=4)
    available_capacity_per_hr: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    earliest_start_at: datetime | None = None
    due_at: datetime | None = None
    allowed_shifts_json: list[str] | None = Field(default=None, max_length=MAX_ALLOWED_SHIFTS)
    estimated_energy_kwh: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_peak_kw: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    estimated_tariff_rate: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=6)
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("order_code")
    @classmethod
    def _clean_order_code(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _strip_required(v, "order_code")

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _strip_required(v, "name")

    @field_validator("product_name", "notes")
    @classmethod
    def _clean_optional_text(cls, v: str | None) -> str | None:
        return _strip_optional(v)

    @field_validator("allowed_shifts_json")
    @classmethod
    def _clean_allowed_shifts(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in v:
            token = item.strip()
            if not token:
                raise ValueError("allowed_shifts_json entries cannot be blank.")
            if len(token) > 80:
                raise ValueError("allowed_shifts_json entry exceeds maximum length of 80 characters.")
            if token not in seen:
                cleaned.append(token)
                seen.add(token)
        return cleaned

    @model_validator(mode="after")
    def _validate_non_nullable_and_window(self) -> "ProductionOrderUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        for required_col in ("order_code", "name", "priority", "status"):
            if required_col in self.model_fields_set and getattr(self, required_col) is None:
                raise ValueError(f"{required_col} cannot be null.")
        if self.earliest_start_at is not None and self.due_at is not None:
            if self.due_at < self.earliest_start_at:
                raise ValueError("due_at must be greater than or equal to earliest_start_at.")
        return self


class ProductionOrderResponse(BaseModel):
    """Serialized ProductionOrder preserving NULLs for missing/incomplete measurements."""

    id: str
    organization_id: str
    facility_id: str
    equipment_id: str | None = None
    source_dataset_id: str | None = None
    created_by_user_id: str | None = None
    order_code: str
    name: str
    product_name: str | None = None
    priority: PriorityLevel
    status: OrderStatus
    source_origin: OrderOrigin
    required_quantity: Decimal | None = None
    production_duration_hours: Decimal | None = None
    available_capacity_per_hr: Decimal | None = None
    earliest_start_at: datetime | None = None
    due_at: datetime | None = None
    allowed_shifts_json: list[str] | None = None
    estimated_energy_kwh: Decimal | None = None
    estimated_peak_kw: Decimal | None = None
    estimated_tariff_rate: Decimal | None = None
    notes: str | None = None
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProductionOrderListResponse(BaseModel):
    """Paginated list of ProductionOrder records."""

    items: list[ProductionOrderResponse]
    meta: PaginationMeta


class ProductionQueueItemCreateRequest(BaseModel):
    """Add an existing org-scoped ProductionOrder to its facility queue."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    production_order_id: str = Field(..., min_length=1, max_length=36)
    queue_position: int | None = Field(default=None, ge=0)
    priority_override: PriorityLevel | None = None
    queue_status: QueueItemStatus = "queued"
    deadline_risk_flag: bool = False
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _strip_optional(v)


class ProductionQueueItemUpdateRequest(BaseModel):
    """Update priority, status, risk flag, position, or notes on a queue entry."""

    model_config = ConfigDict(extra="forbid")

    queue_position: int | None = Field(default=None, ge=0)
    priority_override: PriorityLevel | None = None
    queue_status: QueueItemStatus | None = None
    deadline_risk_flag: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, v: str | None) -> str | None:
        return _strip_optional(v)

    @model_validator(mode="after")
    def _validate_non_nullable(self) -> "ProductionQueueItemUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        for required_col in ("queue_position", "queue_status", "deadline_risk_flag"):
            if required_col in self.model_fields_set and getattr(self, required_col) is None:
                raise ValueError(f"{required_col} cannot be null.")
        return self


class ProductionQueueReorderRequest(BaseModel):
    """Atomically assign contiguous 0..N-1 queue positions for a facility queue."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str = Field(..., min_length=1, max_length=36)
    ordered_item_ids: list[str] = Field(..., min_length=1, max_length=MAX_REORDER_ITEMS)

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> "ProductionQueueReorderRequest":
        cleaned: list[str] = []
        seen: set[str] = set()
        for item_id in self.ordered_item_ids:
            val = item_id.strip()
            if not val:
                raise ValueError("ordered_item_ids entries cannot be blank.")
            if val in seen:
                raise ValueError(f"Duplicate queue item ID '{val}' in ordered_item_ids.")
            seen.add(val)
            cleaned.append(val)
        self.ordered_item_ids = cleaned
        return self


class ProductionQueueOrderSummary(BaseModel):
    """Read-only summary of the linked ProductionOrder returned with a queue item."""

    id: str
    order_code: str
    name: str
    priority: PriorityLevel
    status: OrderStatus
    due_at: datetime | None = None
    required_quantity: Decimal | None = None
    production_duration_hours: Decimal | None = None
    archived_at: datetime | None = None


class ProductionQueueItemResponse(BaseModel):
    """Serialized ProductionQueueItem entry with optional parent order summary."""

    id: str
    organization_id: str
    facility_id: str
    production_order_id: str
    updated_by_user_id: str | None = None
    queue_position: int
    priority_override: PriorityLevel | None = None
    queue_status: QueueItemStatus
    deadline_risk_flag: bool
    notes: str | None = None
    production_order: ProductionQueueOrderSummary | None = None
    created_at: datetime
    updated_at: datetime


class ProductionQueueListResponse(BaseModel):
    """Paginated list of ProductionQueueItem records."""

    items: list[ProductionQueueItemResponse]
    meta: PaginationMeta


class ProductionQueueReorderResponse(BaseModel):
    """Result returned after atomically reordering a facility's production queue."""

    facility_id: str
    reordered_count: int = Field(ge=0)
    items: list[ProductionQueueItemResponse]


class ProductionQueueDeleteResponse(BaseModel):
    """Confirmation returned after removing a queue entry (order record is preserved)."""

    deleted_id: str
    facility_id: str
    production_order_id: str
