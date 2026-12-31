"""Environment-driven application configuration for the PowerWise backend."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_SECRET_MARKERS = (
    "change_me",
    "changeme",
    "your_secret",
    "your-secret",
    "placeholder",
    "replace_me",
    "default_secret",
    "example",
)


def is_insecure_jwt_secret(secret: str) -> bool:
    """Return True if a JWT secret is empty, too short, or matches common placeholders."""
    cleaned = (secret or "").strip()
    if len(cleaned) < 32:
        return True
    lowered = cleaned.lower()
    return any(marker in lowered for marker in _INSECURE_SECRET_MARKERS)


def normalize_database_url(url: str) -> str:
    """Normalize hosted PostgreSQL URLs (postgres://, postgresql://) for psycopg v3."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("postgres://"):
        return f"postgresql+psycopg://{cleaned[len('postgres://'):]}"
    if cleaned.startswith("postgresql://"):
        return f"postgresql+psycopg://{cleaned[len('postgresql://'):]}"
    return cleaned


class Settings(BaseSettings):
    """Application settings loaded from environment variables or backend/.env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "PowerWise API"
    app_version: str = "0.1.0"
    app_env: Literal["development", "testing", "production"] = "development"
    app_debug: bool = True
    api_v1_prefix: str = "/api/v1"

    # Left empty by default so Stage 4 never connects to a database unexpectedly.
    database_url: str = ""

    # JWT settings — must be supplied via environment in production.
    jwt_secret_key: str = ""
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_expire_minutes: int = Field(default=60, ge=5, le=10080)

    # Comma-separated list of allowed browser origins (no wildcards with credentials).
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173"

    # Matches frontend MAX_CSV_FILE_SIZE_BYTES (25 MB) in src/utils/csvParser.js.
    max_upload_size_bytes: int = Field(default=25 * 1024 * 1024, gt=0)
    upload_dir: str = "./storage/uploads"

    # Stage 5 ML inference settings — trusted, server-controlled artifacts only.
    ml_models_dir: str = "./app/ml/artifacts"
    ml_forecast_model_subdir: str = "energy_forecast_v1"
    ml_max_artifact_size_bytes: int = Field(default=100 * 1024 * 1024, gt=0)

    # PowerWise AI Advisor settings — Gemini API key MUST remain strictly server-side.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"
    advisor_timeout_seconds: float = Field(default=45.0, gt=0.0, le=120.0)
    advisor_max_history_turns: int = Field(default=12, ge=1, le=30)
    advisor_max_message_chars: int = Field(default=2000, ge=100, le=8000)
    advisor_max_output_tokens: int = Field(default=4096, ge=128, le=8192)

    @field_validator("api_v1_prefix")
    @classmethod
    def _normalize_prefix(cls, value: str) -> str:
        cleaned = (value or "/api/v1").strip()
        if not cleaned.startswith("/"):
            cleaned = f"/{cleaned}"
        return cleaned.rstrip("/") or "/api/v1"

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @field_validator("cors_origins")
    @classmethod
    def _validate_cors_origins(cls, value: str) -> str:
        origins = [origin.strip().rstrip("/") for origin in (value or "").split(",") if origin.strip()]
        if any(origin == "*" or "*" in origin for origin in origins):
            raise ValueError(
                "Wildcard origins ('*') are not allowed in CORS_ORIGINS when credentials are enabled."
            )
        return ",".join(origins)

    @field_validator("ml_forecast_model_subdir")
    @classmethod
    def _validate_ml_subdir(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned or cleaned.startswith("."):
            raise ValueError("ML_FORECAST_MODEL_SUBDIR must be a single safe directory name without path separators.")
        return cleaned

    @field_validator("gemini_model")
    @classmethod
    def _validate_gemini_model(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError("GEMINI_MODEL must be a valid non-empty model identifier without whitespace.")
        return cleaned

    @model_validator(mode="after")
    def _validate_production_security(self) -> Settings:
        if self.app_env == "production":
            if self.app_debug:
                raise ValueError("APP_DEBUG must be false when APP_ENV is set to 'production'.")
            if is_insecure_jwt_secret(self.jwt_secret_key):
                raise ValueError(
                    "JWT_SECRET_KEY must be a non-placeholder random secret of at least 32 characters in production."
                )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_database_configured(self) -> bool:
        return bool(self.database_url and self.database_url.strip())

    @property
    def is_advisor_configured(self) -> bool:
        key = (self.gemini_api_key or "").strip()
        if not key:
            return False
        lowered = key.lower()
        if lowered in ("my_gemini_api_key", "your_gemini_api_key") or any(
            marker in lowered for marker in _INSECURE_SECRET_MARKERS
        ):
            return False
        return True


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
