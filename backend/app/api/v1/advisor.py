"""Organization-scoped PowerWise AI Advisor API endpoints (proactive insights & chat)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.advisor import (
    AdvisorChatRequest,
    AdvisorChatResponse,
    AdvisorInsightRequest,
    AdvisorInsightResponse,
    AdvisorStatusResponse,
)
from app.services.advisor_service import (
    answer_advisor_chat,
    generate_proactive_insight,
    get_advisor_status,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/advisor",
    tags=["PowerWise AI Advisor"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.get(
    "/status",
    response_model=AdvisorStatusResponse,
    summary="Check whether the backend AI Advisor is configured (no secrets exposed)",
)
def advisor_status(
    _ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
) -> AdvisorStatusResponse:
    return get_advisor_status()


@router.post(
    "/insights",
    response_model=AdvisorInsightResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate grounded automatic AI insights for an org-scoped forecast, anomaly, or schedule run",
)
def post_advisor_insight(
    request: Request,
    payload: AdvisorInsightRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> AdvisorInsightResponse:
    ip_address, user_agent = _client_meta(request)
    return generate_proactive_insight(
        db,
        ctx,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.post(
    "/chat",
    response_model=AdvisorChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Ask the PowerWise AI Advisor a grounded question with bounded stateless conversation context",
)
def post_advisor_chat(
    request: Request,
    payload: AdvisorChatRequest,
    ctx: OrganizationContext = Depends(require_permissions("analytics:read")),
    db: Session = Depends(get_db),
) -> AdvisorChatResponse:
    ip_address, user_agent = _client_meta(request)
    return answer_advisor_chat(
        db,
        ctx,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )
