"""Pydantic schemas for the PowerWise AI Advisor (proactive insights & chatbot).

Designed with an optional ``conversation_id`` and explicit ``history_storage_mode`` so
Phase 2 can introduce database-backed conversation persistence without breaking API
consumers.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AdvisorInsightType = Literal["forecast", "anomaly", "schedule", "overview"]
AdvisorHistoryStorageMode = Literal["stateless"]
AdvisorMessageRole = Literal["user", "assistant"]
AdvisorPriority = Literal["high", "medium", "low"]


def _clean_optional_id(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class AdvisorContextRefs(BaseModel):
    """Optional organization-scoped entity references used to ground Advisor responses."""

    model_config = ConfigDict(extra="forbid")

    facility_id: str | None = Field(default=None, max_length=36)
    dataset_id: str | None = Field(default=None, max_length=36)
    forecast_run_id: str | None = Field(default=None, max_length=36)
    anomaly_run_id: str | None = Field(default=None, max_length=36)
    schedule_run_id: str | None = Field(default=None, max_length=36)

    @field_validator(
        "facility_id",
        "dataset_id",
        "forecast_run_id",
        "anomaly_run_id",
        "schedule_run_id",
    )
    @classmethod
    def _strip_ids(cls, value: str | None) -> str | None:
        return _clean_optional_id(value)


class AdvisorChatMessage(BaseModel):
    """Single bounded conversation turn supplied for stateless Phase 1 chat context."""

    model_config = ConfigDict(extra="forbid")

    role: AdvisorMessageRole
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def _strip_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message content must not be blank.")
        return cleaned


class AdvisorInsightRequest(BaseModel):
    """Request automatic plain-language insights grounded in org-scoped PowerWise data."""

    model_config = ConfigDict(extra="forbid")

    insight_type: AdvisorInsightType = "forecast"
    context_refs: AdvisorContextRefs = Field(default_factory=AdvisorContextRefs)


class AdvisorChatRequest(BaseModel):
    """Request an interactive AI Advisor chat turn grounded in org-scoped PowerWise data."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=8000)
    history: list[AdvisorChatMessage] = Field(default_factory=list, max_length=30)
    conversation_id: str | None = Field(default=None, max_length=64)
    context_refs: AdvisorContextRefs = Field(default_factory=AdvisorContextRefs)

    @field_validator("message")
    @classmethod
    def _strip_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message must not be blank.")
        return cleaned

    @field_validator("conversation_id")
    @classmethod
    def _clean_conversation_id(cls, value: str | None) -> str | None:
        return _clean_optional_id(value)


class AdvisorRecommendation(BaseModel):
    """Actionable, data-supported operational recommendation."""

    action: str = Field(min_length=1, max_length=400)
    rationale: str = Field(min_length=1, max_length=800)
    basis: str = Field(min_length=1, max_length=400)
    expected_impact: str | None = Field(default=None, max_length=400)
    priority: AdvisorPriority = "medium"


class AdvisorImplications(BaseModel):
    """Potential operational implications; explicitly states when backing data is absent."""

    energy: str | None = Field(default=None, max_length=600)
    cost: str | None = Field(default=None, max_length=600)
    production: str | None = Field(default=None, max_length=600)


class AdvisorInsightResponse(BaseModel):
    """Structured proactive AI insight separating facts, recommendations, and uncertainty."""

    insight_type: AdvisorInsightType
    title: str
    plain_language_summary: str
    verified_facts: list[str]
    recommendations: list[AdvisorRecommendation]
    implications: AdvisorImplications
    uncertainty_and_limitations: list[str]
    data_sources_used: list[str]
    unavailable_data: list[str]
    model_used: str
    generated_at: datetime
    history_storage_mode: AdvisorHistoryStorageMode = "stateless"


class AdvisorChatResponse(BaseModel):
    """Structured interactive AI Advisor reply grounded in verified backend data."""

    conversation_id: str
    answer: str
    verified_facts: list[str]
    suggestions: list[str]
    uncertainty_and_limitations: list[str]
    data_sources_used: list[str]
    unavailable_data: list[str]
    follow_up_prompts: list[str]
    model_used: str
    generated_at: datetime
    history_storage_mode: AdvisorHistoryStorageMode = "stateless"


class AdvisorStatusResponse(BaseModel):
    """Safe advisor readiness response (never exposes secrets or key prefixes)."""

    configured: bool
    model: str
    history_storage_mode: AdvisorHistoryStorageMode = "stateless"
    message: str
