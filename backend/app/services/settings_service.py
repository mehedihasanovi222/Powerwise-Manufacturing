"""Personal user preferences and shared facility operational settings services (Phase 4.3.2).

Strictly separates per-user display/notification preferences (user_preferences)
from shared operational defaults (factory_settings). Reuses existing Phase 4.2 tables.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.base import utc_now
from app.models.identity import (
    Facility,
    Organization,
    OrganizationMembership,
    Role,
    User,
    UserPreference,
)
from app.models.reporting import FactorySettings
from app.schemas.preferences import (
    FactorySettingsResponse,
    FactorySettingsUpdateRequest,
    UserPreferenceResponse,
    UserPreferenceUpdateRequest,
)
from app.services.auth_service import record_audit_event

DEFAULT_PREFERENCES: dict[str, object] = {
    "default_organization_id": None,
    "default_facility_id": None,
    "display_energy_unit": "kWh",
    "date_format": "YYYY-MM-DD",
    "time_format": "24h",
    "locale": "en-US",
    "notify_in_app": True,
    "notify_anomaly_alerts": True,
    "notify_demand_alerts": True,
    "notify_disruption_alerts": True,
    "sidebar_collapsed": False,
}

DEFAULT_OPERATING_HOURS = Decimal("24.00")


def _serialize_user_preference(pref: UserPreference) -> UserPreferenceResponse:
    return UserPreferenceResponse(
        id=pref.id,
        user_id=pref.user_id,
        default_organization_id=pref.default_organization_id,
        default_facility_id=pref.default_facility_id,
        display_energy_unit=pref.display_energy_unit,
        date_format=pref.date_format,
        time_format=pref.time_format,
        locale=pref.locale,
        notify_in_app=pref.notify_in_app,
        notify_anomaly_alerts=pref.notify_anomaly_alerts,
        notify_demand_alerts=pref.notify_demand_alerts,
        notify_disruption_alerts=pref.notify_disruption_alerts,
        sidebar_collapsed=pref.sidebar_collapsed,
        created_at=pref.created_at,
        updated_at=pref.updated_at,
    )


def _serialize_factory_settings(
    *,
    settings_row: FactorySettings | None,
    organization: Organization,
    facility: Facility,
) -> FactorySettingsResponse:
    if settings_row is None:
        return FactorySettingsResponse(
            id=None,
            organization_id=organization.id,
            facility_id=facility.id,
            default_currency=organization.default_currency,
            default_energy_unit="kWh",
            operating_hours_per_day=DEFAULT_OPERATING_HOURS,
            default_demand_limit_kw=None,
            default_tariff_rate=None,
            backup_tariff_rate=None,
            anomaly_z_threshold=None,
            production_calendar_json=None,
            is_initialized=False,
            created_at=None,
            updated_at=None,
        )
    return FactorySettingsResponse(
        id=settings_row.id,
        organization_id=settings_row.organization_id,
        facility_id=settings_row.facility_id,
        default_currency=settings_row.default_currency,
        default_energy_unit=settings_row.default_energy_unit,
        operating_hours_per_day=settings_row.operating_hours_per_day,
        default_demand_limit_kw=settings_row.default_demand_limit_kw,
        default_tariff_rate=settings_row.default_tariff_rate,
        backup_tariff_rate=settings_row.backup_tariff_rate,
        anomaly_z_threshold=settings_row.anomaly_z_threshold,
        production_calendar_json=settings_row.production_calendar_json,
        is_initialized=True,
        created_at=settings_row.created_at,
        updated_at=settings_row.updated_at,
    )


def _assert_active_org_membership(db: Session, user_id: str, organization_id: str) -> None:
    stmt = (
        select(OrganizationMembership.id)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .join(Role, Role.id == OrganizationMembership.role_id)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == "active",
            Organization.is_active.is_(True),
            Organization.archived_at.is_(None),
            Role.scope == "organization",
        )
    )
    if db.scalar(stmt) is None:
        raise PowerWiseAPIError(
            status_code=403,
            code="ORGANIZATION_ACCESS_DENIED",
            message="You do not have active access to the selected default organization.",
        )


def get_or_create_user_preferences(db: Session, user_id: str) -> UserPreferenceResponse:
    """Return the authenticated user's preferences, initializing defaults if absent."""
    pref = db.scalar(select(UserPreference).where(UserPreference.user_id == user_id))
    if pref is not None:
        return _serialize_user_preference(pref)

    pref = UserPreference(user_id=user_id, **DEFAULT_PREFERENCES)
    db.add(pref)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(UserPreference).where(UserPreference.user_id == user_id))
        if existing is not None:
            return _serialize_user_preference(existing)
        raise
    except Exception:
        db.rollback()
        raise
    return _serialize_user_preference(pref)


def update_user_preferences(
    db: Session,
    user: User,
    payload: UserPreferenceUpdateRequest,
) -> UserPreferenceResponse:
    """Update personal preferences strictly for the authenticated user."""
    pref = db.scalar(select(UserPreference).where(UserPreference.user_id == user.id))
    fields_set = payload.model_fields_set
    previous_org_id = pref.default_organization_id if pref is not None else None
    target_org_id = (
        payload.default_organization_id
        if "default_organization_id" in fields_set
        else previous_org_id
    )
    target_facility_id = pref.default_facility_id if pref is not None else None

    if "default_organization_id" in fields_set:
        if target_org_id is not None:
            _assert_active_org_membership(db, user.id, target_org_id)
        if target_org_id != previous_org_id and "default_facility_id" not in fields_set:
            # Clear stale default facility when switching or removing default organization.
            target_facility_id = None

    if "default_facility_id" in fields_set:
        target_facility_id = payload.default_facility_id
        if target_facility_id is not None:
            if target_org_id is None:
                raise PowerWiseAPIError(
                    status_code=400,
                    code="DEFAULT_ORGANIZATION_REQUIRED",
                    message="Select a default organization before setting a default facility.",
                )
            _assert_active_org_membership(db, user.id, target_org_id)
            get_org_scoped_resource(
                db,
                Facility,
                target_facility_id,
                target_org_id,
                resource_name="Facility",
                allow_archived=False,
            )

    created = False
    if pref is None:
        pref = UserPreference(user_id=user.id, **DEFAULT_PREFERENCES)
        db.add(pref)
        created = True

    pref.default_organization_id = target_org_id
    pref.default_facility_id = target_facility_id

    for field_name in fields_set - {"default_organization_id", "default_facility_id"}:
        setattr(pref, field_name, getattr(payload, field_name))

    if not created and not fields_set:
        return _serialize_user_preference(pref)

    pref.updated_at = utc_now()
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return _serialize_user_preference(pref)


def reset_user_preferences(db: Session, user: User) -> UserPreferenceResponse:
    """Reset the authenticated user's preferences to documented PowerWise defaults."""
    pref = db.scalar(select(UserPreference).where(UserPreference.user_id == user.id))
    if pref is None:
        pref = UserPreference(user_id=user.id, **DEFAULT_PREFERENCES)
        db.add(pref)
    else:
        for key, default_value in DEFAULT_PREFERENCES.items():
            setattr(pref, key, default_value)
        pref.updated_at = utc_now()

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return _serialize_user_preference(pref)


def get_factory_settings(
    db: Session,
    ctx: OrganizationContext,
    facility_id: str,
) -> FactorySettingsResponse:
    """Return shared operational settings for an authorized facility without mutating on GET."""
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        ctx.organization.id,
        resource_name="Facility",
        allow_archived=False,
    )
    settings_row = db.scalar(
        select(FactorySettings).where(
            FactorySettings.organization_id == ctx.organization.id,
            FactorySettings.facility_id == facility.id,
        )
    )
    return _serialize_factory_settings(
        settings_row=settings_row,
        organization=ctx.organization,
        facility=facility,
    )


def update_factory_settings(
    db: Session,
    ctx: OrganizationContext,
    facility_id: str,
    payload: FactorySettingsUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> FactorySettingsResponse:
    """Create or update shared operational settings for an authorized facility."""
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        ctx.organization.id,
        resource_name="Facility",
        allow_archived=False,
    )
    settings_row = db.scalar(
        select(FactorySettings).where(
            FactorySettings.organization_id == ctx.organization.id,
            FactorySettings.facility_id == facility.id,
        )
    )
    created = False
    if settings_row is None:
        settings_row = FactorySettings(
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            default_currency=ctx.organization.default_currency,
            default_energy_unit="kWh",
            operating_hours_per_day=DEFAULT_OPERATING_HOURS,
        )
        db.add(settings_row)
        created = True

    changed_fields: list[str] = []
    for field_name in sorted(payload.model_fields_set):
        new_value = getattr(payload, field_name)
        if getattr(settings_row, field_name) != new_value:
            setattr(settings_row, field_name, new_value)
            changed_fields.append(field_name)

    if not created and not changed_fields:
        return _serialize_factory_settings(
            settings_row=settings_row,
            organization=ctx.organization,
            facility=facility,
        )

    settings_row.updated_at = utc_now()
    try:
        db.flush()
        record_audit_event(
            db,
            action="factory_settings.updated",
            entity_type="factory_settings",
            entity_id=settings_row.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            summary="Facility operational settings updated.",
            changes_json={
                "created": created,
                "updated_fields": changed_fields,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PowerWiseAPIError(
            status_code=409,
            code="FACTORY_SETTINGS_CONFLICT",
            message="Factory settings could not be saved due to a concurrent update. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return _serialize_factory_settings(
        settings_row=settings_row,
        organization=ctx.organization,
        facility=facility,
    )
