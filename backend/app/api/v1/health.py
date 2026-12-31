"""Health endpoint for local readiness verification (no live DB connection required)."""

from __future__ import annotations

from fastapi import APIRouter

from app.core.config import get_settings
from app.schemas.common import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse, summary="Check API health")
def get_health() -> HealthResponse:
    """Return service status without attempting to open a database connection."""
    settings = get_settings()
    db_status = "configured_not_connected" if settings.is_database_configured else "not_configured"
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        database=db_status,
        stage="4.1",
    )
