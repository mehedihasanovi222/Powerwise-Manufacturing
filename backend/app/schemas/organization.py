"""Pydantic schemas for organization, membership, and facility endpoints (Phase 4.3.2)."""

from __future__ import annotations

from datetime import datetime
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.auth import UserPublicResponse
from app.schemas.common import PaginationMeta

_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{2}$")
_CURRENCY_CODE_RE = re.compile(r"^[A-Z]{3}$")


def _clean_required_text(value: str | None, field_name: str) -> str:
    if value is None:
        raise ValueError(f"{field_name} must not be null.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank.")
    return cleaned


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _clean_country_code(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().upper()
    if not cleaned:
        return None
    if not _COUNTRY_CODE_RE.match(cleaned):
        raise ValueError("Country code must be a 2-letter ISO code (e.g., US).")
    return cleaned


def _clean_currency_code(value: str | None) -> str:
    if value is None:
        raise ValueError("Default currency must not be null.")
    cleaned = value.strip().upper()
    if not _CURRENCY_CODE_RE.match(cleaned):
        raise ValueError("Currency code must be a 3-letter ISO code (e.g., USD).")
    return cleaned


class OrganizationResponse(BaseModel):
    """Organization tenant representation."""

    id: str
    name: str
    slug: str
    industry_sector: str | None = None
    country_code: str | None = None
    default_currency: str
    default_timezone: str
    is_active: bool
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class OrganizationUpdateRequest(BaseModel):
    """Permitted organization profile updates.

    Uses extra='forbid' so clients cannot modify id, slug, ownership, roles,
    is_active, or archived_at through this endpoint.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=180)
    industry_sector: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, max_length=2)
    default_currency: str | None = Field(default=None, min_length=3, max_length=3)
    default_timezone: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str:
        return _clean_required_text(value, "Organization name")

    @field_validator("industry_sector")
    @classmethod
    def _validate_industry(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @field_validator("country_code")
    @classmethod
    def _validate_country(cls, value: str | None) -> str | None:
        return _clean_country_code(value)

    @field_validator("default_currency")
    @classmethod
    def _validate_currency(cls, value: str | None) -> str:
        return _clean_currency_code(value)

    @field_validator("default_timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str:
        return _clean_required_text(value, "Default timezone")


class OrganizationMembershipResponse(BaseModel):
    """Safe organization membership listing item (never exposes password_hash)."""

    membership_id: str
    organization_id: str
    user: UserPublicResponse
    role_code: str
    role_name: str
    role_scope: str
    default_facility_id: str | None = None
    status: str
    is_default: bool
    joined_at: datetime | None = None
    created_at: datetime


class OrganizationMembershipListResponse(BaseModel):
    """Paginated list of memberships belonging to an organization."""

    items: list[OrganizationMembershipResponse]
    meta: PaginationMeta


class FacilityCreateRequest(BaseModel):
    """Payload to create a facility inside the path-scoped organization."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=180)
    code: str = Field(min_length=1, max_length=64)
    city: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, max_length=2)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    grid_region_name: str | None = Field(default=None, max_length=120)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _clean_required_text(value, "Facility name")

    @field_validator("code")
    @classmethod
    def _validate_code(cls, value: str) -> str:
        return _clean_required_text(value, "Facility code")

    @field_validator("city", "region", "grid_region_name")
    @classmethod
    def _validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @field_validator("country_code")
    @classmethod
    def _validate_country(cls, value: str | None) -> str | None:
        return _clean_country_code(value)

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        return _clean_required_text(value, "Facility timezone")


class FacilityUpdateRequest(BaseModel):
    """Permitted facility updates (never allows organization_id reassignment or archive mutation)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=180)
    code: str | None = Field(default=None, min_length=1, max_length=64)
    city: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, max_length=2)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    grid_region_name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str:
        return _clean_required_text(value, "Facility name")

    @field_validator("code")
    @classmethod
    def _validate_code(cls, value: str | None) -> str:
        return _clean_required_text(value, "Facility code")

    @field_validator("city", "region", "grid_region_name")
    @classmethod
    def _validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @field_validator("country_code")
    @classmethod
    def _validate_country(cls, value: str | None) -> str | None:
        return _clean_country_code(value)

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str:
        return _clean_required_text(value, "Facility timezone")

    @field_validator("is_active")
    @classmethod
    def _validate_is_active(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("is_active must not be null.")
        return value


class FacilityResponse(BaseModel):
    """Facility representation scoped to an organization."""

    id: str
    organization_id: str
    name: str
    code: str
    city: str | None = None
    region: str | None = None
    country_code: str | None = None
    timezone: str
    grid_region_name: str | None = None
    is_active: bool
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class FacilityListResponse(BaseModel):
    """Paginated list of facilities belonging to an organization."""

    items: list[FacilityResponse]
    meta: PaginationMeta
