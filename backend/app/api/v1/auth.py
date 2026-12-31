"""Authentication & tenant-access endpoints (API v1, Phase 4.3.1)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db, get_session_factory
from app.core.dependencies import (
    OrganizationContext,
    get_current_user,
    get_optional_token_claims,
    require_organization_access,
)
from app.core.errors import NotImplementedFeatureError
from app.models.identity import User
from app.schemas.auth import (
    LoginRequest,
    LogoutResponse,
    MeResponse,
    OrganizationAccessResponse,
    PasswordResetRequest,
    RegisterRequest,
    TokenResponse,
)
from app.services.auth_service import (
    authenticate_user,
    get_user_active_memberships,
    record_audit_event,
    register_user,
    serialize_user,
)

logger = logging.getLogger("powerwise.auth")

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


def _try_record_logout_audit(request: Request, claims: dict[str, Any]) -> bool:
    """Attempt best-effort logout audit logging without ever blocking stateless logout."""
    override = request.app.dependency_overrides.get(get_db)
    session: Session | None = None
    override_gen = None
    owns_session = False

    try:
        if override is not None:
            result = override()
            if hasattr(result, "__next__"):
                override_gen = result
                session = next(override_gen)
            else:
                session = result
        elif get_settings().is_database_configured:
            session = get_session_factory()()
            owns_session = True
        else:
            return False

        ip_address, user_agent = _client_meta(request)
        record_audit_event(
            session,
            action="auth.logout",
            entity_type="user",
            entity_id=str(claims.get("sub")),
            actor_user_id=str(claims.get("sub")),
            summary="Client requested logout (stateless JWT; no server-side revocation).",
            changes_json={"jti": claims.get("jti"), "token_invalidated": False},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        session.commit()
        return True
    except Exception:
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
        logger.warning("Logout audit event could not be recorded; continuing client logout.")
        return False
    finally:
        if owns_session and session is not None:
            session.close()
        if override_gen is not None:
            try:
                override_gen.close()
            except Exception:
                pass


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Create a new user (and optional new organization owned as operations_manager)."""
    ip_address, user_agent = _client_meta(request)
    user, token, expires_in, memberships = register_user(
        db,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return TokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=serialize_user(user),
        memberships=memberships,
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Sign in with email and password",
)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Authenticate an active user and issue a signed stateless JWT bearer token."""
    ip_address, user_agent = _client_meta(request)
    user, token, expires_in, memberships = authenticate_user(
        db,
        email=str(payload.email),
        password=payload.password,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return TokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=serialize_user(user),
        memberships=memberships,
    )


@router.get(
    "/me",
    response_model=MeResponse,
    summary="Get the currently authenticated user",
)
def get_me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeResponse:
    """Return the authenticated user's profile and active organization memberships."""
    memberships = get_user_active_memberships(db, current_user.id)
    return MeResponse(user=serialize_user(current_user), memberships=memberships)


@router.post(
    "/logout",
    response_model=LogoutResponse,
    summary="Sign out (stateless JWT client discard)",
)
def logout(
    request: Request,
    claims: dict[str, Any] | None = Depends(get_optional_token_claims),
) -> LogoutResponse:
    """Acknowledge client logout without requiring a DB or falsely claiming revocation.

    Access tokens are stateless JWTs in Phase 4.3.1 (no token/session revocation store is
    provisioned). Clients must discard the bearer token immediately; existing tokens remain
    cryptographically valid until expiration (`exp`). Audit persistence is best-effort.
    """
    audit_recorded = False
    if claims is not None:
        audit_recorded = _try_record_logout_audit(request, claims)

    return LogoutResponse(
        status="ok",
        token_invalidated=False,
        audit_recorded=audit_recorded,
        message=(
            "Logged out on the client. Discard the bearer token immediately. "
            "Because access tokens are stateless JWTs in this phase, previously issued "
            "tokens remain valid until they expire."
        ),
    )


@router.post(
    "/password-reset",
    summary="Request password reset (not implemented)",
)
def request_password_reset(_payload: PasswordResetRequest) -> None:
    """Return honest 501 because no email delivery provider is configured in Stage 4."""
    raise NotImplementedFeatureError(
        "Password reset email delivery is not configured in Stage 4.",
        code="PASSWORD_RESET_NOT_IMPLEMENTED",
    )


@router.get(
    "/organizations/{organization_id}/access",
    response_model=OrganizationAccessResponse,
    summary="Verify caller access and permissions within an organization",
)
def get_organization_access(
    ctx: OrganizationContext = Depends(require_organization_access),
) -> OrganizationAccessResponse:
    """Return the caller's verified organization role and effective permissions."""
    return OrganizationAccessResponse(
        organization_id=ctx.organization.id,
        organization_name=ctx.organization.name,
        organization_slug=ctx.organization.slug,
        membership_id=ctx.membership.id,
        role_code=ctx.role.code,
        role_name=ctx.role.name,
        permissions=sorted(ctx.permissions),
        default_facility_id=ctx.membership.default_facility_id,
    )
