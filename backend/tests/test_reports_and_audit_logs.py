"""Automated mocked-session tests for Phase 4.3.7 Reports, Audit Logs & Export APIs.

Uses dependency-overridden in-memory fake sessions (zero live database connections
and zero external services).
"""

from __future__ import annotations

from collections.abc import Iterator
import copy
import csv
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import create_app
from app.models.analytics import (
    AnomalyEvent,
    AnomalyRun,
    EnergyAnalyticsSnapshot,
    ForecastPoint,
    ForecastRun,
)
from app.models.disruption import BackupEnergyLog, GridDisruptionEvent
from app.models.energy import Dataset
from app.models.identity import (
    Facility,
    Organization,
    OrganizationMembership,
    Permission,
    Role,
    RolePermission,
    User,
)
from app.models.production import DowntimeRecord
from app.models.reporting import AuditLog, Report
from app.models.scheduling import (
    BusinessImpactComparison,
    ScheduleAlternative,
    ScheduleRun,
)
from app.services.auth_service import OPERATIONS_MANAGER_PERMISSION_CATALOG
from app.services.report_service import (
    MAX_EXPORT_BYTES,
    MAX_EXPORT_ROWS,
    build_report_storage_path,
    build_safe_export_filename,
    resolve_stored_export_path,
)

TEST_JWT_SECRET = "test_only_reports_audit_secret_key_0123456789abcdef0123456789abcdef"


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


class Phase437FakeSession:
    """In-memory SQLAlchemy Session double supporting Phase 4.3.7 report & audit workflows."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.roles: list[Role] = []
        self.permissions: list[Permission] = []
        self.role_permissions: list[RolePermission] = []
        self.organizations: list[Organization] = []
        self.facilities: list[Facility] = []
        self.memberships: list[OrganizationMembership] = []
        self.datasets: list[Dataset] = []
        self.energy_analytics_snapshots: list[EnergyAnalyticsSnapshot] = []
        self.forecast_runs: list[ForecastRun] = []
        self.forecast_points: list[ForecastPoint] = []
        self.anomaly_runs: list[AnomalyRun] = []
        self.anomaly_events: list[AnomalyEvent] = []
        self.schedule_runs: list[ScheduleRun] = []
        self.schedule_alternatives: list[ScheduleAlternative] = []
        self.business_impact_comparisons: list[BusinessImpactComparison] = []
        self.grid_disruption_events: list[GridDisruptionEvent] = []
        self.backup_energy_logs: list[BackupEnergyLog] = []
        self.downtime_records: list[DowntimeRecord] = []
        self.reports: list[Report] = []
        self.audit_logs: list[AuditLog] = []

        self._staged_new: list[Any] = []
        self._snapshot: dict[str, list[Any]] | None = None
        self.fail_on_commit: Exception | None = None
        self.fail_on_flush: Exception | None = None
        self.commit_count: int = 0
        self.rollback_count: int = 0

    def _bucket_names(self) -> tuple[str, ...]:
        return (
            "users",
            "roles",
            "permissions",
            "role_permissions",
            "organizations",
            "facilities",
            "memberships",
            "datasets",
            "energy_analytics_snapshots",
            "forecast_runs",
            "forecast_points",
            "anomaly_runs",
            "anomaly_events",
            "schedule_runs",
            "schedule_alternatives",
            "business_impact_comparisons",
            "grid_disruption_events",
            "backup_energy_logs",
            "downtime_records",
            "reports",
            "audit_logs",
        )

    def _bucket_for_obj(self, obj: Any) -> list[Any] | None:
        mapping = {
            User: self.users,
            Role: self.roles,
            Permission: self.permissions,
            RolePermission: self.role_permissions,
            Organization: self.organizations,
            Facility: self.facilities,
            OrganizationMembership: self.memberships,
            Dataset: self.datasets,
            EnergyAnalyticsSnapshot: self.energy_analytics_snapshots,
            ForecastRun: self.forecast_runs,
            ForecastPoint: self.forecast_points,
            AnomalyRun: self.anomaly_runs,
            AnomalyEvent: self.anomaly_events,
            ScheduleRun: self.schedule_runs,
            ScheduleAlternative: self.schedule_alternatives,
            BusinessImpactComparison: self.business_impact_comparisons,
            GridDisruptionEvent: self.grid_disruption_events,
            BackupEnergyLog: self.backup_energy_logs,
            DowntimeRecord: self.downtime_records,
            Report: self.reports,
            AuditLog: self.audit_logs,
        }
        return mapping.get(type(obj))

    def _bucket_by_table(self, table_name: str) -> list[Any]:
        mapping = {
            "users": self.users,
            "roles": self.roles,
            "permissions": self.permissions,
            "role_permissions": self.role_permissions,
            "organizations": self.organizations,
            "facilities": self.facilities,
            "organization_memberships": self.memberships,
            "datasets": self.datasets,
            "energy_analytics_snapshots": self.energy_analytics_snapshots,
            "forecast_runs": self.forecast_runs,
            "forecast_points": self.forecast_points,
            "anomaly_runs": self.anomaly_runs,
            "anomaly_events": self.anomaly_events,
            "schedule_runs": self.schedule_runs,
            "schedule_alternatives": self.schedule_alternatives,
            "business_impact_comparisons": self.business_impact_comparisons,
            "grid_disruption_events": self.grid_disruption_events,
            "backup_energy_logs": self.backup_energy_logs,
            "downtime_records": self.downtime_records,
            "reports": self.reports,
            "audit_logs": self.audit_logs,
        }
        return list(mapping.get(table_name, []))

    def _ensure_snapshot(self) -> None:
        if self._snapshot is None:
            self._snapshot = {name: copy.deepcopy(getattr(self, name)) for name in self._bucket_names()}

    def _init_defaults(self, obj: Any) -> None:
        now = datetime.now(timezone.utc)
        if getattr(obj, "id", None) is None:
            obj.id = str(uuid.uuid4())
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now

    def add(self, obj: Any) -> None:
        self._ensure_snapshot()
        self._init_defaults(obj)
        bucket = self._bucket_for_obj(obj)
        if bucket is not None and obj not in bucket:
            bucket.append(obj)
            self._staged_new.append(obj)

    def add_all(self, objs: list[Any]) -> None:
        for obj in objs:
            self.add(obj)

    def flush(self) -> None:
        if self.fail_on_flush is not None:
            err = self.fail_on_flush
            self.fail_on_flush = None
            raise err
        for obj in list(self._staged_new):
            self._init_defaults(obj)

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            err = self.fail_on_commit
            self.fail_on_commit = None
            raise err
        self.flush()
        self._staged_new.clear()
        self._snapshot = None
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        if self._snapshot is not None:
            for name, saved in self._snapshot.items():
                setattr(self, name, saved)
        self._staged_new.clear()
        self._snapshot = None

    def close(self) -> None:
        pass

    def _extract_value(self, expr: Any) -> Any:
        return getattr(expr, "value", expr)

    def _matches_criterion(self, row: Any, table_name: str, criterion: Any) -> bool:
        left = getattr(criterion, "left", None)
        right = getattr(criterion, "right", None)
        op = getattr(criterion, "operator", None)
        if left is None:
            return True
        left_table = getattr(getattr(left, "table", None), "name", None)
        if left_table is not None and left_table != table_name:
            return True
        key = getattr(left, "key", None)
        if not key or not hasattr(row, key):
            return True
        actual = getattr(row, key)
        op_name = getattr(op, "__name__", "")
        val = self._extract_value(right)
        if op_name == "is_":
            if val is None:
                return actual is None
            return actual is val
        if op_name == "is_not":
            if val is None:
                return actual is not None
            return actual is not val
        if op_name == "eq":
            return actual == val
        if op_name == "ne":
            return actual != val
        if op_name == "ge":
            return actual is not None and val is not None and actual >= val
        if op_name == "le":
            return actual is not None and val is not None and actual <= val
        if op_name == "gt":
            return actual is not None and val is not None and actual > val
        if op_name == "lt":
            return actual is not None and val is not None and actual < val
        if op_name == "in_op":
            return actual in (val or ())
        return True

    def _primary_table(self, stmt: Any) -> str:
        froms = stmt.get_final_froms()
        if not froms:
            return ""
        first = froms[0]
        if hasattr(first, "name"):
            return first.name
        left = getattr(first, "left", None)
        return getattr(left, "name", "")

    def _filter_rows(self, table_name: str, stmt: Any) -> list[Any]:
        rows = self._bucket_by_table(table_name)
        for criterion in getattr(stmt, "_where_criteria", ()):
            rows = [r for r in rows if self._matches_criterion(r, table_name, criterion)]
        return rows

    def _apply_offset_limit(self, stmt: Any, rows: list[Any]) -> list[Any]:
        offset = getattr(stmt, "_offset_clause", None)
        limit = getattr(stmt, "_limit_clause", None)
        start = getattr(offset, "value", None) or 0
        end = start + limit.value if getattr(limit, "value", None) is not None else None
        return rows[start:end]

    def scalar(self, stmt: Any) -> Any:
        text = str(stmt).lower()
        table = self._primary_table(stmt)
        rows = self._filter_rows(table, stmt)
        if "count(" in text:
            return len(rows)
        if table == "energy_analytics_snapshots":
            rows.sort(key=lambda r: (r.computed_at, r.id), reverse=True)
        elif table in ("forecast_runs", "anomaly_runs", "schedule_runs"):
            rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        elif table == "reports":
            rows.sort(key=lambda r: (r.generated_at, r.id), reverse=True)
        elif table == "audit_logs":
            rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return rows[0] if rows else None

    def scalars(self, stmt: Any) -> _FakeResult:
        text = str(stmt).lower()
        table = self._primary_table(stmt)
        if "permissions.code" in text and "role_permissions" in text:
            role_id = None
            for c in getattr(stmt, "_where_criteria", ()):
                left = getattr(c, "left", None)
                if getattr(left, "key", None) == "role_id":
                    role_id = self._extract_value(getattr(c, "right", None))
            perm_map = {p.id: p.code for p in self.permissions}
            return _FakeResult(
                [
                    perm_map[rp.permission_id]
                    for rp in self.role_permissions
                    if rp.role_id == role_id and rp.permission_id in perm_map
                ]
            )
        rows = self._filter_rows(table, stmt)
        if table == "reports":
            rows.sort(key=lambda r: (r.generated_at, r.id), reverse=True)
        elif table == "audit_logs":
            rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        elif table == "forecast_points":
            rows.sort(key=lambda p: p.step_index)
        elif table == "anomaly_events":
            rows.sort(key=lambda e: (e.detected_at, e.id))
        elif table == "schedule_alternatives":
            rows.sort(key=lambda a: (not a.is_recommended, a.strategy_key))
        elif table == "business_impact_comparisons":
            rows.sort(key=lambda c: c.created_at, reverse=True)
        return _FakeResult(self._apply_offset_limit(stmt, rows))

    def execute(self, stmt: Any) -> _FakeResult:
        text = str(stmt).lower()
        if "organization_memberships" in text and "organizations" in text and "roles" in text:
            org_id = user_id = None
            for c in getattr(stmt, "_where_criteria", ()):
                left = getattr(c, "left", None)
                t_name = getattr(getattr(left, "table", None), "name", None)
                k = getattr(left, "key", None)
                if t_name == "organization_memberships" and k == "organization_id":
                    org_id = self._extract_value(getattr(c, "right", None))
                elif t_name == "organization_memberships" and k == "user_id":
                    user_id = self._extract_value(getattr(c, "right", None))
            org_map = {o.id: o for o in self.organizations}
            role_map = {r.id: r for r in self.roles}
            rows = []
            for m in self.memberships:
                if m.organization_id == org_id and m.user_id == user_id and m.status == "active":
                    org = org_map.get(m.organization_id)
                    role = role_map.get(m.role_id)
                    if org and org.is_active and org.archived_at is None and role and role.scope == "organization":
                        rows.append((m, org, role))
            return _FakeResult(rows)
        return _FakeResult([])


def _build_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "app_env", "testing")
    monkeypatch.setattr(settings, "app_debug", True)
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    db = Phase437FakeSession()
    now = datetime.now(timezone.utc)

    # Seed permissions from existing catalog.
    perm_by_code: dict[str, Permission] = {}
    for code, domain, desc in OPERATIONS_MANAGER_PERMISSION_CATALOG:
        p = Permission(id=str(uuid.uuid4()), code=code, domain=domain, description=desc, created_at=now, updated_at=now)
        db.permissions.append(p)
        perm_by_code[code] = p

    ops_role = Role(
        id=str(uuid.uuid4()),
        code="operations_manager",
        name="Operations Manager",
        scope="organization",
        is_system=True,
        created_at=now,
        updated_at=now,
    )
    viewer_role = Role(
        id=str(uuid.uuid4()),
        code="reports_viewer",
        name="Reports Viewer",
        scope="organization",
        is_system=False,
        created_at=now,
        updated_at=now,
    )
    no_access_role = Role(
        id=str(uuid.uuid4()),
        code="no_reporting_access",
        name="No Reporting Access",
        scope="organization",
        is_system=False,
        created_at=now,
        updated_at=now,
    )
    db.roles.extend([ops_role, viewer_role, no_access_role])

    for p in perm_by_code.values():
        db.role_permissions.append(RolePermission(id=str(uuid.uuid4()), role_id=ops_role.id, permission_id=p.id))
    for code in ("reports:read", "audit:read"):
        db.role_permissions.append(
            RolePermission(id=str(uuid.uuid4()), role_id=viewer_role.id, permission_id=perm_by_code[code].id)
        )

    org_a = Organization(id=str(uuid.uuid4()), name="Alpha Plant Corp", slug="alpha-plant", is_active=True, created_at=now, updated_at=now)
    org_b = Organization(id=str(uuid.uuid4()), name="Beta Steel Ltd", slug="beta-steel", is_active=True, created_at=now, updated_at=now)
    db.organizations.extend([org_a, org_b])

    fac_a1 = Facility(id=str(uuid.uuid4()), organization_id=org_a.id, name="Alpha Main", code="AM1", is_active=True, created_at=now, updated_at=now)
    fac_a2 = Facility(id=str(uuid.uuid4()), organization_id=org_a.id, name="Alpha Annex", code="AA2", is_active=True, created_at=now, updated_at=now)
    fac_b1 = Facility(id=str(uuid.uuid4()), organization_id=org_b.id, name="Beta Main", code="BM1", is_active=True, created_at=now, updated_at=now)
    db.facilities.extend([fac_a1, fac_a2, fac_b1])

    manager_a = User(id=str(uuid.uuid4()), email="manager@alpha.test", full_name="Alice Manager", is_active=True, created_at=now, updated_at=now)
    viewer_a = User(id=str(uuid.uuid4()), email="viewer@alpha.test", full_name="Bob Viewer", is_active=True, created_at=now, updated_at=now)
    restricted_a = User(id=str(uuid.uuid4()), email="restricted@alpha.test", full_name="Carol Restricted", is_active=True, created_at=now, updated_at=now)
    manager_b = User(id=str(uuid.uuid4()), email="manager@beta.test", full_name="Dave Beta", is_active=True, created_at=now, updated_at=now)
    db.users.extend([manager_a, viewer_a, restricted_a, manager_b])

    db.memberships.extend(
        [
            OrganizationMembership(id=str(uuid.uuid4()), organization_id=org_a.id, user_id=manager_a.id, role_id=ops_role.id, status="active", is_default=True),
            OrganizationMembership(id=str(uuid.uuid4()), organization_id=org_a.id, user_id=viewer_a.id, role_id=viewer_role.id, status="active", is_default=True),
            OrganizationMembership(id=str(uuid.uuid4()), organization_id=org_a.id, user_id=restricted_a.id, role_id=no_access_role.id, status="active", is_default=True),
            OrganizationMembership(id=str(uuid.uuid4()), organization_id=org_b.id, user_id=manager_b.id, role_id=ops_role.id, status="active", is_default=True),
        ]
    )

    ds_a1 = Dataset(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="Alpha Q4 Meter CSV",
        source_filename="alpha_q4.csv",
        category="combined",
        review_status="ready_for_analysis",
        energy_unit="kWh",
        record_count=100,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    ds_a2 = Dataset(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a2.id,
        name="Alpha Annex CSV",
        source_filename="annex.csv",
        category="energy",
        review_status="ready_for_analysis",
        energy_unit="kWh",
        record_count=50,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    ds_b1 = Dataset(
        id=str(uuid.uuid4()),
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        name="Beta Private CSV",
        source_filename="beta.csv",
        category="energy",
        review_status="ready_for_analysis",
        energy_unit="kWh",
        record_count=40,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.datasets.extend([ds_a1, ds_a2, ds_b1])

    app = create_app()

    def _override_db() -> Iterator[Phase437FakeSession]:
        yield db

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    return {
        "client": client,
        "db": db,
        "org_a": org_a,
        "org_b": org_b,
        "fac_a1": fac_a1,
        "fac_a2": fac_a2,
        "fac_b1": fac_b1,
        "ds_a1": ds_a1,
        "ds_a2": ds_a2,
        "ds_b1": ds_b1,
        "manager_a": manager_a,
        "viewer_a": viewer_a,
        "restricted_a": restricted_a,
        "manager_b": manager_b,
        "hdr_manager_a": {"Authorization": f"Bearer {create_access_token(manager_a.id)}"},
        "hdr_viewer_a": {"Authorization": f"Bearer {create_access_token(viewer_a.id)}"},
        "hdr_restricted_a": {"Authorization": f"Bearer {create_access_token(restricted_a.id)}"},
        "hdr_manager_b": {"Authorization": f"Bearer {create_access_token(manager_b.id)}"},
        "now": now,
    }


def test_report_crud_persisted_assembly_and_archive(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1, ds_a1 = env["org_a"], env["fac_a1"], env["ds_a1"]
    hdr = env["hdr_manager_a"]
    now = env["now"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    # Unavailable persisted data stays explicit None (never coerced to 0).
    r_empty = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "title": "Energy Report Without Snapshot",
            "category": "energy",
            "format": "summary_json",
        },
    )
    assert r_empty.status_code == 201
    empty_data = r_empty.json()
    assert "storage_ref" not in empty_data
    assert empty_data["has_stored_export"] is False
    assert empty_data["summary_payload_json"]["availability"] == "unavailable"
    assert empty_data["summary_payload_json"]["metrics"]["total_energy_kwh"] is None
    assert empty_data["summary_payload_json"]["metrics"]["total_energy_cost"] is None

    # Add a real persisted EnergyAnalyticsSnapshot and verify assembled values match verbatim.
    snap = EnergyAnalyticsSnapshot(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        snapshot_key="q4_summary",
        total_energy_kwh=Decimal("1520.5000"),
        average_energy_kwh=Decimal("152.0500"),
        peak_demand_kw=Decimal("88.2500"),
        total_energy_cost=None,
        computed_at=now,
        created_at=now,
        updated_at=now,
    )
    db.energy_analytics_snapshots.append(snap)

    r_create = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "title": "Q4 Energy Summary",
            "category": "energy",
            "format": "csv",
            "period_start": (now - timedelta(days=30)).isoformat(),
            "period_end": (now + timedelta(days=1)).isoformat(),
        },
    )
    assert r_create.status_code == 201
    created = r_create.json()
    assert created["summary_payload_json"]["availability"] == "available"
    assert created["summary_payload_json"]["metrics"]["total_energy_kwh"] == "1520.5000"
    assert created["summary_payload_json"]["metrics"]["total_energy_cost"] is None

    # List, detail, and update.
    r_list = client.get(base, headers=hdr, params={"category": "energy", "format": "csv"})
    assert r_list.status_code == 200
    assert r_list.json()["meta"]["total"] == 1
    report_id = created["id"]

    r_detail = client.get(f"{base}/{report_id}", headers=hdr)
    assert r_detail.status_code == 200
    assert r_detail.json()["title"] == "Q4 Energy Summary"

    r_patch = client.patch(f"{base}/{report_id}", headers=hdr, json={"title": "Q4 Energy Final"})
    assert r_patch.status_code == 200
    assert r_patch.json()["title"] == "Q4 Energy Final"

    # Reject invalid period window against existing period_start.
    r_bad_win = client.patch(
        f"{base}/{report_id}",
        headers=hdr,
        json={"period_end": (now - timedelta(days=45)).isoformat()},
    )
    assert r_bad_win.status_code == 400
    assert r_bad_win.json()["error"]["code"] == "INVALID_DATE_RANGE"

    # Soft-archive prevents further mutations and double archiving.
    r_arch = client.post(f"{base}/{report_id}/archive", headers=hdr)
    assert r_arch.status_code == 200
    assert r_arch.json()["archived_at"] is not None

    r_arch_again = client.post(f"{base}/{report_id}/archive", headers=hdr)
    assert r_arch_again.status_code == 409
    assert r_arch_again.json()["error"]["code"] == "REPORT_ALREADY_ARCHIVED"

    r_patch_arch = client.patch(f"{base}/{report_id}", headers=hdr, json={"title": "Blocked"})
    assert r_patch_arch.status_code == 409
    assert r_patch_arch.json()["error"]["code"] == "REPORT_ARCHIVED"

    actions = [a.action for a in db.audit_logs if a.entity_id == report_id]
    assert "report.created" in actions
    assert "report.updated" in actions
    assert "report.archived" in actions


def test_report_filtering_pagination_and_disruption_assembly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1, ds_a1 = env["org_a"], env["fac_a1"], env["ds_a1"]
    hdr = env["hdr_manager_a"]
    now = env["now"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    db.grid_disruption_events.append(
        GridDisruptionEvent(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            event_type="load_shedding",
            severity="high",
            title="Evening Feeder Outage",
            started_at=now - timedelta(hours=3),
            duration_minutes=Decimal("90.00"),
            data_origin="manual_entry",
            created_at=now,
            updated_at=now,
        )
    )
    db.backup_energy_logs.append(
        BackupEnergyLog(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            started_at=now - timedelta(hours=3),
            energy_kwh=Decimal("120.5000"),
            total_cost=None,
            cost_origin="missing",
            data_origin="manual_entry",
            created_at=now,
            updated_at=now,
        )
    )
    db.downtime_records.append(
        DowntimeRecord(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            interruption_type="load_shedding",
            started_at=now - timedelta(hours=3),
            duration_minutes=Decimal("60.00"),
            lost_production_units=Decimal("45.0000"),
            data_origin="manual_entry",
            created_at=now,
            updated_at=now,
        )
    )

    r_disrupt = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "title": "Disruption Impact Summary",
            "category": "disruption_impact",
        },
    )
    assert r_disrupt.status_code == 201
    metrics = r_disrupt.json()["summary_payload_json"]["metrics"]
    assert metrics["disruption_event_count"] == 1
    assert metrics["total_disruption_minutes"] == "90.00"
    assert metrics["total_backup_energy_kwh"] == "120.5000"
    assert metrics["total_backup_cost"] is None
    assert metrics["total_lost_production_units"] == "45.0000"

    # Create additional report for pagination test.
    client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "Forecast Placeholder",
            "category": "forecast",
            "assemble_from_persisted": False,
        },
    )

    r_page = client.get(base, headers=hdr, params={"page": 1, "page_size": 1})
    assert r_page.status_code == 200
    assert r_page.json()["meta"]["total"] == 2
    assert r_page.json()["meta"]["total_pages"] == 2
    assert len(r_page.json()["items"]) == 1

    r_invalid_range = client.get(
        base,
        headers=hdr,
        params={
            "start_at": now.isoformat(),
            "end_at": (now - timedelta(days=2)).isoformat(),
        },
    )
    assert r_invalid_range.status_code == 400
    assert r_invalid_range.json()["error"]["code"] == "INVALID_DATE_RANGE"


def test_cross_tenant_isolation_and_forbidden_client_fields(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, org_b = env["org_a"], env["org_b"]
    fac_a1, fac_a2, fac_b1 = env["fac_a1"], env["fac_a2"], env["fac_b1"]
    ds_a2, ds_b1 = env["ds_a2"], env["ds_b1"]
    hdr_a, hdr_b = env["hdr_manager_a"], env["hdr_manager_b"]
    base_a = f"/api/v1/organizations/{org_a.id}/reports"
    base_b = f"/api/v1/organizations/{org_b.id}/reports"

    # Reject injected protected fields.
    r_inject = client.post(
        base_a,
        headers=hdr_a,
        json={
            "facility_id": fac_a1.id,
            "title": "Injected Storage Ref",
            "category": "energy",
            "storage_ref": "../../etc/passwd",
        },
    )
    assert r_inject.status_code == 422

    # Reject cross-tenant facility and dataset references.
    assert client.post(
        base_a,
        headers=hdr_a,
        json={"facility_id": fac_b1.id, "title": "Cross Fac", "category": "energy"},
    ).status_code == 404

    assert client.post(
        base_a,
        headers=hdr_a,
        json={"facility_id": fac_a1.id, "dataset_id": ds_b1.id, "title": "Cross DS", "category": "energy"},
    ).status_code == 404

    # Reject cross-facility dataset mismatch inside same organization.
    r_mismatch = client.post(
        base_a,
        headers=hdr_a,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a2.id, "title": "Mismatch DS", "category": "energy"},
    )
    assert r_mismatch.status_code == 400
    assert r_mismatch.json()["error"]["code"] == "DATASET_FACILITY_MISMATCH"

    # Reject cross-tenant schedule run reference.
    run_b = ScheduleRun(
        id=str(uuid.uuid4()),
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        name="Beta Secret Run",
        mode="single_order",
        status="completed",
    )
    db.schedule_runs.append(run_b)
    assert client.post(
        base_a,
        headers=hdr_a,
        json={"facility_id": fac_a1.id, "schedule_run_id": run_b.id, "title": "Cross Run", "category": "production"},
    ).status_code == 404

    # Report created in Org A cannot be read, exported, updated, or archived by Org B.
    r_ok = client.post(
        base_a,
        headers=hdr_a,
        json={"facility_id": fac_a1.id, "title": "Alpha Only Report", "category": "energy"},
    )
    assert r_ok.status_code == 201
    report_a_id = r_ok.json()["id"]

    assert client.get(f"{base_b}/{report_a_id}", headers=hdr_b).status_code == 404
    assert client.get(f"{base_b}/{report_a_id}/export", headers=hdr_b).status_code == 404
    assert client.patch(f"{base_b}/{report_a_id}", headers=hdr_b, json={"title": "Hijack"}).status_code == 404
    assert client.post(f"{base_b}/{report_a_id}/archive", headers=hdr_b).status_code == 404
    # Org A manager denied access to Org B prefix completely.
    assert client.get(base_b, headers=hdr_a).status_code == 403


def test_export_safety_filename_formula_neutralization_and_storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1 = env["org_a"], env["fac_a1"]
    hdr = env["hdr_manager_a"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    # Server-generated filename strips traversal chars cleanly.
    safe_name = build_safe_export_filename("energy/../../evil", "ABC-123!@#", "csv")
    assert "/" not in safe_name and "\\" not in safe_name and ".." not in safe_name
    assert safe_name.startswith("powerwise_") and safe_name.endswith(".csv")

    # Path traversal helper blocks invalid UUIDs and relative escapes.
    assert resolve_stored_export_path(str(tmp_path), "reports/../../etc/passwd") is None
    assert resolve_stored_export_path(str(tmp_path), f"reports/{org_a.id}/not-a-uuid.csv") is None
    target_path, rel_ref = build_report_storage_path(str(tmp_path), org_a.id, str(uuid.uuid4()), "csv")
    assert target_path.is_relative_to((tmp_path / "reports").resolve())
    assert rel_ref.startswith("reports/")

    # Formula injection strings are neutralized while plain negative numbers remain numeric.
    r_create = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "../../etc/shadow",
            "category": "energy",
            "format": "csv",
            "summary_payload_json": {
                "availability": "available",
                "metrics": {
                    "formula_attack": "=SUM(1,2)",
                    "cost_delta": "-125.50",
                    "safe_label": "Plant Alpha",
                },
            },
        },
    )
    assert r_create.status_code == 201
    report_id = r_create.json()["id"]

    # Unsupported export format is rejected honestly.
    r_pdf = client.get(f"{base}/{report_id}/export", headers=hdr, params={"export_format": "pdf_snapshot"})
    assert r_pdf.status_code == 400
    assert r_pdf.json()["error"]["code"] == "UNSUPPORTED_EXPORT_FORMAT"

    # CSV download succeeds with safe headers and neutralized formula.
    r_csv = client.get(f"{base}/{report_id}/export", headers=hdr, params={"export_format": "csv"})
    assert r_csv.status_code == 200
    assert r_csv.headers["x-content-type-options"] == "nosniff"
    assert r_csv.headers["cache-control"] == "no-store"
    cd = r_csv.headers["content-disposition"]
    assert "attachment;" in cd and ".." not in cd and "shadow" not in cd

    parsed_rows = list(csv.DictReader(io.StringIO(r_csv.text)))
    by_metric = {row["metric"]: row["value"] for row in parsed_rows}
    assert by_metric["formula_attack"] == "'=SUM(1,2)"
    assert by_metric["cost_delta"] == "-125.50"
    assert by_metric["safe_label"] == "Plant Alpha"

    # JSON export preserves structured metadata and labels client-supplied provenance honestly.
    r_json = client.get(f"{base}/{report_id}/export", headers=hdr, params={"export_format": "json"})
    assert r_json.status_code == 200
    doc = json.loads(r_json.text)
    assert doc["data_origin"] == "client_supplied_metadata"
    assert doc["summary"]["provenance"] == "user_provided"
    assert doc["summary"]["metrics"]["cost_delta"] == "-125.50"

    # Generate and persist snapshot atomically.
    r_store = client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "csv"})
    assert r_store.status_code == 200
    meta = r_store.json()
    assert meta["report"]["has_stored_export"] is True
    assert meta["report"]["stored_export_format"] == "csv"
    assert "storage_ref" not in meta["report"]
    assert meta["size_bytes"] > 0

    stored_audit = [a for a in db.audit_logs if a.action == "report.export_stored" and a.entity_id == report_id]
    assert len(stored_audit) == 1

    # Stored export is served safely without exposing OS paths.
    r_stored_dl = client.get(f"{base}/{report_id}/export", headers=hdr)
    assert r_stored_dl.status_code == 200
    assert r_stored_dl.text == r_csv.text


def test_export_size_limits_and_failure_rollback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1, ds_a1 = env["org_a"], env["fac_a1"], env["ds_a1"]
    hdr = env["hdr_manager_a"]
    now = env["now"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    # Exceed byte limit on JSON export -> 413 EXPORT_TOO_LARGE and no false audit event.
    huge_payload = {"availability": "available", "metrics": {"blob": "x" * (MAX_EXPORT_BYTES + 1024)}}
    r_big = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "Oversized Report",
            "category": "energy",
            "format": "summary_json",
            "summary_payload_json": huge_payload,
        },
    )
    assert r_big.status_code == 201
    big_id = r_big.json()["id"]

    exported_before = len([a for a in db.audit_logs if a.action == "report.exported"])
    r_too_big = client.get(f"{base}/{big_id}/export", headers=hdr)
    assert r_too_big.status_code == 413
    assert r_too_big.json()["error"]["code"] == "EXPORT_TOO_LARGE"
    assert len([a for a in db.audit_logs if a.action == "report.exported"]) == exported_before

    # Exceed row limit on forecast CSV export -> 413 EXPORT_TOO_LARGE.
    fr = ForecastRun(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        method_name="holt_linear",
        result_origin="statistical_engine",
        status="completed",
        target_metric="energy_kwh",
        interval_granularity="hourly",
        horizon_steps=MAX_EXPORT_ROWS + 1,
        created_at=now,
        updated_at=now,
    )
    db.forecast_runs.append(fr)
    for idx in range(MAX_EXPORT_ROWS + 1):
        db.forecast_points.append(
            ForecastPoint(
                id=str(uuid.uuid4()),
                forecast_run_id=fr.id,
                step_index=idx,
                target_timestamp=now + timedelta(hours=idx),
                predicted_value=Decimal("10.0"),
                is_peak_risk=False,
                created_at=now,
                updated_at=now,
            )
        )

    r_fc_rep = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "title": "Huge Forecast Report",
            "category": "forecast",
            "format": "csv",
        },
    )
    assert r_fc_rep.status_code == 201
    r_fc_exp = client.get(f"{base}/{r_fc_rep.json()['id']}/export", headers=hdr)
    assert r_fc_exp.status_code == 413
    assert r_fc_exp.json()["error"]["code"] == "EXPORT_TOO_LARGE"

    # Simulated commit failure during generate-export rolls back DB and deletes stored file.
    r_small = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "Small Report Rollback",
            "category": "energy",
            "format": "csv",
            "summary_payload_json": {"availability": "available", "metrics": {"total_energy_kwh": "100"}},
        },
    )
    assert r_small.status_code == 201
    small_id = r_small.json()["id"]
    rollbacks_before = db.rollback_count
    db.fail_on_commit = IntegrityError("UPDATE reports", {}, Exception("simulated failure"))

    r_fail = client.post(f"{base}/{small_id}/generate-export", headers=hdr)
    assert r_fail.status_code >= 400
    assert db.rollback_count == rollbacks_before + 1
    stored_target, _ = build_report_storage_path(str(tmp_path), org_a.id, small_id, "csv")
    assert not stored_target.exists()
    stored_report = next(r for r in db.reports if r.id == small_id)
    assert stored_report.storage_ref is None
    assert not [a for a in db.audit_logs if a.action == "report.export_stored" and a.entity_id == small_id]


def test_audit_log_filtering_immutability_and_redaction(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, org_b = env["org_a"], env["org_b"]
    fac_a1, fac_b1 = env["fac_a1"], env["fac_b1"]
    manager_a = env["manager_a"]
    hdr_a, hdr_b = env["hdr_manager_a"], env["hdr_manager_b"]
    now = env["now"]
    base_a = f"/api/v1/organizations/{org_a.id}/audit-logs"

    secret_entry = AuditLog(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        actor_user_id=manager_a.id,
        action="auth.debug_test",
        entity_type="user",
        entity_id=manager_a.id,
        summary="Authorization: Bearer super_secret_token_value password=hunter2",
        changes_json={
            "password_hash": "$2b$12$secret",
            "nested": {"jwt_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload123.sig456"},
            "safe_field": "kept_value",
            "items": [{"api_key": "sk-live-999999", "label": "ok"}],
        },
        created_at=now - timedelta(minutes=10),
        updated_at=now - timedelta(minutes=10),
    )
    system_entry = AuditLog(
        id=str(uuid.uuid4()),
        organization_id=None,
        facility_id=None,
        actor_user_id=None,
        action="auth.login_failed",
        entity_type="user",
        summary="Pre-auth system event",
        created_at=now - timedelta(minutes=5),
        updated_at=now - timedelta(minutes=5),
    )
    org_b_entry = AuditLog(
        id=str(uuid.uuid4()),
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        actor_user_id=None,
        action="facility.created",
        entity_type="facility",
        summary="Org B confidential event",
        created_at=now - timedelta(minutes=2),
        updated_at=now - timedelta(minutes=2),
    )
    db.audit_logs.extend([secret_entry, system_entry, org_b_entry])

    count_before_reads = len(db.audit_logs)

    # Org A sees only Org A rows (excludes NULL system_entry and org_b_entry).
    r_list = client.get(
        base_a,
        headers=hdr_a,
        params={
            "action": "auth.debug_test",
            "entity_type": "user",
            "actor_user_id": manager_a.id,
            "facility_id": fac_a1.id,
        },
    )
    assert r_list.status_code == 200
    data = r_list.json()
    assert data["meta"]["total"] == 1
    item = data["items"][0]
    assert item["id"] == secret_entry.id
    assert "super_secret_token_value" not in item["summary"]
    assert "hunter2" not in item["summary"]
    assert item["changes_json"]["password_hash"] == "[REDACTED]"
    assert item["changes_json"]["nested"]["jwt_token"] == "[REDACTED]"
    assert item["changes_json"]["items"][0]["api_key"] == "[REDACTED]"
    assert item["changes_json"]["items"][0]["label"] == "ok"
    assert item["changes_json"]["safe_field"] == "kept_value"

    # Detail lookup rejects NULL system log and cross-tenant log with 404.
    assert client.get(f"{base_a}/{system_entry.id}", headers=hdr_a).status_code == 404
    assert client.get(f"{base_a}/{org_b_entry.id}", headers=hdr_a).status_code == 404
    assert client.get(f"{base_a}/{secret_entry.id}", headers=hdr_b).status_code == 403

    r_detail = client.get(f"{base_a}/{secret_entry.id}", headers=hdr_a)
    assert r_detail.status_code == 200
    assert r_detail.json()["changes_json"]["password_hash"] == "[REDACTED]"

    # Audit log reads never emit recursive audit entries.
    assert len(db.audit_logs) == count_before_reads

    # Immutability: no write HTTP methods exist on audit-logs.
    assert client.post(base_a, headers=hdr_a, json={}).status_code == 405
    assert client.patch(f"{base_a}/{secret_entry.id}", headers=hdr_a, json={}).status_code == 405
    assert client.put(f"{base_a}/{secret_entry.id}", headers=hdr_a, json={}).status_code == 405
    assert client.delete(f"{base_a}/{secret_entry.id}", headers=hdr_a).status_code == 405


def test_rbac_and_unauthenticated_access_for_reports_and_audit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    org_a, fac_a1 = env["org_a"], env["fac_a1"]
    hdr_mgr = env["hdr_manager_a"]
    hdr_viewer = env["hdr_viewer_a"]
    hdr_none = env["hdr_restricted_a"]
    rep_base = f"/api/v1/organizations/{org_a.id}/reports"
    aud_base = f"/api/v1/organizations/{org_a.id}/audit-logs"

    # Unauthenticated requests rejected with 401.
    assert client.get(rep_base).status_code == 401
    assert client.post(rep_base, json={}).status_code == 401
    assert client.get(aud_base).status_code == 401

    # Restricted role (no reports/audit permissions) denied with 403.
    assert client.get(rep_base, headers=hdr_none).status_code == 403
    assert client.get(aud_base, headers=hdr_none).status_code == 403

    # Create a report as manager to test viewer permissions.
    r_create = client.post(
        rep_base,
        headers=hdr_mgr,
        json={"facility_id": fac_a1.id, "title": "RBAC Report", "category": "energy"},
    )
    assert r_create.status_code == 201
    report_id = r_create.json()["id"]

    # Viewer holds reports:read + audit:read only: reads succeed, mutations fail with 403.
    assert client.get(rep_base, headers=hdr_viewer).status_code == 200
    assert client.get(f"{rep_base}/{report_id}", headers=hdr_viewer).status_code == 200
    assert client.get(f"{rep_base}/{report_id}/export", headers=hdr_viewer).status_code == 200
    assert client.get(aud_base, headers=hdr_viewer).status_code == 200

    assert client.post(rep_base, headers=hdr_viewer, json={"facility_id": fac_a1.id, "title": "No", "category": "energy"}).status_code == 403
    assert client.patch(f"{rep_base}/{report_id}", headers=hdr_viewer, json={"title": "No"}).status_code == 403
    assert client.post(f"{rep_base}/{report_id}/archive", headers=hdr_viewer).status_code == 403
    assert client.post(f"{rep_base}/{report_id}/generate-export", headers=hdr_viewer).status_code == 403


def test_export_same_format_overwrite_commit_failure_restores_previous_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1 = env["org_a"], env["fac_a1"]
    hdr = env["hdr_manager_a"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    r_create = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "Overwrite Restore Report",
            "category": "energy",
            "format": "csv",
            "summary_payload_json": {"availability": "available", "metrics": {"total_energy_kwh": "100.0"}},
        },
    )
    assert r_create.status_code == 201
    report_id = r_create.json()["id"]

    # First store succeeds.
    r_v1 = client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "csv"})
    assert r_v1.status_code == 200
    csv_path, _ = build_report_storage_path(str(tmp_path), org_a.id, report_id, "csv")
    assert csv_path.is_file()
    v1_bytes = csv_path.read_bytes()

    # Mutate in-memory report summary without regenerating yet to produce different v2 bytes,
    # then force DB commit failure on same-format overwrite.
    rep_obj = next(r for r in db.reports if r.id == report_id)
    rep_obj.summary_payload_json = {
        "availability": "available",
        "provenance": "user_provided",
        "data_origin": "client_supplied_metadata",
        "metrics": {"total_energy_kwh": "999.9"},
    }
    rollbacks_before = db.rollback_count
    db.fail_on_commit = IntegrityError("UPDATE reports", {}, Exception("simulated commit failure"))

    r_v2 = client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "csv"})
    assert r_v2.status_code == 409
    assert r_v2.json()["error"]["code"] == "REPORT_CONFLICT"
    assert db.rollback_count == rollbacks_before + 1
    assert csv_path.is_file()
    assert csv_path.read_bytes() == v1_bytes
    leftover_tmp = [p.name for p in csv_path.parent.iterdir() if p.name.startswith(".tmp_")]
    assert leftover_tmp == []


def test_export_cross_format_replacement_and_failure_cleanup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1 = env["org_a"], env["fac_a1"]
    hdr = env["hdr_manager_a"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    r_create = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "Format Switch Report",
            "category": "energy",
            "format": "csv",
            "summary_payload_json": {"availability": "available", "metrics": {"total_energy_kwh": "250.0"}},
        },
    )
    assert r_create.status_code == 201
    report_id = r_create.json()["id"]
    csv_path, _ = build_report_storage_path(str(tmp_path), org_a.id, report_id, "csv")
    json_path, _ = build_report_storage_path(str(tmp_path), org_a.id, report_id, "json")

    assert client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "csv"}).status_code == 200
    assert csv_path.is_file()
    csv_bytes = csv_path.read_bytes()

    # Failed CSV -> JSON replacement keeps existing CSV intact and removes new JSON file.
    db.fail_on_commit = IntegrityError("UPDATE reports", {}, Exception("replacement failure"))
    r_fail = client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "json"})
    assert r_fail.status_code == 409
    assert csv_path.is_file() and csv_path.read_bytes() == csv_bytes
    assert not json_path.exists()

    # Successful CSV -> JSON replacement removes old CSV orphan post-commit.
    r_to_json = client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "json"})
    assert r_to_json.status_code == 200
    assert r_to_json.json()["report"]["stored_export_format"] == "json"
    assert json_path.is_file()
    assert not csv_path.exists()

    # Successful JSON -> CSV replacement removes old JSON orphan post-commit.
    r_to_csv = client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "csv"})
    assert r_to_csv.status_code == 200
    assert r_to_csv.json()["report"]["stored_export_format"] == "csv"
    assert csv_path.is_file()
    assert not json_path.exists()


def test_update_report_invalidates_stale_stored_export(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1 = env["org_a"], env["fac_a1"]
    hdr = env["hdr_manager_a"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    r_create = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "Initial Title",
            "category": "energy",
            "format": "summary_json",
            "summary_payload_json": {"availability": "available", "metrics": {"total_energy_kwh": "10.0"}},
        },
    )
    assert r_create.status_code == 201
    report_id = r_create.json()["id"]
    json_path, _ = build_report_storage_path(str(tmp_path), org_a.id, report_id, "json")

    assert client.post(f"{base}/{report_id}/generate-export", headers=hdr, params={"export_format": "json"}).status_code == 200
    assert json_path.is_file()

    # Updating summary_payload_json clears storage_ref and cleans up stale snapshot.
    r_patch = client.patch(
        f"{base}/{report_id}",
        headers=hdr,
        json={
            "title": "Revised Title",
            "summary_payload_json": {"availability": "available", "metrics": {"total_energy_kwh": "55.0"}},
        },
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["has_stored_export"] is False
    assert r_patch.json()["stored_export_format"] is None
    assert not json_path.exists()

    upd_audit = [a for a in db.audit_logs if a.action == "report.updated" and a.entity_id == report_id]
    assert upd_audit[-1].changes_json["invalidated_stored_export"] is True

    # Subsequent export serves the updated content, never stale bytes.
    r_exp = client.get(f"{base}/{report_id}/export", headers=hdr, params={"export_format": "json"})
    assert r_exp.status_code == 200
    doc = json.loads(r_exp.text)
    assert doc["title"] == "Revised Title"
    assert doc["summary"]["metrics"]["total_energy_kwh"] == "55.0"


def test_custom_summary_payload_provenance_and_spoof_prevention(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, org_b = env["org_a"], env["org_b"]
    fac_a1, fac_b1 = env["fac_a1"], env["fac_b1"]
    ds_b1 = env["ds_b1"]
    hdr = env["hdr_manager_a"]
    now = env["now"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    # Seed another tenant's forecast run + point to verify spoofed source IDs are never expanded.
    fr_b = ForecastRun(
        id=str(uuid.uuid4()),
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        dataset_id=ds_b1.id,
        method_name="holt_linear",
        result_origin="statistical_engine",
        status="completed",
        target_metric="energy_kwh",
        interval_granularity="daily",
        horizon_steps=1,
        created_at=now,
        updated_at=now,
    )
    db.forecast_runs.append(fr_b)
    db.forecast_points.append(
        ForecastPoint(
            id=str(uuid.uuid4()),
            forecast_run_id=fr_b.id,
            step_index=0,
            target_timestamp=now,
            predicted_value=Decimal("77777.0000"),
            is_peak_risk=True,
            created_at=now,
            updated_at=now,
        )
    )

    r_create = client.post(
        base,
        headers=hdr,
        json={
            "facility_id": fac_a1.id,
            "title": "Spoof Attempt Report",
            "category": "forecast",
            "format": "csv",
            "summary_payload_json": {
                "data_origin": "persisted_records_only",
                "provenance": "system_assembled",
                "source_forecast_run_id": fr_b.id,
                "source_anomaly_run_id": "fake-anomaly-id",
                "source_schedule_run_id": "fake-schedule-id",
                "source_snapshot_id": "fake-snapshot-id",
                "metrics": {"custom_note": "manual"},
            },
        },
    )
    assert r_create.status_code == 201
    summary = r_create.json()["summary_payload_json"]
    assert summary["data_origin"] == "client_supplied_metadata"
    assert summary["provenance"] == "user_provided"
    for forbidden_key in (
        "source_forecast_run_id",
        "source_anomaly_run_id",
        "source_schedule_run_id",
        "source_snapshot_id",
    ):
        assert forbidden_key not in summary

    # Export CSV never leaks Org B's 77777 forecast point and carries user_provided provenance.
    r_csv = client.get(f"{base}/{r_create.json()['id']}/export", headers=hdr, params={"export_format": "csv"})
    assert r_csv.status_code == 200
    assert "77777" not in r_csv.text
    rows = list(csv.DictReader(io.StringIO(r_csv.text)))
    assert all(row["provenance"] == "user_provided" for row in rows)


def test_cross_tenant_child_record_export_and_symlink_boundary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, org_b = env["org_a"], env["org_b"]
    fac_a1, fac_a2, fac_b1 = env["fac_a1"], env["fac_a2"], env["fac_b1"]
    ds_a2 = env["ds_a2"]
    hdr = env["hdr_manager_a"]
    now = env["now"]
    base = f"/api/v1/organizations/{org_a.id}/reports"

    # Ownership mismatch checks on resolve_stored_export_path.
    rep_id = str(uuid.uuid4())
    ref = f"reports/{org_a.id}/{rep_id}.csv"
    assert resolve_stored_export_path(str(tmp_path), ref, expected_org_id=org_b.id, expected_report_id=rep_id) is None
    assert resolve_stored_export_path(str(tmp_path), ref, expected_org_id=org_a.id, expected_report_id=str(uuid.uuid4())) is None
    assert resolve_stored_export_path(str(tmp_path), ref, expected_org_id=org_a.id, expected_report_id=rep_id) is not None

    # Symlink escape check (skip gracefully only if OS forbids symlinks).
    reports_root = tmp_path / "reports"
    org_dir = reports_root / org_a.id
    org_dir.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside_secret.csv"
    outside.write_text("secret", encoding="utf-8")
    link_path = org_dir / f"{rep_id}.csv"
    try:
        link_path.symlink_to(outside)
    except OSError:
        pass
    else:
        assert resolve_stored_export_path(str(tmp_path), ref, expected_org_id=org_a.id, expected_report_id=rep_id) is None

    # Cross-facility AnomalyRun reference in tampered DB summary is never expanded on export.
    ar_a2 = AnomalyRun(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a2.id,
        dataset_id=ds_a2.id,
        method_name="z_score",
        result_origin="statistical_engine",
        status="completed",
        anomaly_count=1,
        created_at=now,
        updated_at=now,
    )
    db.anomaly_runs.append(ar_a2)
    db.anomaly_events.append(
        AnomalyEvent(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            anomaly_run_id=ar_a2.id,
            detected_at=now,
            metric_name="energy_kwh",
            observed_value=Decimal("88888.0000"),
            severity="High",
            direction="high",
            classification="Unclassified",
            created_at=now,
            updated_at=now,
        )
    )
    tampered = Report(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        title="Tampered Anomaly Report",
        category="anomaly",
        format="csv",
        summary_payload_json={
            "provenance": "system_assembled",
            "data_origin": "persisted_records_only",
            "availability": "available",
            "source_anomaly_run_id": ar_a2.id,
        },
        generated_at=now,
        created_at=now,
        updated_at=now,
    )
    db.reports.append(tampered)

    r_exp = client.get(f"{base}/{tampered.id}/export", headers=hdr, params={"export_format": "csv"})
    assert r_exp.status_code == 200
    assert "88888" not in r_exp.text
    assert fac_b1.id != fac_a1.id


def test_archived_report_export_auth_and_nested_case_redaction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env = _build_env(monkeypatch, tmp_path)
    client: TestClient = env["client"]
    db: Phase437FakeSession = env["db"]
    org_a, fac_a1 = env["org_a"], env["fac_a1"]
    hdr_mgr = env["hdr_manager_a"]
    hdr_viewer = env["hdr_viewer_a"]
    now = env["now"]
    rep_base = f"/api/v1/organizations/{org_a.id}/reports"
    aud_base = f"/api/v1/organizations/{org_a.id}/audit-logs"

    # Create two reports with identical generated_at to verify deterministic tie-breaking pagination.
    r1 = Report(
        id="00000000-0000-4000-8000-000000000001",
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        title="Tie Report 1",
        category="energy",
        format="summary_json",
        generated_at=now,
        created_at=now,
        updated_at=now,
    )
    r2 = Report(
        id="00000000-0000-4000-8000-000000000002",
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        title="Tie Report 2",
        category="energy",
        format="summary_json",
        generated_at=now,
        created_at=now,
        updated_at=now,
    )
    db.reports.extend([r1, r2])

    p1 = client.get(rep_base, headers=hdr_viewer, params={"page": 1, "page_size": 1})
    p2 = client.get(rep_base, headers=hdr_viewer, params={"page": 2, "page_size": 1})
    assert p1.status_code == 200 and p2.status_code == 200
    assert p1.json()["items"][0]["id"] == r2.id
    assert p2.json()["items"][0]["id"] == r1.id

    # Archive r1 and verify export gating & immutability.
    assert client.post(f"{rep_base}/{r1.id}/archive", headers=hdr_mgr).status_code == 200
    assert client.get(f"{rep_base}/{r1.id}/export", headers=hdr_viewer).status_code == 404
    assert client.get(f"{rep_base}/{r1.id}/export", headers=hdr_viewer, params={"include_archived": True}).status_code == 200
    r_gen_arch = client.post(f"{rep_base}/{r1.id}/generate-export", headers=hdr_mgr)
    assert r_gen_arch.status_code == 409
    assert r_gen_arch.json()["error"]["code"] == "REPORT_ARCHIVED"

    # Nested mixed-case sensitive keys and Basic auth strings are redacted.
    mixed_entry = AuditLog(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        action="security.check",
        entity_type="report",
        entity_id=r1.id,
        summary="Header Basic dXNlcjpzZWNyZXQ= passphrase=topsecret",
        changes_json={
            "X-API-KEY": "abc-123",
            "Session-ID": "sess-999",
            "nested": [{"Passphrase": "p1", "privateKey": "pk-1", "visible": "safe"}],
        },
        created_at=now,
        updated_at=now,
    )
    db.audit_logs.append(mixed_entry)

    r_aud = client.get(f"{aud_base}/{mixed_entry.id}", headers=hdr_viewer)
    assert r_aud.status_code == 200
    body = r_aud.json()
    assert "dXNlcjpzZWNyZXQ=" not in body["summary"]
    assert "topsecret" not in body["summary"]
    assert body["changes_json"]["X-API-KEY"] == "[REDACTED]"
    assert body["changes_json"]["Session-ID"] == "[REDACTED]"
    assert body["changes_json"]["nested"][0]["Passphrase"] == "[REDACTED]"
    assert body["changes_json"]["nested"][0]["privateKey"] == "[REDACTED]"
    assert body["changes_json"]["nested"][0]["visible"] == "safe"

