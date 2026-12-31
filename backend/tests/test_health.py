"""Phase 4.1 verification tests: config, lazy DB, security, CORS, error envelope, and health."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
import secrets

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.database import get_engine, reset_database_state
from app.core.errors import NotImplementedFeatureError, PowerWiseAPIError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.main import create_app


@pytest.fixture(autouse=True)
def _reset_caches(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Clear settings cache and DB state around each test."""
    get_settings.cache_clear()
    reset_database_state()
    for env_key in ("DATABASE_URL", "JWT_SECRET_KEY", "JWT_ALGORITHM", "APP_ENV", "APP_DEBUG", "CORS_ORIGINS"):
        monkeypatch.delenv(env_key, raising=False)
    yield
    get_settings.cache_clear()
    reset_database_state()


def test_health_endpoint_without_database() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "PowerWise API"
    assert body["database"] == "not_configured"
    assert body["stage"] == "4.1"


def test_health_endpoint_reports_configured_without_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@127.0.0.1:59999/nonexistent")
    app = create_app()
    client = TestClient(app)

    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["database"] == "configured_not_connected"


def test_cors_headers_allow_vite_origin() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_not_found_uses_unified_error_envelope() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert isinstance(body["error"]["message"], str)


def test_not_implemented_error_envelope() -> None:
    app = create_app()

    @app.get("/api/v1/_test/501")
    def _stub() -> None:
        raise NotImplementedFeatureError("Planned for Stage 5 ML integration.")

    client = TestClient(app)
    response = client.get("/api/v1/_test/501")
    assert response.status_code == 501
    body = response.json()
    assert body["error"]["code"] == "NOT_IMPLEMENTED"
    assert "Stage 5" in body["error"]["message"]


def test_settings_defaults_match_frontend_limits() -> None:
    settings = Settings()
    assert settings.max_upload_size_bytes == 25 * 1024 * 1024
    assert settings.api_v1_prefix == "/api/v1"
    assert "http://localhost:3000" in settings.cors_origin_list
    assert settings.is_database_configured is False


def test_get_engine_raises_when_database_url_missing() -> None:
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        get_engine()


def test_password_hashing_and_verification() -> None:
    pw = "StrongFactoryPass!2026"
    pw_hash = hash_password(pw)
    assert pw_hash != pw
    assert verify_password(pw, pw_hash) is True
    assert verify_password("WrongPassword", pw_hash) is False
    assert verify_password("", pw_hash) is False


def test_jwt_create_decode_and_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_SECRET_KEY", secrets.token_urlsafe(48))
    get_settings.cache_clear()

    token = create_access_token("user-123", extra_claims={"role": "Operations Manager"})
    decoded = decode_access_token(token)
    assert decoded["sub"] == "user-123"
    assert decoded["role"] == "Operations Manager"

    expired = create_access_token("user-123", expires_delta=timedelta(seconds=-1))
    with pytest.raises(PowerWiseAPIError) as exc_info:
        decode_access_token(expired)
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "TOKEN_EXPIRED"


def test_jwt_requires_configured_secret() -> None:
    with pytest.raises(PowerWiseAPIError) as exc_info:
        create_access_token("user-123")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "AUTH_NOT_CONFIGURED"


def test_cors_rejects_wildcard_origin() -> None:
    with pytest.raises(ValidationError, match="Wildcard origins"):
        Settings(cors_origins="*")


def test_cors_does_not_allow_unknown_origin() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://untrusted.example.invalid",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.headers.get("access-control-allow-origin") is None


def test_production_rejects_debug_and_insecure_jwt_secret() -> None:
    valid_secret = secrets.token_urlsafe(48)

    with pytest.raises(ValidationError, match="APP_DEBUG"):
        Settings(app_env="production", app_debug=True, jwt_secret_key=valid_secret)

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(app_env="production", app_debug=False, jwt_secret_key="")

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(app_env="production", app_debug=False, jwt_secret_key="too-short")

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            app_env="production",
            app_debug=False,
            jwt_secret_key="CHANGE_ME_PLACEHOLDER_SECRET_VALUE_1234567890",
        )

    prod_settings = Settings(app_env="production", app_debug=False, jwt_secret_key=valid_secret)
    assert prod_settings.app_env == "production"
    assert prod_settings.app_debug is False


def test_jwt_algorithm_rejects_none() -> None:
    with pytest.raises(ValidationError):
        Settings(jwt_algorithm="none")  # type: ignore[arg-type]

