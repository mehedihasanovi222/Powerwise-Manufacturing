"""Domain A — Identity, Organization, Facility, RBAC, and User Preference models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import (
    DATE_FORMATS,
    ENERGY_UNITS,
    SoftArchiveMixin,
    TIME_FORMATS,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    in_values,
)

if TYPE_CHECKING:
    from app.models.reporting import FactorySettings

MEMBERSHIP_STATUSES: tuple[str, ...] = ("active", "invited", "suspended", "revoked")
ROLE_SCOPES: tuple[str, ...] = ("system", "organization")


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Application user account."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("length(trim(email)) > 0", name="email_not_blank"),
        CheckConstraint("length(trim(full_name)) > 0", name="full_name_not_blank"),
        Index("ix_users_is_active", "is_active"),
    )

    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    job_title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        foreign_keys="OrganizationMembership.user_id",
    )
    preferences: Mapped[UserPreference | None] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        foreign_keys="UserPreference.user_id",
    )


class Role(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authorization role (e.g., operations_manager — never Workspace Reviewer)."""

    __tablename__ = "roles"
    __table_args__ = (
        CheckConstraint("length(trim(code)) > 0", name="code_not_blank"),
        CheckConstraint(in_values("scope", ROLE_SCOPES), name="scope_valid"),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="organization")
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    role_permissions: Mapped[list[RolePermission]] = relationship(
        back_populates="role",
        cascade="all, delete-orphan",
    )
    memberships: Mapped[list[OrganizationMembership]] = relationship(back_populates="role")


class Permission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Atomic capability key assigned to roles via role_permissions."""

    __tablename__ = "permissions"
    __table_args__ = (
        CheckConstraint("length(trim(code)) > 0", name="code_not_blank"),
        CheckConstraint("length(trim(domain)) > 0", name="domain_not_blank"),
    )

    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    domain: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    role_permissions: Mapped[list[RolePermission]] = relationship(
        back_populates="permission",
        cascade="all, delete-orphan",
    )


class RolePermission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Join table binding permissions to roles."""

    __tablename__ = "role_permissions"
    __table_args__ = (
        UniqueConstraint("role_id", "permission_id", name="uq_role_permissions_role_id_permission_id"),
        Index("ix_role_permissions_permission_id", "permission_id"),
    )

    role_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
    )
    permission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("permissions.id", ondelete="CASCADE"),
        nullable=False,
    )

    role: Mapped[Role] = relationship(back_populates="role_permissions")
    permission: Mapped[Permission] = relationship(back_populates="role_permissions")


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, SoftArchiveMixin, Base):
    """Manufacturing SME tenant owning facilities and operational records."""

    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        CheckConstraint("length(trim(slug)) > 0", name="slug_not_blank"),
    )

    name: Mapped[str] = mapped_column(String(180), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    industry_sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    default_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    default_timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    facilities: Mapped[list[Facility]] = relationship(back_populates="organization")
    memberships: Mapped[list[OrganizationMembership]] = relationship(back_populates="organization")


class Facility(UUIDPrimaryKeyMixin, TimestampMixin, SoftArchiveMixin, Base):
    """Physical manufacturing plant or factory belonging to an organization."""

    __tablename__ = "facilities"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_facilities_organization_id_code"),
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        CheckConstraint("length(trim(code)) > 0", name="code_not_blank"),
        Index("ix_facilities_organization_id", "organization_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    grid_region_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    organization: Mapped[Organization] = relationship(back_populates="facilities")
    settings: Mapped[FactorySettings | None] = relationship(
        back_populates="facility",
        uselist=False,
        cascade="all, delete-orphan",
    )


class OrganizationMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Links a user to an organization and optional default facility with a role."""

    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "user_id",
            name="uq_organization_memberships_organization_id_user_id",
        ),
        CheckConstraint(in_values("status", MEMBERSHIP_STATUSES), name="status_valid"),
        Index("ix_organization_memberships_user_id", "user_id"),
        Index("ix_organization_memberships_role_id", "role_id"),
        Index("ix_organization_memberships_default_facility_id", "default_facility_id"),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    role_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    default_facility_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    invited_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    organization: Mapped[Organization] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships", foreign_keys=[user_id])
    role: Mapped[Role] = relationship(back_populates="memberships")
    default_facility: Mapped[Facility | None] = relationship(foreign_keys=[default_facility_id])
    invited_by: Mapped[User | None] = relationship(foreign_keys=[invited_by_user_id])


class UserPreference(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-user UI display and notification preferences (mirrors SettingsPage)."""

    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint(in_values("display_energy_unit", ENERGY_UNITS), name="energy_unit_valid"),
        CheckConstraint(in_values("date_format", DATE_FORMATS), name="date_format_valid"),
        CheckConstraint(in_values("time_format", TIME_FORMATS), name="time_format_valid"),
    )

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    default_organization_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
    )
    default_facility_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("facilities.id", ondelete="SET NULL"),
        nullable=True,
    )
    display_energy_unit: Mapped[str] = mapped_column(String(8), nullable=False, default="kWh")
    date_format: Mapped[str] = mapped_column(String(16), nullable=False, default="YYYY-MM-DD")
    time_format: Mapped[str] = mapped_column(String(8), nullable=False, default="24h")
    locale: Mapped[str] = mapped_column(String(16), nullable=False, default="en-US")
    notify_in_app: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notify_anomaly_alerts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notify_demand_alerts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notify_disruption_alerts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sidebar_collapsed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped[User] = relationship(back_populates="preferences", foreign_keys=[user_id])
    default_organization: Mapped[Organization | None] = relationship(
        foreign_keys=[default_organization_id]
    )
    default_facility: Mapped[Facility | None] = relationship(foreign_keys=[default_facility_id])
