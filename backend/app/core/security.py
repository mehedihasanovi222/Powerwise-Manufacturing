"""Password hashing and JWT helpers using bcrypt and PyJWT."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

import bcrypt
import jwt
from fastapi.security import HTTPBearer

from app.core.config import get_settings, is_insecure_jwt_secret
from app.core.errors import PowerWiseAPIError

# Bcrypt silently truncates inputs beyond 72 UTF-8 bytes; enforce explicit limit.
MAX_PASSWORD_BYTES = 72

# Reusable bearer scheme (auto_error=False so handlers can return the unified error envelope).
bearer_scheme = HTTPBearer(auto_error=False)


def _require_jwt_secret() -> str:
    settings = get_settings()
    secret = (settings.jwt_secret_key or "").strip()
    if not secret:
        raise PowerWiseAPIError(
            status_code=503,
            code="AUTH_NOT_CONFIGURED",
            message="Authentication secret is not configured. Set JWT_SECRET_KEY in backend/.env.",
        )
    if settings.app_env == "production" and is_insecure_jwt_secret(secret):
        raise PowerWiseAPIError(
            status_code=503,
            code="AUTH_MISCONFIGURED",
            message=(
                "JWT_SECRET_KEY must be a non-placeholder random secret of at least "
                "32 characters in production."
            ),
        )
    return secret


def hash_password(plain_password: str) -> str:
    """Hash a plain-text password with a fresh bcrypt salt."""
    if not plain_password:
        raise ValueError("Password must not be empty.")
    encoded = plain_password.encode("utf-8")
    if len(encoded) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must not exceed {MAX_PASSWORD_BYTES} UTF-8 bytes.")
    hashed = bcrypt.hashpw(encoded, bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plain-text password against a stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    encoded = plain_password.encode("utf-8")
    if len(encoded) > MAX_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(encoded, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(
    subject: str,
    *,
    extra_claims: dict[str, Any] | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed stateless JWT access token for the given subject identifier."""
    settings = get_settings()
    secret = _require_jwt_secret()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.jwt_expire_minutes))

    payload: dict[str, Any] = {
        "sub": str(subject),
        "jti": str(uuid.uuid4()),
        "typ": "access",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    if extra_claims:
        for key, value in extra_claims.items():
            if key not in {"sub", "jti", "typ", "iat", "exp"}:
                payload[key] = value

    return jwt.encode(payload, secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a signed stateless JWT access token."""
    settings = get_settings()
    secret = _require_jwt_secret()
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "jti", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise PowerWiseAPIError(
            status_code=401,
            code="TOKEN_EXPIRED",
            message="Your session token has expired. Please sign in again.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise PowerWiseAPIError(
            status_code=401,
            code="INVALID_TOKEN",
            message="The provided authentication token is invalid.",
        ) from exc

    if claims.get("typ") != "access" or not str(claims.get("sub", "")).strip():
        raise PowerWiseAPIError(
            status_code=401,
            code="INVALID_TOKEN",
            message="The provided authentication token is invalid.",
        )
    return claims

