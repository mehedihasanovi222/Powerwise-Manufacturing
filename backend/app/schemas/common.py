"""Shared response schemas used across API v1 endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Service readiness payload that never fabricates database connectivity."""

    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str
    database: Literal["not_configured", "configured_not_connected"]
    stage: str = "4.1"


class ErrorDetail(BaseModel):
    """Standardized error detail object."""

    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    """Standardized JSON error envelope."""

    error: ErrorDetail


class PaginationMeta(BaseModel):
    """Pagination metadata returned with list endpoints."""

    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=500)
    total: int = Field(ge=0)
    total_pages: int = Field(ge=0)
