"""Cross-phase mocked-session integration, security, and consistency tests (Phase 4.3.8).

Verifies startup/router wiring, RBAC enforcement, tenant isolation, cross-facility
reference integrity, commit-failure rollbacks, audit log non-recursion, and the
end-to-end PowerWise persistence chain using in-memory fakes (zero live DB I/O).
"""

from __future__ import annotations

from collections.abc import Iterator
import copy
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
import uuid

from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models.analytics import AnomalyEvent, AnomalyRun, ForecastPoint, ForecastRun
from app.models.disruption import BackupEnergyLog, GridDisruptionEvent
from app.models.energy import (
    Dataset,
    DatasetUploadHistory,
    ElectricityTariff,
    EnergyRecord,
    EnergySource,
    Equipment,
    ProductionShift,
)
from app.models.identity import (
    Facility,
    Organization,
    OrganizationMembership,
    Permission,
    Role,
    RolePermission,
    User,
    UserPreference,
)
from app.models.production import ProductionOrder, ProductionQueueItem
from app.models.reporting import AuditLog, Notification, Report
from app.models.scheduling import ScheduleRun
from app.services.auth_service import (
    OPERATIONS_MANAGER_PERMISSION_CATALOG,
    authenticate_user,
    get_user_active_memberships,
)

TEST_JWT_SECRET = "test_only_phase438_integration_key_0123456789abcdef0123456789ab"


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


class IntegrationFakeSession:
    """In-memory SQLAlchemy Session double covering cross-phase models."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.preferences: list[UserPreference] = []
        self.roles: list[Role] = []
        self.permissions: list[Permission] = []
        self.role_permissions: list[RolePermission] = []
        self.organizations: list[Organization] = []
        self.facilities: list[Facility] = []
        self.memberships: list[OrganizationMembership] = []
        self.energy_sources: list[EnergySource] = []
        self.equipment: list[Equipment] = []
        self.production_shifts: list[ProductionShift] = []
        self.electricity_tariffs: list[ElectricityTariff] = []
        self.datasets: list[Dataset] = []
        self.upload_histories: list[DatasetUploadHistory] = []
        self.energy_records: list[EnergyRecord] = []
        self.disruption_events: list[GridDisruptionEvent] = []
        self.backup_logs: list[BackupEnergyLog] = []
        self.forecast_runs: list[ForecastRun] = []
        self.forecast_points: list[ForecastPoint] = []
        self.anomaly_runs: list[AnomalyRun] = []
        self.anomaly_events: list[AnomalyEvent] = []
        self.production_orders: list[ProductionOrder] = []
        self.queue_items: list[ProductionQueueItem] = []
        self.schedule_runs: list[ScheduleRun] = []
        self.reports: list[Report] = []
        self.notifications: list[Notification] = []
        self.audit_logs: list[AuditLog] = []
        self._pending: list[tuple[list[Any], Any]] = []
        self._snapshots: dict[int, dict[str, Any]] = {}
        self.commits: int = 0
        self.rollbacks: int = 0
        self.fail_on_commit: Exception | None = None

    def _table_map(self) -> dict[str, list[Any]]:
        return {
            "users": self.users,
            "user_preferences": self.preferences,
            "roles": self.roles,
            "permissions": self.permissions,
            "role_permissions": self.role_permissions,
            "organizations": self.organizations,
            "facilities": self.facilities,
            "organization_memberships": self.memberships,
            "energy_sources": self.energy_sources,
            "equipment": self.equipment,
            "production_shifts": self.production_shifts,
            "electricity_tariffs": self.electricity_tariffs,
            "datasets": self.datasets,
            "dataset_upload_history": self.upload_histories,
            "energy_records": self.energy_records,
            "grid_disruption_events": self.disruption_events,
            "backup_energy_logs": self.backup_logs,
            "forecast_runs": self.forecast_runs,
            "forecast_points": self.forecast_points,
            "anomaly_runs": self.anomaly_runs,
            "anomaly_events": self.anomaly_events,
            "production_orders": self.production_orders,
            "production_queue_items": self.queue_items,
            "schedule_runs": self.schedule_runs,
            "reports": self.reports,
            "notifications": self.notifications,
            "audit_logs": self.audit_logs,
        }

    def _bucket_for(self, obj: Any) -> list[Any] | None:
        return self._table_map().get(getattr(obj, "__tablename__", ""))

    def _snapshot(self) -> None:
        self._snapshots = {}
        for bucket in self._table_map().values():
            for obj in bucket:
                self._snapshots[id(obj)] = {
                    k: copy.deepcopy(v)
                    for k, v in vars(obj).items()
                    if not k.startswith("_")
                }

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        bucket = self._bucket_for(obj)
        if bucket is not None and obj not in bucket:
            bucket.append(obj)
            self._pending.append((bucket, obj))

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            err = self.fail_on_commit
            self.fail_on_commit = None
            raise err
        self._pending.clear()
        self._snapshot()
        self.commits += 1

    def rollback(self) -> None:
        while self._pending:
            bucket, obj = self._pending.pop()
            if obj in bucket:
                bucket.remove(obj)
        for bucket in self._table_map().values():
            for obj in bucket:
                snap = self._snapshots.get(id(obj))
                if snap is not None:
                    for key, value in snap.items():
                        setattr(obj, key, copy.deepcopy(value))
        self.rollbacks += 1

    def close(self) -> None:
        return None

    def _matches(self, obj: Any, criterion: Any) -> bool:
        left = getattr(criterion, "left", None)
        right = getattr(criterion, "right", None)
        op_name = getattr(getattr(criterion, "operator", None), "__name__", "")
        col_name = getattr(left, "key", None)
        if not col_name:
            return True
        actual = getattr(obj, col_name, None)
        if op_name == "is_":
            expected = getattr(right, "value", None)
            if expected is None and right.__class__.__name__ == "Null":
                expected = None
            elif right.__class__.__name__ == "True_":
                expected = True
            elif right.__class__.__name__ == "False_":
                expected = False
            return actual is expected
        if op_name == "is_not":
            expected = getattr(right, "value", None)
            return actual is not expected
        expected = getattr(right, "value", None)
        if op_name == "eq":
            return actual == expected
        if op_name == "ne":
            return actual != expected
        if op_name == "ge":
            return actual is not None and expected is not None and actual >= expected
        if op_name == "le":
            return actual is not None and expected is not None and actual <= expected
        if op_name == "in_op":
            return actual in (expected or ())
        return True

    def _filter_rows(self, table_name: str, criteria: tuple[Any, ...]) -> list[Any]:
        rows = list(self._table_map().get(table_name, []))
        for crit in criteria:
            left = getattr(crit, "left", None)
            crit_table = getattr(getattr(left, "table", None), "name", None)
            if crit_table == table_name:
                rows = [r for r in rows if self._matches(r, crit)]
        return rows

    def _run_select(self, stmt: Any) -> list[Any]:
        raw_cols = list(getattr(stmt, "selected_columns", ()))
        col_descs = getattr(stmt, "column_descriptions", [])
        criteria = tuple(getattr(stmt, "_where_criteria", ()))

        # COUNT/MAX aggregate detection
        if col_descs and "expr" in col_descs[0]:
            expr = col_descs[0]["expr"]
            expr_name = getattr(expr, "name", "")
            if expr_name == "count":
                from_obj = stmt.get_final_froms()[0]
                return [len(self._filter_rows(from_obj.name, criteria))]
            if expr_name == "max":
                from_obj = stmt.get_final_froms()[0]
                target_col = list(expr.clauses)[0].key
                vals = [
                    getattr(r, target_col)
                    for r in self._filter_rows(from_obj.name, criteria)
                    if getattr(r, target_col) is not None
                ]
                return [max(vals) if vals else None]

        # Join OrganizationMembership -> Organization -> Role
        froms = [f.name for f in stmt.get_final_froms()]
        if len(col_descs) == 3 and "organization_memberships" in str(froms):
            matched: list[tuple[OrganizationMembership, Organization, Role]] = []
            for m in self._filter_rows("organization_memberships", criteria):
                org = next((o for o in self.organizations if o.id == m.organization_id), None)
                role = next((r for r in self.roles if r.id == m.role_id), None)
                if org is None or role is None:
                    continue
                if not all(
                    self._matches(org, c)
                    for c in criteria
                    if getattr(getattr(getattr(c, "left", None), "table", None), "name", None) == "organizations"
                ):
                    continue
                if not all(
                    self._matches(role, c)
                    for c in criteria
                    if getattr(getattr(getattr(c, "left", None), "table", None), "name", None) == "roles"
                ):
                    continue
                matched.append((m, org, role))
            return matched

        # Join Permission <- RolePermission
        if raw_cols and raw_cols[0].table.name == "permissions" and "role_permissions" in str(froms):
            rp_rows = self._filter_rows("role_permissions", criteria)
            perm_ids = {rp.permission_id for rp in rp_rows}
            return [p.code for p in self.permissions if p.id in perm_ids]

        if col_descs and col_descs[0].get("entity") is not None:
            table_name = col_descs[0]["entity"].__tablename__
            rows = self._filter_rows(table_name, criteria)
            offset = getattr(stmt, "_offset", None) or 0
            limit = getattr(stmt, "_limit", None)
            rows = rows[offset:]
            if limit is not None:
                rows = rows[:limit]
            return rows
        return []

    def scalar(self, stmt: Any) -> Any:
        rows = self._run_select(stmt)
        return rows[0] if rows else None

    def scalars(self, stmt: Any) -> _FakeResult:
        return _FakeResult(self._run_select(stmt))

    def execute(self, stmt: Any) -> _FakeResult:
        return _FakeResult(self._run_select(stmt))


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv("APP_ENV", "testing")
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    get_settings.cache_clear()

    db = IntegrationFakeSession()
    mgr_role = Role(
        code="operations_manager",
        name="Operations Manager",
        scope="organization",
        is_system=True,
    )
    sys_role = Role(
        code="platform_superadmin",
        name="Platform Superadmin",
        scope="system",
        is_system=True,
    )
    viewer_role = Role(
        code="readonly_viewer",
        name="Readonly Viewer",
        scope="organization",
        is_system=False,
    )
    db.add(mgr_role)
    db.add(sys_role)
    db.add(viewer_role)

    for code, domain, desc in OPERATIONS_MANAGER_PERMISSION_CATALOG:
        perm = Permission(code=code, domain=domain, description=desc)
        db.add(perm)
        db.add(RolePermission(role_id=mgr_role.id, permission_id=perm.id))
        if code.endswith(":read"):
            db.add(RolePermission(role_id=viewer_role.id, permission_id=perm.id))

    org_a = Organization(name="Apex Manufacturing", slug="apex-mfg", is_active=True)
    org_b = Organization(name="Boreal Steel", slug="boreal-steel", is_active=True)
    db.add(org_a)
    db.add(org_b)

    fac_a1 = Facility(organization_id=org_a.id, name="Plant A1", code="A1", is_active=True)
    fac_a2 = Facility(organization_id=org_a.id, name="Plant A2", code="A2", is_active=True)
    fac_b1 = Facility(organization_id=org_b.id, name="Plant B1", code="B1", is_active=True)
    for fac in (fac_a1, fac_a2, fac_b1):
        db.add(fac)

    src_a1 = EnergySource(organization_id=org_a.id, facility_id=fac_a1.id, code="GEN1", name="Gen A1", source_type="diesel_generator", is_backup=True)
    src_a2 = EnergySource(organization_id=org_a.id, facility_id=fac_a2.id, code="GEN2", name="Gen A2", source_type="diesel_generator", is_backup=True)
    eq_a1 = Equipment(organization_id=org_a.id, facility_id=fac_a1.id, name="CNC-A1")
    eq_a2 = Equipment(organization_id=org_a.id, facility_id=fac_a2.id, name="CNC-A2")
    shift_a2 = ProductionShift(organization_id=org_a.id, facility_id=fac_a2.id, name="Night A2", start_time=time(22, 0), end_time=time(6, 0))
    tariff_a2 = ElectricityTariff(organization_id=org_a.id, facility_id=fac_a2.id, name="Peak A2", base_rate_per_kwh=Decimal("0.200000"), effective_from=date(2026, 1, 1))
    ds_a1 = Dataset(organization_id=org_a.id, facility_id=fac_a1.id, name="DS A1", source_filename="a1.csv", category="combined", review_status="ready_for_analysis")
    ds_a2 = Dataset(organization_id=org_a.id, facility_id=fac_a2.id, name="DS A2", source_filename="a2.csv", category="combined", review_status="ready_for_analysis")
    ds_b1 = Dataset(organization_id=org_b.id, facility_id=fac_b1.id, name="DS B1", source_filename="b1.csv", category="combined", review_status="ready_for_analysis")
    for obj in (src_a1, src_a2, eq_a1, eq_a2, shift_a2, tariff_a2, ds_a1, ds_a2, ds_b1):
        db.add(obj)

    rec_a1 = EnergyRecord(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        row_index=0,
        recorded_at=datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("120.0000"),
        data_origin="manual_entry",
        energy_cost_origin="missing",
    )
    rec_a2 = EnergyRecord(
        organization_id=org_a.id,
        facility_id=fac_a2.id,
        dataset_id=ds_a2.id,
        row_index=0,
        recorded_at=datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("80.0000"),
        data_origin="manual_entry",
        energy_cost_origin="missing",
    )
    db.add(rec_a1)
    db.add(rec_a2)

    alice = User(
        email="alice@apex.example",
        full_name="Alice",
        password_hash=hash_password("ValidPass123!"),
        is_active=True,
        is_verified=True,
    )
    bob = User(
        email="bob@apex.example",
        full_name="Bob Viewer",
        password_hash=hash_password("ValidPass123!"),
        is_active=True,
        is_verified=True,
    )
    carol = User(
        email="carol@boreal.example",
        full_name="Carol",
        password_hash=hash_password("ValidPass123!"),
        is_active=True,
        is_verified=True,
    )
    for u in (alice, bob, carol):
        db.add(u)

    db.add(OrganizationMembership(organization_id=org_a.id, user_id=alice.id, role_id=mgr_role.id, status="active", is_default=True))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=alice.id, role_id=sys_role.id, status="active", is_default=False))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=bob.id, role_id=viewer_role.id, status="active", is_default=True))
    db.add(OrganizationMembership(organization_id=org_b.id, user_id=carol.id, role_id=mgr_role.id, status="active", is_default=True))
    db.commit()

    app = create_app()

    def _override_db() -> Iterator[IntegrationFakeSession]:
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {
            "client": client,
            "app": app,
            "db": db,
            "org_a": org_a,
            "org_b": org_b,
            "fac_a1": fac_a1,
            "fac_a2": fac_a2,
            "fac_b1": fac_b1,
            "src_a1": src_a1,
            "src_a2": src_a2,
            "eq_a1": eq_a1,
            "eq_a2": eq_a2,
            "shift_a2": shift_a2,
            "tariff_a2": tariff_a2,
            "ds_a1": ds_a1,
            "ds_a2": ds_a2,
            "ds_b1": ds_b1,
            "rec_a1": rec_a1,
            "rec_a2": rec_a2,
            "alice": alice,
            "bob": bob,
            "carol": carol,
        }
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def _hdr(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def test_all_routers_registered_and_unique(env: dict[str, Any]) -> None:
    app = env["app"]
    seen: set[tuple[str, str]] = set()
    api_routes = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/v1"):
            continue
        for method in getattr(route, "methods", ()):
            if method in {"HEAD", "OPTIONS"}:
                continue
            key = (method, path)
            assert key not in seen, f"Duplicate route registration: {key}"
            seen.add(key)
            api_routes += 1
    assert api_routes == 105


def test_auth_excludes_system_role_and_rolls_back_on_commit_error(env: dict[str, Any]) -> None:
    db: IntegrationFakeSession = env["db"]
    alice: User = env["alice"]

    memberships = get_user_active_memberships(db, alice.id)
    assert len(memberships) == 1
    assert memberships[0].role_code == "operations_manager"

    db.fail_on_commit = OperationalError("INSERT", {}, Exception("simulated db error"))
    rollbacks_before = db.rollbacks
    with pytest.raises(OperationalError):
        authenticate_user(db, email=alice.email, password="ValidPass123!")
    assert db.rollbacks == rollbacks_before + 1


def test_expired_and_tampered_tokens_rejected(env: dict[str, Any]) -> None:
    client: TestClient = env["client"]
    alice: User = env["alice"]
    org_a: Organization = env["org_a"]

    expired = jwt.encode(
        {
            "sub": alice.id,
            "jti": str(uuid.uuid4()),
            "typ": "access",
            "iat": datetime.now(timezone.utc) - timedelta(hours=2),
            "exp": datetime.now(timezone.utc) - timedelta(hours=1),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    tampered = jwt.encode(
        {
            "sub": alice.id,
            "jti": str(uuid.uuid4()),
            "typ": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        "wrong_signing_secret_0123456789abcdef0123456789abcdef",
        algorithm="HS256",
    )
    assert client.get(f"/api/v1/organizations/{org_a.id}", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    assert client.get(f"/api/v1/organizations/{org_a.id}", headers={"Authorization": f"Bearer {tampered}"}).status_code == 401
    assert client.get(f"/api/v1/organizations/{org_a.id}").status_code == 401


def test_cross_facility_links_rejected_in_energy_and_disruptions(env: dict[str, Any]) -> None:
    client: TestClient = env["client"]
    hdrs = _hdr(env["alice"])
    org_a = env["org_a"]
    fac_a1, fac_a2 = env["fac_a1"], env["fac_a2"]
    ds_a1, ds_a2 = env["ds_a1"], env["ds_a2"]
    rec_a2 = env["rec_a2"]

    # EnergyRecord in fac_a1 cannot link equipment, shift, source, or tariff from fac_a2
    for field_name, bad_val, expected_code in (
        ("equipment_id", env["eq_a2"].id, "EQUIPMENT_FACILITY_MISMATCH"),
        ("shift_id", env["shift_a2"].id, "SHIFT_FACILITY_MISMATCH"),
        ("energy_source_id", env["src_a2"].id, "ENERGY_SOURCE_FACILITY_MISMATCH"),
        ("tariff_id", env["tariff_a2"].id, "TARIFF_FACILITY_MISMATCH"),
    ):
        resp = client.post(
            f"/api/v1/organizations/{org_a.id}/energy/records",
            headers=hdrs,
            json={
                "facility_id": fac_a1.id,
                "dataset_id": ds_a1.id,
                "recorded_at": "2026-02-02T10:00:00Z",
                "energy_kwh": "100.0000",
                field_name: bad_val,
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == expected_code

    # Disruption in fac_a1 cannot link dataset or energy record from fac_a2
    r_ds = client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "source_dataset_id": ds_a2.id,
            "event_type": "load_shedding",
            "severity": "high",
            "title": "Bad cross-facility dataset link",
            "started_at": "2026-02-02T09:00:00Z",
        },
    )
    assert r_ds.status_code == 400
    assert r_ds.json()["error"]["code"] == "FACILITY_DATASET_MISMATCH"

    r_rec = client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "source_dataset_id": ds_a1.id,
            "source_energy_record_id": rec_a2.id,
            "event_type": "load_shedding",
            "severity": "high",
            "title": "Bad cross-facility record link",
            "started_at": "2026-02-02T09:00:00Z",
        },
    )
    assert r_rec.status_code == 400
    assert r_rec.json()["error"]["code"] == "FACILITY_ENERGY_RECORD_MISMATCH"

    # Backup log in fac_a1 cannot link energy source from fac_a2
    r_bk = client.post(
        f"/api/v1/organizations/{org_a.id}/backup-energy",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "energy_source_id": env["src_a2"].id,
            "started_at": "2026-02-02T09:05:00Z",
            "energy_kwh": "25.0000",
        },
    )
    assert r_bk.status_code == 400
    assert r_bk.json()["error"]["code"] == "FACILITY_ENERGY_SOURCE_MISMATCH"

    # Dataset/record mismatch inside same facility also rejected
    ds_a1_extra = Dataset(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="DS A1 Extra",
        source_filename="a1_extra.csv",
        category="combined",
        review_status="ready_for_analysis",
    )
    env["db"].add(ds_a1_extra)
    env["db"].commit()
    r_mismatch = client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "source_dataset_id": ds_a1_extra.id,
            "source_energy_record_id": env["rec_a1"].id,
            "event_type": "planned_outage",
            "severity": "medium",
            "title": "Record/dataset mismatch",
            "started_at": "2026-02-02T11:00:00Z",
        },
    )
    assert r_mismatch.status_code == 400
    assert r_mismatch.json()["error"]["code"] == "ENERGY_RECORD_DATASET_MISMATCH"


def test_cross_phase_flow_tenant_isolation_and_audit_non_recursion(env: dict[str, Any]) -> None:
    client: TestClient = env["client"]
    db: IntegrationFakeSession = env["db"]
    alice_hdr = _hdr(env["alice"])
    bob_hdr = _hdr(env["bob"])
    carol_hdr = _hdr(env["carol"])
    org_a = env["org_a"]
    fac_a1 = env["fac_a1"]
    ds_a1 = env["ds_a1"]

    # Readonly viewer cannot mutate across phases
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/production-orders",
        headers=bob_hdr,
        json={
            "facility_id": fac_a1.id,
            "order_code": "ORD-DENY",
            "name": "Denied Part Run",
            "product_name": "Part",
            "required_quantity": "10.0000",
        },
    ).status_code == 403

    # Cross-tenant user cannot read Org A
    assert client.get(f"/api/v1/organizations/{org_a.id}/audit-logs", headers=carol_hdr).status_code == 403

    # End-to-end persistence flow in Org A / Facility A1
    r_ev = client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions",
        headers=alice_hdr,
        json={
            "facility_id": fac_a1.id,
            "source_dataset_id": ds_a1.id,
            "source_energy_record_id": env["rec_a1"].id,
            "event_type": "unplanned_outage",
            "severity": "high",
            "title": "Feeder trip",
            "started_at": "2026-02-01T10:00:00Z",
        },
    )
    assert r_ev.status_code == 201
    ev_id = r_ev.json()["id"]

    r_bk = client.post(
        f"/api/v1/organizations/{org_a.id}/backup-energy",
        headers=alice_hdr,
        json={
            "facility_id": fac_a1.id,
            "energy_source_id": env["src_a1"].id,
            "disruption_event_id": ev_id,
            "source_dataset_id": ds_a1.id,
            "source_energy_record_id": env["rec_a1"].id,
            "started_at": "2026-02-01T10:05:00Z",
            "energy_kwh": "40.0000",
        },
    )
    assert r_bk.status_code == 201

    r_ord = client.post(
        f"/api/v1/organizations/{org_a.id}/production-orders",
        headers=alice_hdr,
        json={
            "facility_id": fac_a1.id,
            "equipment_id": env["eq_a1"].id,
            "source_dataset_id": ds_a1.id,
            "order_code": "ORD-438",
            "name": "Gearbox Batch 438",
            "product_name": "Gearbox",
            "required_quantity": "50.0000",
            "priority": "high",
            "status": "draft",
        },
    )
    assert r_ord.status_code == 201

    r_rep = client.post(
        f"/api/v1/organizations/{org_a.id}/reports",
        headers=alice_hdr,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "category": "disruption_impact",
            "format": "summary_json",
            "title": "Integration Impact Summary",
        },
    )
    assert r_rep.status_code == 201

    # Audit trail captures mutations; reading audit logs never creates recursive audit entries
    audit_count_before = len(db.audit_logs)
    r_aud = client.get(f"/api/v1/organizations/{org_a.id}/audit-logs", headers=alice_hdr)
    assert r_aud.status_code == 200
    assert len(db.audit_logs) == audit_count_before
    actions = {a["action"] for a in r_aud.json()["items"]}
    assert {
        "disruption_event.created",
        "backup_energy_log.created",
        "production_order.created",
        "report.created",
    }.issubset(actions)
