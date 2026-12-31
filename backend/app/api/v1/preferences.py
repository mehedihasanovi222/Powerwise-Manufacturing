"""Authenticated user preference endpoints (Phase 4.3.2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.identity import User
from app.schemas.preferences import (
    UserPreferenceResponse,
    UserPreferenceUpdateRequest,
)
from app.services.settings_service import (
    get_or_create_user_preferences,
    reset_user_preferences,
    update_user_preferences,
)

router = APIRouter(prefix="/preferences", tags=["User Preferences"])


@router.get(
    "",
    response_model=UserPreferenceResponse,
    summary="Get the authenticated user's personal preferences",
)
def get_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserPreferenceResponse:
    """Return personal UI display and notification preferences for the caller."""
    return get_or_create_user_preferences(db, current_user.id)


@router.patch(
    "",
    response_model=UserPreferenceResponse,
    summary="Update the authenticated user's personal preferences",
)
def patch_preferences(
    payload: UserPreferenceUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserPreferenceResponse:
    """Update personal preferences without affecting shared facility settings."""
    return update_user_preferences(db, current_user, payload)


@router.post(
    "/reset",
    response_model=UserPreferenceResponse,
    summary="Reset personal preferences to documented defaults",
)
def post_reset_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserPreferenceResponse:
    """Restore personal display, notification, and default workspace pointers to defaults."""
    return reset_user_preferences(db, current_user)
