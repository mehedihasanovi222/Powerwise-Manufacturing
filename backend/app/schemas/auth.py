"""Pydantic schemas for authentication, current user, and tenant access responses."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.security import MAX_PASSWORD_BYTES


def _validate_password_byte_length(value: str) -> str:
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must not exceed {MAX_PASSWORD_BYTES} UTF-8 bytes.")
    return value


class RegisterRequest(BaseModel):
    """Public registration payload.

    Uses extra='forbid' so untrusted clients cannot smuggle privileged fields such as
    role, role_id, is_active, is_verified, or an existing organization_id.
    """

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    full_name: str = Field(min_length=1, max_length=160)
    job_title: str | None = Field(default=None, max_length=120)
    # Optional name to bootstrap a NEW organization owned by the registrant.
    organization_name: str | None = Field(default=None, min_length=2, max_length=180)

    @field_validator("password")
    @classmethod
    def _check_password_bytes(cls, value: str) -> str:
        return _validate_password_byte_length(value)

    @field_validator("full_name")
    @classmethod
    def _trim_full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Full name must not be blank.")
        return cleaned

    @field_validator("job_title", "organization_name")
    @classmethod
    def _trim_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class LoginRequest(BaseModel):
    """Credential login payload."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=72)

    @field_validator("password")
    @classmethod
    def _check_password_bytes(cls, value: str) -> str:
        return _validate_password_byte_length(value)


class PasswordResetRequest(BaseModel):
    """Placeholder request schema for password reset (returns 501 until email is configured)."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr


class UserPublicResponse(BaseModel):
    """Safe user profile representation (never exposes password_hash)."""

    id: str
    email: EmailStr
    full_name: str
    job_title: str | None = None
    is_active: bool
    is_verified: bool
    last_login_at: datetime | None = None
    created_at: datetime


class MembershipSummary(BaseModel):
    """Active organization membership with effective role and permission codes."""

    membership_id: str
    organization_id: str
    organization_name: str
    organization_slug: str
    role_code: str
    role_name: str
    permissions: list[str]
    default_facility_id: str | None = None
    status: str
    is_default: bool


class TokenResponse(BaseModel):
    """Bearer access token response returned on successful login or registration."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(gt=0)
    user: UserPublicResponse
    memberships: list[MembershipSummary]


class MeResponse(BaseModel):
    """Current authenticated user profile and active organization memberships."""

    user: UserPublicResponse
    memberships: list[MembershipSummary]


class OrganizationAccessResponse(BaseModel):
    """Verified caller access context inside a specific organization."""

    organization_id: str
    organization_name: str
    organization_slug: str
    membership_id: str
    role_code: str
    role_name: str
    permissions: list[str]
    default_facility_id: str | None = None


class LogoutResponse(BaseModel):
    """Explicit stateless-JWT logout response (does not falsely claim revocation)."""

    status: Literal["ok"] = "ok"
    token_invalidated: Literal[False] = False
    audit_recorded: bool = False
    message: str
