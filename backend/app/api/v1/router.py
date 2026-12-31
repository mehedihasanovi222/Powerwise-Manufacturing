"""Top-level API v1 router aggregating domain sub-routers."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    advisor,
    anomalies,
    audit_logs,
    auth,
    datasets,
    disruptions,
    energy,
    forecasts,
    health,
    notifications,
    organizations,
    preferences,
    production,
    reports,
    scheduling,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(organizations.router)
api_router.include_router(preferences.router)
api_router.include_router(notifications.router)
api_router.include_router(datasets.router)
api_router.include_router(energy.router)
api_router.include_router(disruptions.router)
api_router.include_router(forecasts.router)
api_router.include_router(anomalies.router)
api_router.include_router(production.router)
api_router.include_router(scheduling.router)
api_router.include_router(advisor.router)
api_router.include_router(reports.router)
api_router.include_router(audit_logs.router)
