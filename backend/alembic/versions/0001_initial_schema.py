"""Initial PowerWise schema covering all 37 normalized tables (Domains A–F).

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-30 00:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_doc() -> sa.types.TypeEngine[object]:
    """Portable JSON column: JSONB on PostgreSQL, JSON/TEXT on SQLite."""
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=None), "postgresql")


def _in_values(column_name: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column_name} IN ({quoted})"


def upgrade() -> None:
    # ------------------------------------------------------------------
    # Domain A — Identity, Organization, Facility, RBAC & Preferences (8)
    # ------------------------------------------------------------------
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(160), nullable=False),
        sa.Column("job_title", sa.String(120), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint("length(trim(email)) > 0", name="ck_users_email_not_blank"),
        sa.CheckConstraint("length(trim(full_name)) > 0", name="ck_users_full_name_not_blank"),
    )
    op.create_index("ix_users_is_active", "users", ["is_active"])

    op.create_table(
        "roles",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("is_system", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_roles"),
        sa.UniqueConstraint("code", name="uq_roles_code"),
        sa.CheckConstraint("length(trim(code)) > 0", name="ck_roles_code_not_blank"),
        sa.CheckConstraint(_in_values("scope", ("system", "organization")), name="ck_roles_scope_valid"),
    )

    op.create_table(
        "permissions",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(100), nullable=False),
        sa.Column("domain", sa.String(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_permissions"),
        sa.UniqueConstraint("code", name="uq_permissions_code"),
        sa.CheckConstraint("length(trim(code)) > 0", name="ck_permissions_code_not_blank"),
        sa.CheckConstraint("length(trim(domain)) > 0", name="ck_permissions_domain_not_blank"),
    )

    op.create_table(
        "organizations",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("slug", sa.String(120), nullable=False),
        sa.Column("industry_sector", sa.String(120), nullable=True),
        sa.Column("country_code", sa.String(2), nullable=True),
        sa.Column("default_currency", sa.String(3), nullable=False),
        sa.Column("default_timezone", sa.String(64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_organizations"),
        sa.UniqueConstraint("slug", name="uq_organizations_slug"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_organizations_name_not_blank"),
        sa.CheckConstraint("length(trim(slug)) > 0", name="ck_organizations_slug_not_blank"),
    )

    op.create_table(
        "role_permissions",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("role_id", sa.String(36), nullable=False),
        sa.Column("permission_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_role_permissions"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name="fk_role_permissions_role_id_roles", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["permission_id"], ["permissions.id"], name="fk_role_permissions_permission_id_permissions", ondelete="CASCADE"),
        sa.UniqueConstraint("role_id", "permission_id", name="uq_role_permissions_role_id_permission_id"),
    )
    op.create_index("ix_role_permissions_permission_id", "role_permissions", ["permission_id"])

    op.create_table(
        "facilities",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("city", sa.String(120), nullable=True),
        sa.Column("region", sa.String(120), nullable=True),
        sa.Column("country_code", sa.String(2), nullable=True),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("grid_region_name", sa.String(120), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_facilities"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_facilities_organization_id_organizations", ondelete="RESTRICT"),
        sa.UniqueConstraint("organization_id", "code", name="uq_facilities_organization_id_code"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_facilities_name_not_blank"),
        sa.CheckConstraint("length(trim(code)) > 0", name="ck_facilities_code_not_blank"),
    )
    op.create_index("ix_facilities_organization_id", "facilities", ["organization_id"])

    op.create_table(
        "organization_memberships",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("role_id", sa.String(36), nullable=False),
        sa.Column("default_facility_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("invited_by_user_id", sa.String(36), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_organization_memberships"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_organization_memberships_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_organization_memberships_user_id_users", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name="fk_organization_memberships_role_id_roles", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["default_facility_id"], ["facilities.id"], name="fk_organization_memberships_default_facility_id_facilities", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["invited_by_user_id"], ["users.id"], name="fk_organization_memberships_invited_by_user_id_users", ondelete="SET NULL"),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_organization_memberships_organization_id_user_id"),
        sa.CheckConstraint(_in_values("status", ("active", "invited", "suspended", "revoked")), name="ck_organization_memberships_status_valid"),
    )
    op.create_index("ix_organization_memberships_user_id", "organization_memberships", ["user_id"])
    op.create_index("ix_organization_memberships_role_id", "organization_memberships", ["role_id"])
    op.create_index("ix_organization_memberships_default_facility_id", "organization_memberships", ["default_facility_id"])

    op.create_table(
        "user_preferences",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("default_organization_id", sa.String(36), nullable=True),
        sa.Column("default_facility_id", sa.String(36), nullable=True),
        sa.Column("display_energy_unit", sa.String(8), nullable=False),
        sa.Column("date_format", sa.String(16), nullable=False),
        sa.Column("time_format", sa.String(8), nullable=False),
        sa.Column("locale", sa.String(16), nullable=False),
        sa.Column("notify_in_app", sa.Boolean(), nullable=False),
        sa.Column("notify_anomaly_alerts", sa.Boolean(), nullable=False),
        sa.Column("notify_demand_alerts", sa.Boolean(), nullable=False),
        sa.Column("notify_disruption_alerts", sa.Boolean(), nullable=False),
        sa.Column("sidebar_collapsed", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_user_preferences"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_user_preferences_user_id_users", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["default_organization_id"], ["organizations.id"], name="fk_user_preferences_default_organization_id_organizations", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["default_facility_id"], ["facilities.id"], name="fk_user_preferences_default_facility_id_facilities", ondelete="SET NULL"),
        sa.UniqueConstraint("user_id", name="uq_user_preferences_user_id"),
        sa.CheckConstraint(_in_values("display_energy_unit", ("kWh", "MWh", "GJ")), name="ck_user_preferences_energy_unit_valid"),
        sa.CheckConstraint(_in_values("date_format", ("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY")), name="ck_user_preferences_date_format_valid"),
        sa.CheckConstraint(_in_values("time_format", ("24h", "12h")), name="ck_user_preferences_time_format_valid"),
    )

    # ------------------------------------------------------------------
    # Domain E (prerequisite): ML model registry metadata
    # ------------------------------------------------------------------
    op.create_table(
        "ml_model_registry",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=True),
        sa.Column("model_key", sa.String(120), nullable=False),
        sa.Column("version", sa.String(48), nullable=False),
        sa.Column("task_type", sa.String(40), nullable=False),
        sa.Column("algorithm_name", sa.String(120), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("metrics_json", _json_doc(), nullable=True),
        sa.Column("hyperparameters_json", _json_doc(), nullable=True),
        sa.Column("training_dataset_ref", sa.String(255), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ml_model_registry"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_ml_model_registry_organization_id_organizations", ondelete="RESTRICT"),
        sa.UniqueConstraint("model_key", "version", name="uq_ml_model_registry_model_key_version"),
        sa.CheckConstraint(_in_values("task_type", ("demand_forecast", "anomaly_detection", "schedule_optimization")), name="ck_ml_model_registry_task_type_valid"),
        sa.CheckConstraint(_in_values("status", ("registered", "shadow", "active", "retired")), name="ck_ml_model_registry_status_valid"),
    )
    op.create_index("ix_ml_model_registry_organization_id", "ml_model_registry", ["organization_id"])
    op.create_index("ix_ml_model_registry_task_type_status", "ml_model_registry", ["task_type", "status"])

    # ------------------------------------------------------------------
    # Domain B — Energy Sources, Equipment, Shifts, Tariffs, Datasets (8)
    # ------------------------------------------------------------------
    op.create_table(
        "energy_sources",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("is_backup", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("rated_capacity_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("fuel_type", sa.String(64), nullable=True),
        sa.Column("emission_factor_kg_per_kwh", sa.Numeric(10, 6), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_energy_sources"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_energy_sources_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_energy_sources_facility_id_facilities", ondelete="RESTRICT"),
        sa.UniqueConstraint("facility_id", "code", name="uq_energy_sources_facility_id_code"),
        sa.CheckConstraint(_in_values("source_type", ("grid", "diesel_generator", "gas_generator", "solar", "battery_storage", "hybrid", "other")), name="ck_energy_sources_source_type_valid"),
        sa.CheckConstraint("rated_capacity_kw IS NULL OR rated_capacity_kw >= 0", name="ck_energy_sources_rated_capacity_non_negative"),
        sa.CheckConstraint("emission_factor_kg_per_kwh IS NULL OR emission_factor_kg_per_kwh >= 0", name="ck_energy_sources_emission_factor_non_negative"),
    )
    op.create_index("ix_energy_sources_organization_id", "energy_sources", ["organization_id"])
    op.create_index("ix_energy_sources_facility_id", "energy_sources", ["facility_id"])

    op.create_table(
        "equipment",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("asset_code", sa.String(64), nullable=True),
        sa.Column("category", sa.String(100), nullable=True),
        sa.Column("production_line", sa.String(120), nullable=True),
        sa.Column("rated_power_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("max_capacity_units_per_hr", sa.Numeric(14, 4), nullable=True),
        sa.Column("availability_status", sa.String(24), nullable=False),
        sa.Column("is_critical", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", _json_doc(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_equipment"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_equipment_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_equipment_facility_id_facilities", ondelete="RESTRICT"),
        sa.UniqueConstraint("facility_id", "name", name="uq_equipment_facility_id_name"),
        sa.CheckConstraint(_in_values("availability_status", ("available", "limited", "unavailable")), name="ck_equipment_availability_status_valid"),
        sa.CheckConstraint("rated_power_kw IS NULL OR rated_power_kw >= 0", name="ck_equipment_rated_power_non_negative"),
        sa.CheckConstraint("max_capacity_units_per_hr IS NULL OR max_capacity_units_per_hr >= 0", name="ck_equipment_max_capacity_non_negative"),
    )
    op.create_index("ix_equipment_organization_id", "equipment", ["organization_id"])
    op.create_index("ix_equipment_facility_id", "equipment", ["facility_id"])

    op.create_table(
        "production_shifts",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("code", sa.String(32), nullable=True),
        sa.Column("start_time", sa.Time(timezone=False), nullable=False),
        sa.Column("end_time", sa.Time(timezone=False), nullable=False),
        sa.Column("crosses_midnight", sa.Boolean(), nullable=False),
        sa.Column("tariff_multiplier", sa.Numeric(8, 4), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_production_shifts"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_production_shifts_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_production_shifts_facility_id_facilities", ondelete="RESTRICT"),
        sa.UniqueConstraint("facility_id", "name", name="uq_production_shifts_facility_id_name"),
        sa.CheckConstraint("tariff_multiplier > 0", name="ck_production_shifts_tariff_multiplier_positive"),
    )
    op.create_index("ix_production_shifts_organization_id", "production_shifts", ["organization_id"])
    op.create_index("ix_production_shifts_facility_id", "production_shifts", ["facility_id"])

    op.create_table(
        "electricity_tariffs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("utility_provider", sa.String(160), nullable=True),
        sa.Column("tariff_structure", sa.String(32), nullable=False),
        sa.Column("tariff_band", sa.String(16), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("base_rate_per_kwh", sa.Numeric(12, 6), nullable=False),
        sa.Column("peak_rate_per_kwh", sa.Numeric(12, 6), nullable=True),
        sa.Column("off_peak_rate_per_kwh", sa.Numeric(12, 6), nullable=True),
        sa.Column("demand_charge_per_kw", sa.Numeric(12, 4), nullable=True),
        sa.Column("tou_peak_start_hour", sa.Integer(), nullable=True),
        sa.Column("tou_peak_end_hour", sa.Integer(), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_electricity_tariffs"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_electricity_tariffs_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_electricity_tariffs_facility_id_facilities", ondelete="RESTRICT"),
        sa.CheckConstraint(_in_values("tariff_structure", ("flat", "tou", "tiered", "demand_plus_energy", "backup")), name="ck_electricity_tariffs_structure_valid"),
        sa.CheckConstraint(_in_values("tariff_band", ("Flat", "Off-Peak", "Mid-Peak", "On-Peak", "Backup", "Unset")), name="ck_electricity_tariffs_band_valid"),
        sa.CheckConstraint("base_rate_per_kwh >= 0", name="ck_electricity_tariffs_base_rate_non_negative"),
        sa.CheckConstraint("peak_rate_per_kwh IS NULL OR peak_rate_per_kwh >= 0", name="ck_electricity_tariffs_peak_rate_non_negative"),
        sa.CheckConstraint("off_peak_rate_per_kwh IS NULL OR off_peak_rate_per_kwh >= 0", name="ck_electricity_tariffs_off_peak_rate_non_negative"),
        sa.CheckConstraint("demand_charge_per_kw IS NULL OR demand_charge_per_kw >= 0", name="ck_electricity_tariffs_demand_charge_non_negative"),
        sa.CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="ck_electricity_tariffs_effective_window_valid"),
        sa.CheckConstraint("tou_peak_start_hour IS NULL OR (tou_peak_start_hour >= 0 AND tou_peak_start_hour <= 23)", name="ck_electricity_tariffs_tou_start_valid"),
        sa.CheckConstraint("tou_peak_end_hour IS NULL OR (tou_peak_end_hour >= 0 AND tou_peak_end_hour <= 23)", name="ck_electricity_tariffs_tou_end_valid"),
    )
    op.create_index("ix_electricity_tariffs_organization_id", "electricity_tariffs", ["organization_id"])
    op.create_index("ix_electricity_tariffs_facility_id", "electricity_tariffs", ["facility_id"])
    op.create_index("ix_electricity_tariffs_effective_from", "electricity_tariffs", ["effective_from"])

    op.create_table(
        "demand_limits",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("equipment_id", sa.String(36), nullable=True),
        sa.Column("name", sa.String(140), nullable=False),
        sa.Column("limit_kw", sa.Numeric(14, 4), nullable=False),
        sa.Column("warning_threshold_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("penalty_rate_per_kw", sa.Numeric(12, 4), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_demand_limits"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_demand_limits_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_demand_limits_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"], name="fk_demand_limits_equipment_id_equipment", ondelete="SET NULL"),
        sa.CheckConstraint("limit_kw > 0", name="ck_demand_limits_limit_kw_positive"),
        sa.CheckConstraint("warning_threshold_pct IS NULL OR (warning_threshold_pct > 0 AND warning_threshold_pct <= 100)", name="ck_demand_limits_warning_pct_range"),
        sa.CheckConstraint("penalty_rate_per_kw IS NULL OR penalty_rate_per_kw >= 0", name="ck_demand_limits_penalty_rate_non_negative"),
        sa.CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="ck_demand_limits_effective_window_valid"),
    )
    op.create_index("ix_demand_limits_organization_id", "demand_limits", ["organization_id"])
    op.create_index("ix_demand_limits_facility_id", "demand_limits", ["facility_id"])
    op.create_index("ix_demand_limits_equipment_id", "demand_limits", ["equipment_id"])

    op.create_table(
        "datasets",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("uploaded_by_user_id", sa.String(36), nullable=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("source_filename", sa.String(255), nullable=True),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("review_status", sa.String(32), nullable=False),
        sa.Column("energy_unit", sa.String(8), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.Column("column_schema_json", _json_doc(), nullable=True),
        sa.Column("column_mapping_json", _json_doc(), nullable=True),
        sa.Column("validation_summary_json", _json_doc(), nullable=True),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_datasets"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_datasets_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_datasets_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by_user_id"], ["users.id"], name="fk_datasets_uploaded_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("category", ("energy", "production", "combined")), name="ck_datasets_category_valid"),
        sa.CheckConstraint(_in_values("review_status", ("pending_review", "ready_for_analysis")), name="ck_datasets_review_status_valid"),
        sa.CheckConstraint(_in_values("energy_unit", ("kWh", "MWh", "GJ")), name="ck_datasets_energy_unit_valid"),
        sa.CheckConstraint("record_count >= 0", name="ck_datasets_record_count_non_negative"),
        sa.CheckConstraint("period_end IS NULL OR period_start IS NULL OR period_end >= period_start", name="ck_datasets_period_window_valid"),
    )
    op.create_index("ix_datasets_organization_id", "datasets", ["organization_id"])
    op.create_index("ix_datasets_facility_id", "datasets", ["facility_id"])
    op.create_index("ix_datasets_review_status", "datasets", ["review_status"])

    op.create_table(
        "dataset_upload_history",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("uploaded_by_user_id", sa.String(36), nullable=True),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=True),
        sa.Column("content_checksum", sa.String(128), nullable=True),
        sa.Column("upload_status", sa.String(24), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("rows_imported", sa.Integer(), nullable=False),
        sa.Column("rows_rejected", sa.Integer(), nullable=False),
        sa.Column("error_summary_json", _json_doc(), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_dataset_upload_history"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_dataset_upload_history_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_dataset_upload_history_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], name="fk_dataset_upload_history_dataset_id_datasets", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by_user_id"], ["users.id"], name="fk_dataset_upload_history_uploaded_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("upload_status", ("pending", "validated", "imported", "failed", "rejected")), name="ck_dataset_upload_history_upload_status_valid"),
        sa.CheckConstraint("rows_total >= 0", name="ck_dataset_upload_history_rows_total_non_negative"),
        sa.CheckConstraint("rows_imported >= 0", name="ck_dataset_upload_history_rows_imported_non_negative"),
        sa.CheckConstraint("rows_rejected >= 0", name="ck_dataset_upload_history_rows_rejected_non_negative"),
        sa.CheckConstraint("file_size_bytes IS NULL OR file_size_bytes >= 0", name="ck_dataset_upload_history_file_size_non_negative"),
    )
    op.create_index("ix_dataset_upload_history_organization_id", "dataset_upload_history", ["organization_id"])
    op.create_index("ix_dataset_upload_history_dataset_id", "dataset_upload_history", ["dataset_id"])
    op.create_index("ix_dataset_upload_history_uploaded_at", "dataset_upload_history", ["uploaded_at"])

    # ------------------------------------------------------------------
    # Domain D (prerequisite for energy_records FK): production_orders
    # ------------------------------------------------------------------
    op.create_table(
        "production_orders",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("equipment_id", sa.String(36), nullable=True),
        sa.Column("source_dataset_id", sa.String(36), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("order_code", sa.String(120), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("product_name", sa.String(160), nullable=True),
        sa.Column("priority", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("source_origin", sa.String(24), nullable=False),
        sa.Column("required_quantity", sa.Numeric(14, 4), nullable=True),
        sa.Column("production_duration_hours", sa.Numeric(10, 4), nullable=True),
        sa.Column("available_capacity_per_hr", sa.Numeric(14, 4), nullable=True),
        sa.Column("earliest_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("allowed_shifts_json", _json_doc(), nullable=True),
        sa.Column("estimated_energy_kwh", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_peak_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_tariff_rate", sa.Numeric(12, 6), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_production_orders"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_production_orders_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_production_orders_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"], name="fk_production_orders_equipment_id_equipment", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_dataset_id"], ["datasets.id"], name="fk_production_orders_source_dataset_id_datasets", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_production_orders_created_by_user_id_users", ondelete="SET NULL"),
        sa.UniqueConstraint("facility_id", "order_code", name="uq_production_orders_facility_id_order_code"),
        sa.CheckConstraint(_in_values("priority", ("low", "medium", "high", "urgent")), name="ck_production_orders_priority_valid"),
        sa.CheckConstraint(_in_values("status", ("incomplete", "draft", "queued", "scheduled", "in_progress", "completed", "cancelled")), name="ck_production_orders_status_valid"),
        sa.CheckConstraint(_in_values("source_origin", ("manual_entry", "imported_dataset")), name="ck_production_orders_source_origin_valid"),
        sa.CheckConstraint("required_quantity IS NULL OR required_quantity > 0", name="ck_production_orders_required_qty_positive"),
        sa.CheckConstraint("production_duration_hours IS NULL OR production_duration_hours > 0", name="ck_production_orders_duration_hours_positive"),
        sa.CheckConstraint("available_capacity_per_hr IS NULL OR available_capacity_per_hr > 0", name="ck_production_orders_capacity_positive"),
        sa.CheckConstraint("estimated_energy_kwh IS NULL OR estimated_energy_kwh >= 0", name="ck_production_orders_est_energy_non_negative"),
        sa.CheckConstraint("estimated_peak_kw IS NULL OR estimated_peak_kw >= 0", name="ck_production_orders_est_peak_non_negative"),
        sa.CheckConstraint("estimated_tariff_rate IS NULL OR estimated_tariff_rate >= 0", name="ck_production_orders_est_tariff_non_negative"),
    )
    op.create_index("ix_production_orders_organization_id", "production_orders", ["organization_id"])
    op.create_index("ix_production_orders_facility_id_status", "production_orders", ["facility_id", "status"])
    op.create_index("ix_production_orders_due_at", "production_orders", ["due_at"])

    op.create_table(
        "energy_records",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("equipment_id", sa.String(36), nullable=True),
        sa.Column("shift_id", sa.String(36), nullable=True),
        sa.Column("energy_source_id", sa.String(36), nullable=True),
        sa.Column("tariff_id", sa.String(36), nullable=True),
        sa.Column("production_order_ref_id", sa.String(36), nullable=True),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column("record_hash", sa.String(64), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("energy_kwh", sa.Numeric(14, 4), nullable=True),
        sa.Column("demand_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("production_output", sa.Numeric(14, 4), nullable=True),
        sa.Column("energy_source_label", sa.String(120), nullable=True),
        sa.Column("grid_disruption_status", sa.String(32), nullable=True),
        sa.Column("is_disruption_event", sa.Boolean(), nullable=False),
        sa.Column("disruption_duration_min", sa.Numeric(12, 2), nullable=True),
        sa.Column("downtime_duration_min", sa.Numeric(12, 2), nullable=True),
        sa.Column("lost_production_units", sa.Numeric(14, 4), nullable=True),
        sa.Column("backup_energy_kwh", sa.Numeric(14, 4), nullable=True),
        sa.Column("backup_energy_cost", sa.Numeric(14, 4), nullable=True),
        sa.Column("production_order_code", sa.String(120), nullable=True),
        sa.Column("production_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("equipment_label", sa.String(160), nullable=True),
        sa.Column("shift_label", sa.String(80), nullable=True),
        sa.Column("operational_category", sa.String(120), nullable=True),
        sa.Column("tariff_rate", sa.Numeric(12, 6), nullable=True),
        sa.Column("energy_cost", sa.Numeric(14, 4), nullable=True),
        sa.Column("data_origin", sa.String(32), nullable=False),
        sa.Column("energy_cost_origin", sa.String(32), nullable=False),
        sa.Column("is_interpolated", sa.Boolean(), nullable=False),
        sa.Column("raw_row_json", _json_doc(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_energy_records"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_energy_records_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_energy_records_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], name="fk_energy_records_dataset_id_datasets", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"], name="fk_energy_records_equipment_id_equipment", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["shift_id"], ["production_shifts.id"], name="fk_energy_records_shift_id_production_shifts", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["energy_source_id"], ["energy_sources.id"], name="fk_energy_records_energy_source_id_energy_sources", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tariff_id"], ["electricity_tariffs.id"], name="fk_energy_records_tariff_id_electricity_tariffs", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["production_order_ref_id"], ["production_orders.id"], name="fk_energy_records_production_order_ref_id_production_orders", ondelete="SET NULL"),
        sa.UniqueConstraint("dataset_id", "row_index", name="uq_energy_records_dataset_id_row_index"),
        sa.CheckConstraint("row_index >= 0", name="ck_energy_records_row_index_non_negative"),
        sa.CheckConstraint("energy_kwh IS NULL OR energy_kwh >= 0", name="ck_energy_records_energy_kwh_non_negative"),
        sa.CheckConstraint("demand_kw IS NULL OR demand_kw >= 0", name="ck_energy_records_demand_kw_non_negative"),
        sa.CheckConstraint("production_output IS NULL OR production_output >= 0", name="ck_energy_records_production_output_non_negative"),
        sa.CheckConstraint("disruption_duration_min IS NULL OR disruption_duration_min >= 0", name="ck_energy_records_disruption_dur_non_negative"),
        sa.CheckConstraint("downtime_duration_min IS NULL OR downtime_duration_min >= 0", name="ck_energy_records_downtime_dur_non_negative"),
        sa.CheckConstraint("lost_production_units IS NULL OR lost_production_units >= 0", name="ck_energy_records_lost_units_non_negative"),
        sa.CheckConstraint("backup_energy_kwh IS NULL OR backup_energy_kwh >= 0", name="ck_energy_records_backup_kwh_non_negative"),
        sa.CheckConstraint("backup_energy_cost IS NULL OR backup_energy_cost >= 0", name="ck_energy_records_backup_cost_non_negative"),
        sa.CheckConstraint("tariff_rate IS NULL OR tariff_rate >= 0", name="ck_energy_records_tariff_rate_non_negative"),
        sa.CheckConstraint("energy_cost IS NULL OR energy_cost >= 0", name="ck_energy_records_energy_cost_non_negative"),
        sa.CheckConstraint(_in_values("data_origin", ("observed_upload", "manual_entry", "imported_backup", "estimated")), name="ck_energy_records_data_origin_valid"),
        sa.CheckConstraint(_in_values("energy_cost_origin", ("observed_upload", "computed_from_tariff", "manual_entry", "estimated", "missing")), name="ck_energy_records_energy_cost_origin_valid"),
        sa.CheckConstraint("grid_disruption_status IS NULL OR " + _in_values("grid_disruption_status", ("normal", "planned_outage", "unplanned_outage", "load_shedding", "voltage_sag", "brownout", "blackout", "disrupted", "backup_active", "unknown")), name="ck_energy_records_grid_disruption_status_valid"),
    )
    op.create_index("ix_energy_records_organization_id", "energy_records", ["organization_id"])
    op.create_index("ix_energy_records_facility_id_recorded_at", "energy_records", ["facility_id", "recorded_at"])
    op.create_index("ix_energy_records_dataset_id_recorded_at", "energy_records", ["dataset_id", "recorded_at"])
    op.create_index("ix_energy_records_equipment_id", "energy_records", ["equipment_id"])
    op.create_index("ix_energy_records_shift_id", "energy_records", ["shift_id"])

    # ------------------------------------------------------------------
    # Domain C — Energy Disruption & Backup Energy (3)
    # ------------------------------------------------------------------
    op.create_table(
        "grid_disruption_events",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("source_dataset_id", sa.String(36), nullable=True),
        sa.Column("source_energy_record_id", sa.String(36), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_minutes", sa.Numeric(12, 2), nullable=True),
        sa.Column("utility_notice_ref", sa.String(120), nullable=True),
        sa.Column("affected_area", sa.String(160), nullable=True),
        sa.Column("data_origin", sa.String(32), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_grid_disruption_events"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_grid_disruption_events_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_grid_disruption_events_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_dataset_id"], ["datasets.id"], name="fk_grid_disruption_events_source_dataset_id_datasets", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_energy_record_id"], ["energy_records.id"], name="fk_grid_disruption_events_source_energy_record_id_energy_records", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_grid_disruption_events_created_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("event_type", ("planned_outage", "unplanned_outage", "load_shedding", "voltage_sag", "frequency_instability", "utility_curtailment")), name="ck_grid_disruption_events_event_type_valid"),
        sa.CheckConstraint(_in_values("severity", ("low", "medium", "high", "critical")), name="ck_grid_disruption_events_severity_valid"),
        sa.CheckConstraint(_in_values("data_origin", ("observed_upload", "manual_entry", "estimated")), name="ck_grid_disruption_events_data_origin_valid"),
        sa.CheckConstraint("duration_minutes IS NULL OR duration_minutes >= 0", name="ck_grid_disruption_events_duration_non_negative"),
        sa.CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="ck_grid_disruption_events_window_valid"),
    )
    op.create_index("ix_grid_disruption_events_organization_id", "grid_disruption_events", ["organization_id"])
    op.create_index("ix_grid_disruption_events_facility_id_started_at", "grid_disruption_events", ["facility_id", "started_at"])
    op.create_index("ix_grid_disruption_events_event_type", "grid_disruption_events", ["event_type"])

    op.create_table(
        "disruption_investigations",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("disruption_event_id", sa.String(36), nullable=False),
        sa.Column("assigned_to_user_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("root_cause", sa.Text(), nullable=True),
        sa.Column("findings_summary", sa.Text(), nullable=True),
        sa.Column("corrective_actions", sa.Text(), nullable=True),
        sa.Column("preventive_recommendations", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_disruption_investigations"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_disruption_investigations_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_disruption_investigations_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["disruption_event_id"], ["grid_disruption_events.id"], name="fk_disruption_investigations_disruption_event_id_grid_disruption_events", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assigned_to_user_id"], ["users.id"], name="fk_disruption_investigations_assigned_to_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("status", ("open", "in_progress", "resolved", "closed")), name="ck_disruption_investigations_status_valid"),
    )
    op.create_index("ix_disruption_investigations_organization_id", "disruption_investigations", ["organization_id"])
    op.create_index("ix_disruption_investigations_disruption_event_id", "disruption_investigations", ["disruption_event_id"])
    op.create_index("ix_disruption_investigations_status", "disruption_investigations", ["status"])

    op.create_table(
        "backup_energy_logs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("energy_source_id", sa.String(36), nullable=True),
        sa.Column("disruption_event_id", sa.String(36), nullable=True),
        sa.Column("source_dataset_id", sa.String(36), nullable=True),
        sa.Column("source_energy_record_id", sa.String(36), nullable=True),
        sa.Column("recorded_by_user_id", sa.String(36), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("energy_kwh", sa.Numeric(14, 4), nullable=False),
        sa.Column("fuel_type", sa.String(64), nullable=True),
        sa.Column("fuel_liters", sa.Numeric(14, 4), nullable=True),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(12, 6), nullable=True),
        sa.Column("total_cost", sa.Numeric(14, 4), nullable=True),
        sa.Column("cost_origin", sa.String(32), nullable=False),
        sa.Column("data_origin", sa.String(32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_backup_energy_logs"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_backup_energy_logs_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_backup_energy_logs_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["energy_source_id"], ["energy_sources.id"], name="fk_backup_energy_logs_energy_source_id_energy_sources", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["disruption_event_id"], ["grid_disruption_events.id"], name="fk_backup_energy_logs_disruption_event_id_grid_disruption_events", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_dataset_id"], ["datasets.id"], name="fk_backup_energy_logs_source_dataset_id_datasets", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_energy_record_id"], ["energy_records.id"], name="fk_backup_energy_logs_source_energy_record_id_energy_records", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["recorded_by_user_id"], ["users.id"], name="fk_backup_energy_logs_recorded_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint("energy_kwh >= 0", name="ck_backup_energy_logs_energy_kwh_non_negative"),
        sa.CheckConstraint("fuel_liters IS NULL OR fuel_liters >= 0", name="ck_backup_energy_logs_fuel_liters_non_negative"),
        sa.CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="ck_backup_energy_logs_unit_cost_non_negative"),
        sa.CheckConstraint("total_cost IS NULL OR total_cost >= 0", name="ck_backup_energy_logs_total_cost_non_negative"),
        sa.CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="ck_backup_energy_logs_window_valid"),
        sa.CheckConstraint(_in_values("cost_origin", ("observed_upload", "computed_from_tariff", "manual_entry", "estimated", "missing")), name="ck_backup_energy_logs_cost_origin_valid"),
        sa.CheckConstraint(_in_values("data_origin", ("observed_upload", "manual_entry", "estimated")), name="ck_backup_energy_logs_data_origin_valid"),
    )
    op.create_index("ix_backup_energy_logs_organization_id", "backup_energy_logs", ["organization_id"])
    op.create_index("ix_backup_energy_logs_facility_id_started_at", "backup_energy_logs", ["facility_id", "started_at"])
    op.create_index("ix_backup_energy_logs_disruption_event_id", "backup_energy_logs", ["disruption_event_id"])

    # ------------------------------------------------------------------
    # Domain D (remaining) — Maintenance, Downtime & Queue Items (3)
    # ------------------------------------------------------------------
    op.create_table(
        "maintenance_windows",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("equipment_id", sa.String(36), nullable=False),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("maintenance_type", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("blocks_production", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_maintenance_windows"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_maintenance_windows_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_maintenance_windows_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"], name="fk_maintenance_windows_equipment_id_equipment", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_maintenance_windows_created_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("maintenance_type", ("preventive", "corrective", "inspection", "calibration")), name="ck_maintenance_windows_maintenance_type_valid"),
        sa.CheckConstraint(_in_values("status", ("planned", "in_progress", "completed", "cancelled")), name="ck_maintenance_windows_status_valid"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_maintenance_windows_window_valid"),
    )
    op.create_index("ix_maintenance_windows_organization_id", "maintenance_windows", ["organization_id"])
    op.create_index("ix_maintenance_windows_facility_id_starts_at", "maintenance_windows", ["facility_id", "starts_at"])
    op.create_index("ix_maintenance_windows_equipment_id", "maintenance_windows", ["equipment_id"])

    op.create_table(
        "downtime_records",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("equipment_id", sa.String(36), nullable=True),
        sa.Column("production_order_id", sa.String(36), nullable=True),
        sa.Column("disruption_event_id", sa.String(36), nullable=True),
        sa.Column("source_dataset_id", sa.String(36), nullable=True),
        sa.Column("source_energy_record_id", sa.String(36), nullable=True),
        sa.Column("interruption_type", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_minutes", sa.Numeric(12, 2), nullable=False),
        sa.Column("lost_production_units", sa.Numeric(14, 4), nullable=True),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("estimated_financial_loss", sa.Numeric(14, 4), nullable=True),
        sa.Column("data_origin", sa.String(32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_downtime_records"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_downtime_records_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_downtime_records_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"], name="fk_downtime_records_equipment_id_equipment", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["production_order_id"], ["production_orders.id"], name="fk_downtime_records_production_order_id_production_orders", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["disruption_event_id"], ["grid_disruption_events.id"], name="fk_downtime_records_disruption_event_id_grid_disruption_events", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_dataset_id"], ["datasets.id"], name="fk_downtime_records_source_dataset_id_datasets", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_energy_record_id"], ["energy_records.id"], name="fk_downtime_records_source_energy_record_id_energy_records", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("interruption_type", ("grid_outage", "load_shedding", "voltage_sag", "backup_switchover", "equipment_fault", "maintenance", "material_shortage", "operator_delay", "other")), name="ck_downtime_records_interruption_type_valid"),
        sa.CheckConstraint(_in_values("data_origin", ("observed_upload", "manual_entry", "estimated")), name="ck_downtime_records_data_origin_valid"),
        sa.CheckConstraint("duration_minutes >= 0", name="ck_downtime_records_duration_non_negative"),
        sa.CheckConstraint("lost_production_units IS NULL OR lost_production_units >= 0", name="ck_downtime_records_lost_units_non_negative"),
        sa.CheckConstraint("estimated_financial_loss IS NULL OR estimated_financial_loss >= 0", name="ck_downtime_records_est_loss_non_negative"),
        sa.CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="ck_downtime_records_window_valid"),
    )
    op.create_index("ix_downtime_records_organization_id", "downtime_records", ["organization_id"])
    op.create_index("ix_downtime_records_facility_id_started_at", "downtime_records", ["facility_id", "started_at"])
    op.create_index("ix_downtime_records_disruption_event_id", "downtime_records", ["disruption_event_id"])
    op.create_index("ix_downtime_records_production_order_id", "downtime_records", ["production_order_id"])

    op.create_table(
        "production_queue_items",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("production_order_id", sa.String(36), nullable=False),
        sa.Column("updated_by_user_id", sa.String(36), nullable=True),
        sa.Column("queue_position", sa.Integer(), nullable=False),
        sa.Column("priority_override", sa.String(16), nullable=True),
        sa.Column("queue_status", sa.String(24), nullable=False),
        sa.Column("deadline_risk_flag", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_production_queue_items"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_production_queue_items_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_production_queue_items_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["production_order_id"], ["production_orders.id"], name="fk_production_queue_items_production_order_id_production_orders", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], name="fk_production_queue_items_updated_by_user_id_users", ondelete="SET NULL"),
        sa.UniqueConstraint("facility_id", "production_order_id", name="uq_production_queue_items_facility_id_production_order_id"),
        sa.CheckConstraint("queue_position >= 0", name="ck_production_queue_items_queue_position_non_negative"),
        sa.CheckConstraint(_in_values("priority_override", ("low", "medium", "high", "urgent")) + " OR priority_override IS NULL", name="ck_production_queue_items_priority_override_valid"),
        sa.CheckConstraint(_in_values("queue_status", ("queued", "active", "scheduled", "completed", "deferred")), name="ck_production_queue_items_queue_status_valid"),
    )
    op.create_index("ix_production_queue_items_organization_id", "production_queue_items", ["organization_id"])
    op.create_index("ix_production_queue_items_facility_id_queue_position", "production_queue_items", ["facility_id", "queue_position"])

    # ------------------------------------------------------------------
    # Domain E (remaining) — Analytics, Forecasts & Anomalies (5)
    # ------------------------------------------------------------------
    op.create_table(
        "energy_analytics_snapshots",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("computed_by_user_id", sa.String(36), nullable=True),
        sa.Column("snapshot_key", sa.String(120), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_energy_kwh", sa.Numeric(16, 4), nullable=True),
        sa.Column("average_energy_kwh", sa.Numeric(14, 4), nullable=True),
        sa.Column("peak_demand_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("total_energy_cost", sa.Numeric(16, 4), nullable=True),
        sa.Column("total_backup_energy_kwh", sa.Numeric(16, 4), nullable=True),
        sa.Column("total_backup_cost", sa.Numeric(16, 4), nullable=True),
        sa.Column("total_disruption_minutes", sa.Numeric(14, 2), nullable=True),
        sa.Column("total_downtime_minutes", sa.Numeric(14, 2), nullable=True),
        sa.Column("total_lost_units", sa.Numeric(16, 4), nullable=True),
        sa.Column("filters_json", _json_doc(), nullable=True),
        sa.Column("breakdown_json", _json_doc(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_energy_analytics_snapshots"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_energy_analytics_snapshots_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_energy_analytics_snapshots_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], name="fk_energy_analytics_snapshots_dataset_id_datasets", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["computed_by_user_id"], ["users.id"], name="fk_energy_analytics_snapshots_computed_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint("period_end IS NULL OR period_start IS NULL OR period_end >= period_start", name="ck_energy_analytics_snapshots_period_window_valid"),
        sa.CheckConstraint("total_energy_kwh IS NULL OR total_energy_kwh >= 0", name="ck_energy_analytics_snapshots_total_energy_non_negative"),
        sa.CheckConstraint("peak_demand_kw IS NULL OR peak_demand_kw >= 0", name="ck_energy_analytics_snapshots_peak_demand_non_negative"),
        sa.CheckConstraint("total_energy_cost IS NULL OR total_energy_cost >= 0", name="ck_energy_analytics_snapshots_total_cost_non_negative"),
    )
    op.create_index("ix_energy_analytics_snapshots_organization_id", "energy_analytics_snapshots", ["organization_id"])
    op.create_index("ix_energy_analytics_snapshots_dataset_id", "energy_analytics_snapshots", ["dataset_id"])
    op.create_index("ix_energy_analytics_snapshots_computed_at", "energy_analytics_snapshots", ["computed_at"])

    op.create_table(
        "forecast_runs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("model_registry_id", sa.String(36), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("method_name", sa.String(80), nullable=False),
        sa.Column("result_origin", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("target_metric", sa.String(32), nullable=False),
        sa.Column("interval_granularity", sa.String(16), nullable=False),
        sa.Column("horizon_steps", sa.Integer(), nullable=False),
        sa.Column("peak_risk_threshold_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("parameters_json", _json_doc(), nullable=True),
        sa.Column("summary_metrics_json", _json_doc(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_forecast_runs"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_forecast_runs_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_forecast_runs_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], name="fk_forecast_runs_dataset_id_datasets", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["model_registry_id"], ["ml_model_registry.id"], name="fk_forecast_runs_model_registry_id_ml_model_registry", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_forecast_runs_created_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("result_origin", ("statistical_engine", "ml_model")), name="ck_forecast_runs_result_origin_valid"),
        sa.CheckConstraint(_in_values("status", ("running", "completed", "failed")), name="ck_forecast_runs_status_valid"),
        sa.CheckConstraint(_in_values("interval_granularity", ("hourly", "daily", "weekly")), name="ck_forecast_runs_interval_granularity_valid"),
        sa.CheckConstraint("horizon_steps > 0", name="ck_forecast_runs_horizon_steps_positive"),
        sa.CheckConstraint("peak_risk_threshold_kw IS NULL OR peak_risk_threshold_kw > 0", name="ck_forecast_runs_peak_threshold_positive"),
    )
    op.create_index("ix_forecast_runs_organization_id", "forecast_runs", ["organization_id"])
    op.create_index("ix_forecast_runs_dataset_id", "forecast_runs", ["dataset_id"])
    op.create_index("ix_forecast_runs_facility_id_created_at", "forecast_runs", ["facility_id", "created_at"])

    op.create_table(
        "forecast_points",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("forecast_run_id", sa.String(36), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("target_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("predicted_value", sa.Numeric(14, 4), nullable=False),
        sa.Column("lower_bound", sa.Numeric(14, 4), nullable=True),
        sa.Column("upper_bound", sa.Numeric(14, 4), nullable=True),
        sa.Column("is_peak_risk", sa.Boolean(), nullable=False),
        sa.Column("peak_risk_level", sa.String(24), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_forecast_points"),
        sa.ForeignKeyConstraint(["forecast_run_id"], ["forecast_runs.id"], name="fk_forecast_points_forecast_run_id_forecast_runs", ondelete="CASCADE"),
        sa.UniqueConstraint("forecast_run_id", "step_index", name="uq_forecast_points_forecast_run_id_step_index"),
        sa.CheckConstraint("step_index >= 0", name="ck_forecast_points_step_index_non_negative"),
        sa.CheckConstraint("predicted_value >= 0", name="ck_forecast_points_predicted_value_non_negative"),
        sa.CheckConstraint("lower_bound IS NULL OR upper_bound IS NULL OR upper_bound >= lower_bound", name="ck_forecast_points_bounds_order_valid"),
    )
    op.create_index("ix_forecast_points_forecast_run_id_target_timestamp", "forecast_points", ["forecast_run_id", "target_timestamp"])

    op.create_table(
        "anomaly_runs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=False),
        sa.Column("model_registry_id", sa.String(36), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("method_name", sa.String(80), nullable=False),
        sa.Column("result_origin", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("sensitivity_threshold", sa.Numeric(8, 4), nullable=True),
        sa.Column("anomaly_count", sa.Integer(), nullable=False),
        sa.Column("parameters_json", _json_doc(), nullable=True),
        sa.Column("summary_metrics_json", _json_doc(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_anomaly_runs"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_anomaly_runs_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_anomaly_runs_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], name="fk_anomaly_runs_dataset_id_datasets", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["model_registry_id"], ["ml_model_registry.id"], name="fk_anomaly_runs_model_registry_id_ml_model_registry", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_anomaly_runs_created_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("result_origin", ("statistical_engine", "ml_model")), name="ck_anomaly_runs_result_origin_valid"),
        sa.CheckConstraint(_in_values("status", ("running", "completed", "failed")), name="ck_anomaly_runs_status_valid"),
        sa.CheckConstraint("anomaly_count >= 0", name="ck_anomaly_runs_anomaly_count_non_negative"),
    )
    op.create_index("ix_anomaly_runs_organization_id", "anomaly_runs", ["organization_id"])
    op.create_index("ix_anomaly_runs_dataset_id", "anomaly_runs", ["dataset_id"])
    op.create_index("ix_anomaly_runs_facility_id_created_at", "anomaly_runs", ["facility_id", "created_at"])

    op.create_table(
        "anomaly_events",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("anomaly_run_id", sa.String(36), nullable=False),
        sa.Column("energy_record_id", sa.String(36), nullable=True),
        sa.Column("equipment_id", sa.String(36), nullable=True),
        sa.Column("reviewed_by_user_id", sa.String(36), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metric_name", sa.String(64), nullable=False),
        sa.Column("observed_value", sa.Numeric(14, 4), nullable=False),
        sa.Column("expected_value", sa.Numeric(14, 4), nullable=True),
        sa.Column("deviation_score", sa.Numeric(10, 4), nullable=True),
        sa.Column("deviation_pct", sa.Numeric(10, 4), nullable=True),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("classification", sa.String(32), nullable=False),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_anomaly_events"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_anomaly_events_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["anomaly_run_id"], ["anomaly_runs.id"], name="fk_anomaly_events_anomaly_run_id_anomaly_runs", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["energy_record_id"], ["energy_records.id"], name="fk_anomaly_events_energy_record_id_energy_records", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"], name="fk_anomaly_events_equipment_id_equipment", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], name="fk_anomaly_events_reviewed_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("severity", ("Low", "Moderate", "High")), name="ck_anomaly_events_severity_valid"),
        sa.CheckConstraint(_in_values("direction", ("high", "low")), name="ck_anomaly_events_direction_valid"),
        sa.CheckConstraint(_in_values("classification", ("Unclassified", "Grid Disruption", "Backup Power Switch", "Equipment Issue", "Meter Issue")), name="ck_anomaly_events_classification_valid"),
    )
    op.create_index("ix_anomaly_events_organization_id", "anomaly_events", ["organization_id"])
    op.create_index("ix_anomaly_events_anomaly_run_id", "anomaly_events", ["anomaly_run_id"])
    op.create_index("ix_anomaly_events_classification", "anomaly_events", ["classification"])
    op.create_index("ix_anomaly_events_detected_at", "anomaly_events", ["detected_at"])

    # ------------------------------------------------------------------
    # Domain F1 — Scheduling Runs, Alternatives, Slots & Impact (4)
    # ------------------------------------------------------------------
    op.create_table(
        "schedule_runs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("source_dataset_id", sa.String(36), nullable=True),
        sa.Column("forecast_run_id", sa.String(36), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("engine_version", sa.String(32), nullable=False),
        sa.Column("recommended_strategy_key", sa.String(24), nullable=True),
        sa.Column("inputs_snapshot_json", _json_doc(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_schedule_runs"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_schedule_runs_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_schedule_runs_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_dataset_id"], ["datasets.id"], name="fk_schedule_runs_source_dataset_id_datasets", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["forecast_run_id"], ["forecast_runs.id"], name="fk_schedule_runs_forecast_run_id_forecast_runs", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_schedule_runs_created_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("mode", ("single_order", "multi_order_queue")), name="ck_schedule_runs_mode_valid"),
        sa.CheckConstraint(_in_values("status", ("draft", "completed", "approved", "archived")), name="ck_schedule_runs_status_valid"),
        sa.CheckConstraint(_in_values("recommended_strategy_key", ("earliest", "cost_min", "peak_smooth", "priority_queue")) + " OR recommended_strategy_key IS NULL", name="ck_schedule_runs_recommended_strategy_valid"),
    )
    op.create_index("ix_schedule_runs_organization_id", "schedule_runs", ["organization_id"])
    op.create_index("ix_schedule_runs_facility_id_created_at", "schedule_runs", ["facility_id", "created_at"])

    op.create_table(
        "schedule_alternatives",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("schedule_run_id", sa.String(36), nullable=False),
        sa.Column("strategy_key", sa.String(24), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("is_recommended", sa.Boolean(), nullable=False),
        sa.Column("is_feasible", sa.Boolean(), nullable=False),
        sa.Column("meets_deadline", sa.Boolean(), nullable=False),
        sa.Column("deadline_risk_level", sa.String(16), nullable=False),
        sa.Column("estimated_energy_kwh", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_peak_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_total_cost", sa.Numeric(14, 4), nullable=True),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("estimated_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estimated_finish_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("metrics_json", _json_doc(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_schedule_alternatives"),
        sa.ForeignKeyConstraint(["schedule_run_id"], ["schedule_runs.id"], name="fk_schedule_alternatives_schedule_run_id_schedule_runs", ondelete="CASCADE"),
        sa.UniqueConstraint("schedule_run_id", "strategy_key", name="uq_schedule_alternatives_schedule_run_id_strategy_key"),
        sa.CheckConstraint(_in_values("strategy_key", ("earliest", "cost_min", "peak_smooth", "priority_queue")), name="ck_schedule_alternatives_strategy_key_valid"),
        sa.CheckConstraint(_in_values("deadline_risk_level", ("low", "medium", "high", "missed")), name="ck_schedule_alternatives_deadline_risk_level_valid"),
        sa.CheckConstraint("estimated_total_cost IS NULL OR estimated_total_cost >= 0", name="ck_schedule_alternatives_est_cost_non_negative"),
        sa.CheckConstraint("estimated_peak_kw IS NULL OR estimated_peak_kw >= 0", name="ck_schedule_alternatives_est_peak_non_negative"),
        sa.CheckConstraint("estimated_energy_kwh IS NULL OR estimated_energy_kwh >= 0", name="ck_schedule_alternatives_est_energy_non_negative"),
    )
    op.create_index("ix_schedule_alternatives_schedule_run_id", "schedule_alternatives", ["schedule_run_id"])

    op.create_table(
        "schedule_slots",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("schedule_run_id", sa.String(36), nullable=False),
        sa.Column("alternative_id", sa.String(36), nullable=True),
        sa.Column("production_order_id", sa.String(36), nullable=True),
        sa.Column("equipment_id", sa.String(36), nullable=True),
        sa.Column("shift_id", sa.String(36), nullable=True),
        sa.Column("strategy_key", sa.String(24), nullable=False),
        sa.Column("sequence_index", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("planned_units", sa.Numeric(14, 4), nullable=True),
        sa.Column("allocated_energy_kwh", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_peak_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_cost", sa.Numeric(14, 4), nullable=True),
        sa.Column("tariff_band", sa.String(16), nullable=True),
        sa.Column("is_backup_slot", sa.Boolean(), nullable=False),
        sa.Column("is_deadline_risk", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_schedule_slots"),
        sa.ForeignKeyConstraint(["schedule_run_id"], ["schedule_runs.id"], name="fk_schedule_slots_schedule_run_id_schedule_runs", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["alternative_id"], ["schedule_alternatives.id"], name="fk_schedule_slots_alternative_id_schedule_alternatives", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["production_order_id"], ["production_orders.id"], name="fk_schedule_slots_production_order_id_production_orders", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"], name="fk_schedule_slots_equipment_id_equipment", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["shift_id"], ["production_shifts.id"], name="fk_schedule_slots_shift_id_production_shifts", ondelete="SET NULL"),
        sa.UniqueConstraint("schedule_run_id", "strategy_key", "sequence_index", name="uq_schedule_slots_run_strategy_sequence"),
        sa.CheckConstraint(_in_values("strategy_key", ("earliest", "cost_min", "peak_smooth", "priority_queue")), name="ck_schedule_slots_strategy_key_valid"),
        sa.CheckConstraint("tariff_band IS NULL OR " + _in_values("tariff_band", ("Flat", "Off-Peak", "Mid-Peak", "On-Peak", "Backup", "Unset")), name="ck_schedule_slots_tariff_band_valid"),
        sa.CheckConstraint("sequence_index >= 0", name="ck_schedule_slots_sequence_index_non_negative"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_schedule_slots_window_valid"),
        sa.CheckConstraint("planned_units IS NULL OR planned_units >= 0", name="ck_schedule_slots_planned_units_non_negative"),
        sa.CheckConstraint("allocated_energy_kwh IS NULL OR allocated_energy_kwh >= 0", name="ck_schedule_slots_alloc_energy_non_negative"),
        sa.CheckConstraint("estimated_cost IS NULL OR estimated_cost >= 0", name="ck_schedule_slots_est_cost_non_negative"),
        sa.CheckConstraint("estimated_peak_kw IS NULL OR estimated_peak_kw >= 0", name="ck_schedule_slots_est_peak_non_negative"),
    )
    op.create_index("ix_schedule_slots_schedule_run_id", "schedule_slots", ["schedule_run_id"])
    op.create_index("ix_schedule_slots_alternative_id", "schedule_slots", ["alternative_id"])
    op.create_index("ix_schedule_slots_equipment_id", "schedule_slots", ["equipment_id"])

    op.create_table(
        "business_impact_comparisons",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("schedule_run_id", sa.String(36), nullable=False),
        sa.Column("baseline_alternative_id", sa.String(36), nullable=True),
        sa.Column("recommended_alternative_id", sa.String(36), nullable=True),
        sa.Column("baseline_label", sa.String(120), nullable=False),
        sa.Column("recommended_label", sa.String(120), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("estimated_cost_delta", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_cost_delta_pct", sa.Numeric(8, 4), nullable=True),
        sa.Column("estimated_peak_kw_delta", sa.Numeric(14, 4), nullable=True),
        sa.Column("estimated_peak_kw_delta_pct", sa.Numeric(8, 4), nullable=True),
        sa.Column("estimated_downtime_min_delta", sa.Numeric(12, 2), nullable=True),
        sa.Column("estimated_energy_kwh_delta", sa.Numeric(14, 4), nullable=True),
        sa.Column("is_realized_actual", sa.Boolean(), nullable=False),
        sa.Column("estimation_method", sa.String(64), nullable=False),
        sa.Column("assumptions_json", _json_doc(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_business_impact_comparisons"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_business_impact_comparisons_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["schedule_run_id"], ["schedule_runs.id"], name="fk_business_impact_comparisons_schedule_run_id_schedule_runs", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["baseline_alternative_id"], ["schedule_alternatives.id"], name="fk_business_impact_comparisons_baseline_alternative_id_schedule_alternatives", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["recommended_alternative_id"], ["schedule_alternatives.id"], name="fk_business_impact_comparisons_recommended_alternative_id_schedule_alternatives", ondelete="SET NULL"),
        sa.CheckConstraint("NOT is_realized_actual", name="ck_business_impact_comparisons_not_realized_actual"),
    )
    op.create_index("ix_business_impact_comparisons_organization_id", "business_impact_comparisons", ["organization_id"])
    op.create_index("ix_business_impact_comparisons_schedule_run_id", "business_impact_comparisons", ["schedule_run_id"])

    # ------------------------------------------------------------------
    # Domain F2 — Reports, Notifications, Factory Settings & Audit (4)
    # ------------------------------------------------------------------
    op.create_table(
        "reports",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=True),
        sa.Column("schedule_run_id", sa.String(36), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("title", sa.String(220), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("format", sa.String(24), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("filters_json", _json_doc(), nullable=True),
        sa.Column("summary_payload_json", _json_doc(), nullable=True),
        sa.Column("storage_ref", sa.String(500), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_reports"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_reports_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_reports_facility_id_facilities", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], name="fk_reports_dataset_id_datasets", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["schedule_run_id"], ["schedule_runs.id"], name="fk_reports_schedule_run_id_schedule_runs", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_reports_created_by_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint(_in_values("category", ("energy", "cost_efficiency", "forecast", "anomaly", "production", "disruption_impact")), name="ck_reports_category_valid"),
        sa.CheckConstraint(_in_values("format", ("summary_json", "csv", "pdf_snapshot", "print_view")), name="ck_reports_format_valid"),
        sa.CheckConstraint("period_end IS NULL OR period_start IS NULL OR period_end >= period_start", name="ck_reports_period_window_valid"),
    )
    op.create_index("ix_reports_organization_id", "reports", ["organization_id"])
    op.create_index("ix_reports_facility_id_category", "reports", ["facility_id", "category"])
    op.create_index("ix_reports_generated_at", "reports", ["generated_at"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=True),
        sa.Column("recipient_user_id", sa.String(36), nullable=False),
        sa.Column("notification_type", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("related_entity_type", sa.String(64), nullable=True),
        sa.Column("related_entity_id", sa.String(36), nullable=True),
        sa.Column("is_read", sa.Boolean(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_notifications"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_notifications_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_notifications_facility_id_facilities", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["recipient_user_id"], ["users.id"], name="fk_notifications_recipient_user_id_users", ondelete="CASCADE"),
        sa.CheckConstraint(_in_values("severity", ("info", "warning", "critical")), name="ck_notifications_severity_valid"),
        sa.CheckConstraint(_in_values("notification_type", ("anomaly_alert", "demand_limit_warning", "grid_disruption", "deadline_risk", "dataset_ready", "report_ready", "system")), name="ck_notifications_notification_type_valid"),
    )
    op.create_index("ix_notifications_organization_id", "notifications", ["organization_id"])
    op.create_index("ix_notifications_recipient_user_id_is_read", "notifications", ["recipient_user_id", "is_read"])

    op.create_table(
        "factory_settings",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("facility_id", sa.String(36), nullable=False),
        sa.Column("default_currency", sa.String(3), nullable=False),
        sa.Column("default_energy_unit", sa.String(8), nullable=False),
        sa.Column("operating_hours_per_day", sa.Numeric(4, 2), nullable=False),
        sa.Column("default_demand_limit_kw", sa.Numeric(14, 4), nullable=True),
        sa.Column("default_tariff_rate", sa.Numeric(12, 6), nullable=True),
        sa.Column("backup_tariff_rate", sa.Numeric(12, 6), nullable=True),
        sa.Column("anomaly_z_threshold", sa.Numeric(6, 3), nullable=True),
        sa.Column("production_calendar_json", _json_doc(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_factory_settings"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_factory_settings_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_factory_settings_facility_id_facilities", ondelete="CASCADE"),
        sa.UniqueConstraint("facility_id", name="uq_factory_settings_facility_id"),
        sa.CheckConstraint(_in_values("default_energy_unit", ("kWh", "MWh", "GJ")), name="ck_factory_settings_energy_unit_valid"),
        sa.CheckConstraint("operating_hours_per_day >= 1 AND operating_hours_per_day <= 24", name="ck_factory_settings_operating_hours_range"),
        sa.CheckConstraint("default_demand_limit_kw IS NULL OR default_demand_limit_kw > 0", name="ck_factory_settings_demand_limit_positive"),
        sa.CheckConstraint("default_tariff_rate IS NULL OR default_tariff_rate >= 0", name="ck_factory_settings_tariff_rate_non_negative"),
        sa.CheckConstraint("backup_tariff_rate IS NULL OR backup_tariff_rate >= 0", name="ck_factory_settings_backup_rate_non_negative"),
        sa.CheckConstraint("anomaly_z_threshold IS NULL OR anomaly_z_threshold > 0", name="ck_factory_settings_anomaly_threshold_positive"),
    )
    op.create_index("ix_factory_settings_organization_id", "factory_settings", ["organization_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("organization_id", sa.String(36), nullable=True),
        sa.Column("facility_id", sa.String(36), nullable=True),
        sa.Column("actor_user_id", sa.String(36), nullable=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("changes_json", _json_doc(), nullable=True),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_audit_logs"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_audit_logs_organization_id_organizations", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["facility_id"], ["facilities.id"], name="fk_audit_logs_facility_id_facilities", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name="fk_audit_logs_actor_user_id_users", ondelete="SET NULL"),
        sa.CheckConstraint("length(trim(action)) > 0", name="ck_audit_logs_action_not_blank"),
        sa.CheckConstraint("length(trim(entity_type)) > 0", name="ck_audit_logs_entity_type_not_blank"),
    )
    op.create_index("ix_audit_logs_organization_id_created_at", "audit_logs", ["organization_id", "created_at"])
    op.create_index("ix_audit_logs_actor_user_id", "audit_logs", ["actor_user_id"])
    op.create_index("ix_audit_logs_entity_type_entity_id", "audit_logs", ["entity_type", "entity_id"])


def downgrade() -> None:
    # Reverse dependency order of upgrade()
    op.drop_table("audit_logs")
    op.drop_table("factory_settings")
    op.drop_table("notifications")
    op.drop_table("reports")
    op.drop_table("business_impact_comparisons")
    op.drop_table("schedule_slots")
    op.drop_table("schedule_alternatives")
    op.drop_table("schedule_runs")
    op.drop_table("anomaly_events")
    op.drop_table("anomaly_runs")
    op.drop_table("forecast_points")
    op.drop_table("forecast_runs")
    op.drop_table("energy_analytics_snapshots")
    op.drop_table("production_queue_items")
    op.drop_table("downtime_records")
    op.drop_table("maintenance_windows")
    op.drop_table("backup_energy_logs")
    op.drop_table("disruption_investigations")
    op.drop_table("grid_disruption_events")
    op.drop_table("energy_records")
    op.drop_table("production_orders")
    op.drop_table("dataset_upload_history")
    op.drop_table("datasets")
    op.drop_table("demand_limits")
    op.drop_table("electricity_tariffs")
    op.drop_table("production_shifts")
    op.drop_table("equipment")
    op.drop_table("energy_sources")
    op.drop_table("ml_model_registry")
    op.drop_table("user_preferences")
    op.drop_table("organization_memberships")
    op.drop_table("facilities")
    op.drop_table("role_permissions")
    op.drop_table("organizations")
    op.drop_table("permissions")
    op.drop_table("roles")
    op.drop_table("users")
