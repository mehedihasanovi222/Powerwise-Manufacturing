"""Isolated SQLite in-memory tests for PowerWise Phase 4.2 ORM models and constraints."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401 - ensures all 37 ORM tables are registered
from app.models import (
    AnomalyEvent,
    AnomalyRun,
    AuditLog,
    BackupEnergyLog,
    Base,
    BusinessImpactComparison,
    Dataset,
    DatasetUploadHistory,
    DemandLimit,
    DisruptionInvestigation,
    DowntimeRecord,
    ElectricityTariff,
    EnergyAnalyticsSnapshot,
    EnergyRecord,
    EnergySource,
    Equipment,
    Facility,
    FactorySettings,
    ForecastPoint,
    ForecastRun,
    GridDisruptionEvent,
    MaintenanceWindow,
    MlModelRegistry,
    Notification,
    Organization,
    OrganizationMembership,
    Permission,
    ProductionOrder,
    ProductionQueueItem,
    ProductionShift,
    Report,
    Role,
    RolePermission,
    ScheduleAlternative,
    ScheduleRun,
    ScheduleSlot,
    User,
    UserPreference,
)

EXPECTED_TABLES: frozenset[str] = frozenset(
    {
        # Domain A (8)
        "users",
        "roles",
        "permissions",
        "role_permissions",
        "organizations",
        "facilities",
        "organization_memberships",
        "user_preferences",
        # Domain B (8)
        "energy_sources",
        "equipment",
        "production_shifts",
        "electricity_tariffs",
        "demand_limits",
        "datasets",
        "dataset_upload_history",
        "energy_records",
        # Domain C (3)
        "grid_disruption_events",
        "disruption_investigations",
        "backup_energy_logs",
        # Domain D (4)
        "production_orders",
        "maintenance_windows",
        "downtime_records",
        "production_queue_items",
        # Domain E (6)
        "ml_model_registry",
        "energy_analytics_snapshots",
        "forecast_runs",
        "forecast_points",
        "anomaly_runs",
        "anomaly_events",
        # Domain F1 (4)
        "schedule_runs",
        "schedule_alternatives",
        "schedule_slots",
        "business_impact_comparisons",
        # Domain F2 (4)
        "reports",
        "notifications",
        "factory_settings",
        "audit_logs",
    }
)


@pytest.fixture()
def db_session() -> Iterator[Session]:
    """Create an isolated SQLite in-memory database with FK enforcement enabled."""
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_core_tenant(
    session: Session,
    *,
    slug: str = "acme-mfg",
    email: str = "ops@acme.example",
    facility_code: str = "PLT-01",
) -> dict[str, object]:
    user = User(email=email, full_name="Alex Rivera", job_title="Operations Manager")
    role = Role(code=f"operations_manager_{slug}", name="Operations Manager", scope="organization")
    permission = Permission(code=f"datasets:read:{slug}", domain="datasets")
    org = Organization(name=f"Org {slug}", slug=slug)
    session.add_all([user, role, permission, org])
    session.flush()

    role_perm = RolePermission(role_id=role.id, permission_id=permission.id)
    facility = Facility(organization_id=org.id, name="Main Plant", code=facility_code)
    session.add_all([role_perm, facility])
    session.flush()

    membership = OrganizationMembership(
        organization_id=org.id,
        user_id=user.id,
        role_id=role.id,
        default_facility_id=facility.id,
        status="active",
        is_default=True,
    )
    pref = UserPreference(
        user_id=user.id,
        default_organization_id=org.id,
        default_facility_id=facility.id,
    )
    settings = FactorySettings(
        organization_id=org.id,
        facility_id=facility.id,
    )
    session.add_all([membership, pref, settings])
    session.flush()

    return {
        "user": user,
        "role": role,
        "permission": permission,
        "org": org,
        "facility": facility,
        "membership": membership,
        "pref": pref,
        "settings": settings,
    }


def test_all_37_tables_registered() -> None:
    actual = frozenset(Base.metadata.tables.keys())
    assert len(EXPECTED_TABLES) == 37
    assert actual == EXPECTED_TABLES


def test_full_domain_relationship_traversal(db_session: Session) -> None:
    now = datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc)
    ctx = _seed_core_tenant(db_session)
    org: Organization = ctx["org"]  # type: ignore[assignment]
    facility: Facility = ctx["facility"]  # type: ignore[assignment]
    user: User = ctx["user"]  # type: ignore[assignment]

    source = EnergySource(
        organization_id=org.id,
        facility_id=facility.id,
        code="GRID-1",
        name="Utility Grid",
        source_type="grid",
    )
    machine = Equipment(
        organization_id=org.id,
        facility_id=facility.id,
        name="CNC Line 1",
        rated_power_kw=Decimal("120.5"),
    )
    shift = ProductionShift(
        organization_id=org.id,
        facility_id=facility.id,
        name="Day Shift",
        start_time=time(6, 0),
        end_time=time(14, 0),
    )
    tariff = ElectricityTariff(
        organization_id=org.id,
        facility_id=facility.id,
        name="Industrial TOU",
        tariff_structure="tou",
        tariff_band="On-Peak",
        base_rate_per_kwh=Decimal("0.180000"),
        tou_peak_start_hour=9,
        tou_peak_end_hour=17,
        effective_from=date(2026, 1, 1),
    )
    demand_limit = DemandLimit(
        organization_id=org.id,
        facility_id=facility.id,
        name="Contract Cap",
        limit_kw=Decimal("500"),
        warning_threshold_pct=Decimal("90"),
        effective_from=date(2026, 1, 1),
    )
    dataset = Dataset(
        organization_id=org.id,
        facility_id=facility.id,
        uploaded_by_user_id=user.id,
        name="December Telemetry",
        record_count=1,
    )
    db_session.add_all([source, machine, shift, tariff, demand_limit, dataset])
    db_session.flush()

    upload = DatasetUploadHistory(
        organization_id=org.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        uploaded_by_user_id=user.id,
        original_filename="dec.csv",
        upload_status="imported",
        rows_total=1,
        rows_imported=1,
        rows_rejected=0,
        uploaded_at=now,
    )
    order = ProductionOrder(
        organization_id=org.id,
        facility_id=facility.id,
        equipment_id=machine.id,
        source_dataset_id=dataset.id,
        order_code="PO-1001",
        name="Bracket Batch",
        priority="high",
        status="queued",
        required_quantity=Decimal("250"),
        production_duration_hours=Decimal("5"),
        available_capacity_per_hr=Decimal("50"),
        due_at=now + timedelta(days=2),
    )
    db_session.add_all([upload, order])
    db_session.flush()

    record = EnergyRecord(
        organization_id=org.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        equipment_id=machine.id,
        shift_id=shift.id,
        energy_source_id=source.id,
        tariff_id=tariff.id,
        production_order_ref_id=order.id,
        row_index=0,
        recorded_at=now,
        energy_kwh=Decimal("100.25"),
        demand_kw=Decimal("110.0"),
        production_output=Decimal("50"),
        grid_disruption_status="load_shedding",
        disruption_duration_min=Decimal("30"),
        downtime_duration_min=Decimal("15"),
        lost_production_units=Decimal("12"),
        backup_energy_kwh=Decimal("20"),
        backup_energy_cost=Decimal("9.5"),
        production_order_code="PO-1001",
        tariff_rate=Decimal("0.18"),
        energy_cost=Decimal("18.045"),
    )
    db_session.add(record)
    db_session.flush()

    disruption = GridDisruptionEvent(
        organization_id=org.id,
        facility_id=facility.id,
        source_dataset_id=dataset.id,
        source_energy_record_id=record.id,
        event_type="load_shedding",
        severity="high",
        title="Feeder curtailment",
        started_at=now,
        ended_at=now + timedelta(minutes=30),
        duration_minutes=Decimal("30"),
    )
    maint = MaintenanceWindow(
        organization_id=org.id,
        facility_id=facility.id,
        equipment_id=machine.id,
        title="Bearing inspection",
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=1, hours=2),
    )
    queue_item = ProductionQueueItem(
        organization_id=org.id,
        facility_id=facility.id,
        production_order_id=order.id,
        queue_position=0,
    )
    model_meta = MlModelRegistry(
        organization_id=org.id,
        model_key="future-demand-xgb",
        version="0.1.0",
        task_type="demand_forecast",
        algorithm_name="xgboost_placeholder",
    )
    db_session.add_all([disruption, maint, queue_item, model_meta])
    db_session.flush()

    investigation = DisruptionInvestigation(
        organization_id=org.id,
        facility_id=facility.id,
        disruption_event_id=disruption.id,
        assigned_to_user_id=user.id,
        status="open",
    )
    backup_log = BackupEnergyLog(
        organization_id=org.id,
        facility_id=facility.id,
        energy_source_id=source.id,
        disruption_event_id=disruption.id,
        started_at=now,
        energy_kwh=Decimal("20"),
        total_cost=Decimal("9.5"),
        cost_origin="observed_upload",
    )
    downtime = DowntimeRecord(
        organization_id=org.id,
        facility_id=facility.id,
        equipment_id=machine.id,
        production_order_id=order.id,
        disruption_event_id=disruption.id,
        interruption_type="load_shedding",
        started_at=now,
        duration_minutes=Decimal("15"),
        lost_production_units=Decimal("12"),
    )
    snapshot = EnergyAnalyticsSnapshot(
        organization_id=org.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        snapshot_key="overview-default",
        total_energy_kwh=Decimal("100.25"),
        computed_at=now,
    )
    forecast_run = ForecastRun(
        organization_id=org.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        model_registry_id=model_meta.id,
        interval_granularity="daily",
        horizon_steps=14,
    )
    anomaly_run = AnomalyRun(
        organization_id=org.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        anomaly_count=1,
    )
    db_session.add_all([investigation, backup_log, downtime, snapshot, forecast_run, anomaly_run])
    db_session.flush()

    forecast_pt = ForecastPoint(
        forecast_run_id=forecast_run.id,
        step_index=0,
        target_timestamp=now + timedelta(hours=1),
        predicted_value=Decimal("105"),
        lower_bound=Decimal("95"),
        upper_bound=Decimal("115"),
    )
    anomaly_evt = AnomalyEvent(
        organization_id=org.id,
        anomaly_run_id=anomaly_run.id,
        energy_record_id=record.id,
        equipment_id=machine.id,
        reviewed_by_user_id=user.id,
        detected_at=now,
        observed_value=Decimal("190"),
        severity="High",
        direction="high",
        classification="Grid Disruption",
    )
    sched_run = ScheduleRun(
        organization_id=org.id,
        facility_id=facility.id,
        source_dataset_id=dataset.id,
        forecast_run_id=forecast_run.id,
        name="Shift Plan",
        mode="multi_order_queue",
        recommended_strategy_key="cost_min",
    )
    db_session.add_all([forecast_pt, anomaly_evt, sched_run])
    db_session.flush()

    alt_base = ScheduleAlternative(
        schedule_run_id=sched_run.id,
        strategy_key="earliest",
        label="Earliest Start",
        estimated_total_cost=Decimal("120"),
    )
    alt_rec = ScheduleAlternative(
        schedule_run_id=sched_run.id,
        strategy_key="cost_min",
        label="Cost Minimized",
        is_recommended=True,
        estimated_total_cost=Decimal("95"),
    )
    db_session.add_all([alt_base, alt_rec])
    db_session.flush()

    slot = ScheduleSlot(
        schedule_run_id=sched_run.id,
        alternative_id=alt_rec.id,
        production_order_id=order.id,
        equipment_id=machine.id,
        shift_id=shift.id,
        strategy_key="cost_min",
        sequence_index=0,
        starts_at=now + timedelta(hours=4),
        ends_at=now + timedelta(hours=5),
        planned_units=Decimal("50"),
        tariff_band="Off-Peak",
        is_backup_slot=False,
    )
    slot_2 = ScheduleSlot(
        schedule_run_id=sched_run.id,
        alternative_id=alt_rec.id,
        production_order_id=order.id,
        equipment_id=machine.id,
        shift_id=shift.id,
        strategy_key="cost_min",
        sequence_index=1,
        starts_at=now + timedelta(hours=5),
        ends_at=now + timedelta(hours=6),
        planned_units=Decimal("50"),
        tariff_band="Backup",
        is_backup_slot=True,
    )
    impact = BusinessImpactComparison(
        organization_id=org.id,
        schedule_run_id=sched_run.id,
        baseline_alternative_id=alt_base.id,
        recommended_alternative_id=alt_rec.id,
        baseline_label="Earliest Start",
        recommended_label="Cost Minimized",
        estimated_cost_delta=Decimal("-25"),
    )
    report = Report(
        organization_id=org.id,
        facility_id=facility.id,
        dataset_id=dataset.id,
        schedule_run_id=sched_run.id,
        title="Disruption Impact Summary",
        category="disruption_impact",
        generated_at=now,
    )
    notif = Notification(
        organization_id=org.id,
        facility_id=facility.id,
        recipient_user_id=user.id,
        notification_type="grid_disruption",
        severity="warning",
        title="Load shedding detected",
        message="Feeder curtailment lasted 30 minutes.",
    )
    audit = AuditLog(
        organization_id=org.id,
        facility_id=facility.id,
        actor_user_id=user.id,
        action="schedule_run.created",
        entity_type="schedule_run",
        entity_id=sched_run.id,
    )
    db_session.add_all([slot, slot_2, impact, report, notif, audit])
    db_session.commit()

    # Traverse relationships
    assert len(org.facilities) == 1
    assert facility.settings is not None
    assert user.preferences is not None
    assert len(dataset.records) == 1
    assert len(dataset.upload_history) == 1
    assert len(disruption.investigations) == 1
    assert len(disruption.backup_energy_logs) == 1
    assert len(order.queue_items) == 1
    assert len(forecast_run.points) == 1
    assert len(anomaly_run.events) == 1
    assert len(sched_run.alternatives) == 2
    assert len(sched_run.slots) == 2
    assert sched_run.impact_comparisons[0].is_realized_actual is False


def test_incomplete_imported_order_and_header_only_dataset(db_session: Session) -> None:
    ctx = _seed_core_tenant(db_session)
    org: Organization = ctx["org"]  # type: ignore[assignment]
    facility: Facility = ctx["facility"]  # type: ignore[assignment]

    empty_ds = Dataset(
        organization_id=org.id,
        facility_id=facility.id,
        name="Header Only CSV",
        record_count=0,
        review_status="pending_review",
    )
    incomplete_order = ProductionOrder(
        organization_id=org.id,
        facility_id=facility.id,
        order_code="PO-INCOMPLETE",
        name="Imported Without Metrics",
        status="incomplete",
        source_origin="imported_dataset",
        required_quantity=None,
        production_duration_hours=None,
        available_capacity_per_hr=None,
    )
    prod_only_ds = Dataset(
        organization_id=org.id,
        facility_id=facility.id,
        name="Production Only CSV",
        category="production",
        record_count=1,
    )
    db_session.add_all([empty_ds, incomplete_order, prod_only_ds])
    db_session.flush()
    prod_only_row = EnergyRecord(
        organization_id=org.id,
        facility_id=facility.id,
        dataset_id=prod_only_ds.id,
        row_index=1,
        recorded_at=datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc),
        energy_kwh=None,
        production_output=Decimal("42"),
        grid_disruption_status="blackout",
        is_disruption_event=True,
    )
    db_session.add(prod_only_row)
    db_session.commit()

    assert empty_ds.record_count == 0
    assert incomplete_order.required_quantity is None
    assert prod_only_row.energy_kwh is None
    assert prod_only_row.is_disruption_event is True


def test_foreign_key_and_restrict_delete_enforcement(db_session: Session) -> None:
    ctx = _seed_core_tenant(db_session)
    org: Organization = ctx["org"]  # type: ignore[assignment]

    # Invalid FK rejected
    bad_facility = Facility(
        organization_id="00000000-0000-0000-0000-000000000000",
        name="Orphan Plant",
        code="ORPH-1",
    )
    db_session.add(bad_facility)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # RESTRICT prevents deleting organization referenced by facility
    persisted_org = db_session.scalar(select(Organization).where(Organization.id == org.id))
    assert persisted_org is not None
    db_session.delete(persisted_org)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_unique_constraints(db_session: Session) -> None:
    ctx = _seed_core_tenant(db_session)
    org: Organization = ctx["org"]  # type: ignore[assignment]
    facility: Facility = ctx["facility"]  # type: ignore[assignment]

    dup_user = User(email="ops@acme.example", full_name="Duplicate User")
    db_session.add(dup_user)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    db_session.add(Equipment(organization_id=org.id, facility_id=facility.id, name="Press A"))
    db_session.flush()
    db_session.add(Equipment(organization_id=org.id, facility_id=facility.id, name="Press A"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Duplicate sequence_index rejected even when production_order_id is NULL
    now = datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc)
    run = ScheduleRun(organization_id=org.id, facility_id=facility.id, name="Seq Check")
    db_session.add(run)
    db_session.flush()
    db_session.add(
        ScheduleSlot(
            schedule_run_id=run.id,
            production_order_id=None,
            strategy_key="earliest",
            sequence_index=0,
            starts_at=now,
            ends_at=now + timedelta(hours=1),
        )
    )
    db_session.flush()
    db_session.add(
        ScheduleSlot(
            schedule_run_id=run.id,
            production_order_id=None,
            strategy_key="earliest",
            sequence_index=0,
            starts_at=now + timedelta(hours=1),
            ends_at=now + timedelta(hours=2),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize(
    "factory_fn",
    [
        lambda org_id, fac_id, ds_id, run_id: EnergyRecord(
            organization_id=org_id,
            facility_id=fac_id,
            dataset_id=ds_id,
            row_index=1,
            recorded_at=datetime.now(timezone.utc),
            energy_kwh=Decimal("-1"),
        ),
        lambda org_id, fac_id, ds_id, run_id: ProductionOrder(
            organization_id=org_id,
            facility_id=fac_id,
            order_code="PO-BAD",
            name="Invalid Priority",
            priority="extreme",
        ),
        lambda org_id, fac_id, ds_id, run_id: ElectricityTariff(
            organization_id=org_id,
            facility_id=fac_id,
            name="Bad TOU",
            base_rate_per_kwh=Decimal("0.1"),
            tou_peak_end_hour=24,
            effective_from=date(2026, 1, 1),
        ),
        lambda org_id, fac_id, ds_id, run_id: BusinessImpactComparison(
            organization_id=org_id,
            schedule_run_id=run_id,
            baseline_label="Base",
            recommended_label="Rec",
            is_realized_actual=True,
        ),
        lambda org_id, fac_id, ds_id, run_id: BackupEnergyLog(
            organization_id=org_id,
            facility_id=fac_id,
            started_at=datetime.now(timezone.utc),
            energy_kwh=Decimal("5"),
            cost_origin="guessed_randomly",
        ),
        lambda org_id, fac_id, ds_id, run_id: ForecastRun(
            organization_id=org_id,
            facility_id=fac_id,
            dataset_id=ds_id,
            interval_granularity="yearly",
            horizon_steps=3,
        ),
        lambda org_id, fac_id, ds_id, run_id: ScheduleSlot(
            schedule_run_id=run_id,
            strategy_key="earliest",
            sequence_index=0,
            starts_at=datetime.now(timezone.utc),
            ends_at=datetime.now(timezone.utc) + timedelta(hours=1),
            tariff_band="SuperPeak",
        ),
    ],
)
def test_check_constraints_reject_invalid_values(db_session: Session, factory_fn) -> None:
    ctx = _seed_core_tenant(db_session)
    org: Organization = ctx["org"]  # type: ignore[assignment]
    facility: Facility = ctx["facility"]  # type: ignore[assignment]
    ds = Dataset(organization_id=org.id, facility_id=facility.id, name="DS", record_count=0)
    db_session.add(ds)
    db_session.flush()
    run = ScheduleRun(organization_id=org.id, facility_id=facility.id, name="Run")
    db_session.add(run)
    db_session.flush()

    bad = factory_fn(org.id, facility.id, ds.id, run.id)
    db_session.add(bad)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_organization_ownership_separation(db_session: Session) -> None:
    a = _seed_core_tenant(db_session, slug="org-a", email="a@example.com", facility_code="A-01")
    b = _seed_core_tenant(db_session, slug="org-b", email="b@example.com", facility_code="B-01")
    org_a: Organization = a["org"]  # type: ignore[assignment]
    org_b: Organization = b["org"]  # type: ignore[assignment]
    fac_a: Facility = a["facility"]  # type: ignore[assignment]
    fac_b: Facility = b["facility"]  # type: ignore[assignment]

    db_session.add_all(
        [
            Dataset(organization_id=org_a.id, facility_id=fac_a.id, name="A Data"),
            Dataset(organization_id=org_b.id, facility_id=fac_b.id, name="B Data"),
        ]
    )
    db_session.commit()

    org_a_datasets = db_session.scalars(
        select(Dataset).where(Dataset.organization_id == org_a.id)
    ).all()
    assert [d.name for d in org_a_datasets] == ["A Data"]
