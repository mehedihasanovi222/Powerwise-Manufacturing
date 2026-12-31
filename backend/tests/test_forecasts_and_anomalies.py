"""Automated mocked-session tests for Phase 4.3.5 Forecast & Anomaly Result Persistence APIs.

Uses dependency-overridden in-memory fake sessions (zero database connections and zero
external services).
"""

from __future__ import annotations

from collections.abc import Iterator
import copy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import create_app
from app.models.analytics import AnomalyEvent, AnomalyRun, ForecastPoint, ForecastRun, MlModelRegistry
from app.models.energy import Dataset, EnergyRecord, Equipment
from app.models.identity import (
    Facility,
    Organization,
    OrganizationMembership,
    Permission,
    Role,
    RolePermission,
    User,
)
from app.models.reporting import AuditLog
from app.services.auth_service import OPERATIONS_MANAGER_PERMISSION_CATALOG
from app.services.forecast_service import PERSIST_BATCH_SIZE

TEST_JWT_SECRET = "test_only_forecast_anomaly_key_0123456789abcdef0123456789abcdef"


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


class Phase435FakeSession:
    """In-memory SQLAlchemy Session double supporting Phase 4.3.5 persistence workflows."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.roles: list[Role] = []
        self.permissions: list[Permission] = []
        self.role_permissions: list[RolePermission] = []
        self.organizations: list[Organization] = []
        self.facilities: list[Facility] = []
        self.memberships: list[OrganizationMembership] = []
        self.equipment: list[Equipment] = []
        self.datasets: list[Dataset] = []
        self.energy_records: list[EnergyRecord] = []
        self.ml_models: list[MlModelRegistry] = []
        self.forecast_runs: list[ForecastRun] = []
        self.forecast_points: list[ForecastPoint] = []
        self.anomaly_runs: list[AnomalyRun] = []
        self.anomaly_events: list[AnomalyEvent] = []
        self.audit_logs: list[AuditLog] = []
        self._pending_adds: list[tuple[list[Any], Any]] = []
        self._batch_buffer_count: int = 0
        self.batch_flush_sizes: list[int] = []
        self._snapshots_by_id: dict[int, dict[str, Any]] = {}
        self.commits: int = 0
        self.rollbacks: int = 0
        self.fail_on_commit: Exception | None = None
        self.fail_on_flush_call: int | None = None
        self._flush_call_count: int = 0

    def _bucket_for(self, obj: Any) -> list[Any] | None:
        mapping = (
            (User, self.users),
            (Role, self.roles),
            (Permission, self.permissions),
            (RolePermission, self.role_permissions),
            (Organization, self.organizations),
            (Facility, self.facilities),
            (OrganizationMembership, self.memberships),
            (Equipment, self.equipment),
            (Dataset, self.datasets),
            (EnergyRecord, self.energy_records),
            (MlModelRegistry, self.ml_models),
            (ForecastRun, self.forecast_runs),
            (ForecastPoint, self.forecast_points),
            (AnomalyRun, self.anomaly_runs),
            (AnomalyEvent, self.anomaly_events),
            (AuditLog, self.audit_logs),
        )
        for cls, bucket in mapping:
            if isinstance(obj, cls):
                return bucket
        return None

    def _all_mutable_objects(self) -> list[Any]:
        return (
            self.forecast_runs
            + self.forecast_points
            + self.anomaly_runs
            + self.anomaly_events
        )

    def _take_snapshots(self) -> None:
        self._snapshots_by_id = {}
        for obj in self._all_mutable_objects():
            self._snapshots_by_id[id(obj)] = {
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
            self._pending_adds.append((bucket, obj))

    def add_all(self, objs: list[Any]) -> None:
        self._batch_buffer_count += len(objs)
        for obj in objs:
            self.add(obj)

    def flush(self) -> None:
        self._flush_call_count += 1
        if self.fail_on_flush_call is not None and self._flush_call_count == self.fail_on_flush_call:
            self.fail_on_flush_call = None
            raise RuntimeError("Simulated mid-batch DB flush failure")
        if self._batch_buffer_count > 0:
            self.batch_flush_sizes.append(self._batch_buffer_count)
            self._batch_buffer_count = 0

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            err = self.fail_on_commit
            self.fail_on_commit = None
            raise err
        self._batch_buffer_count = 0
        self._pending_adds.clear()
        self._take_snapshots()
        self.commits += 1

    def rollback(self) -> None:
        self._batch_buffer_count = 0
        while self._pending_adds:
            bucket, obj = self._pending_adds.pop()
            if obj in bucket:
                bucket.remove(obj)
        for obj in self._all_mutable_objects():
            snap = self._snapshots_by_id.get(id(obj))
            if snap is not None:
                for k, v in snap.items():
                    setattr(obj, k, copy.deepcopy(v))
        self.rollbacks += 1

    @staticmethod
    def _extract_value(expr: Any) -> Any:
        cls_name = expr.__class__.__name__ if expr is not None else ""
        if cls_name == "True_":
            return True
        if cls_name == "False_":
            return False
        if cls_name == "Null":
            return None
        return getattr(expr, "value", None)

    @classmethod
    def _matches_criterion(cls, obj: Any, obj_table: str, criterion: Any) -> bool:
        # Handle SQLAlchemy BooleanClauseList (OR / AND)
        clauses = getattr(criterion, "clauses", None)
        if clauses is not None:
            op_name = getattr(getattr(criterion, "operator", None), "__name__", "")
            results = [cls._matches_criterion(obj, obj_table, c) for c in clauses]
            if op_name == "or_":
                return any(results)
            return all(results)

        left = getattr(criterion, "left", None)
        right = getattr(criterion, "right", None)
        key = getattr(left, "key", None)
        table_name = getattr(getattr(left, "table", None), "name", None)
        if not key or table_name != obj_table:
            return True

        op_name = getattr(getattr(criterion, "operator", None), "__name__", "")
        val = cls._extract_value(right)
        attr = getattr(obj, key, None)
        if op_name == "eq":
            return attr == val
        if op_name == "is_":
            return attr is val
        if op_name == "is_not":
            return attr is not val
        if op_name == "in_op":
            return attr in (val or [])
        if op_name == "ge":
            return attr is not None and val is not None and attr >= val
        if op_name == "le":
            return attr is not None and val is not None and attr <= val
        return True

    def _bucket_by_name(self, table: str) -> list[Any]:
        buckets = {
            "users": self.users,
            "roles": self.roles,
            "permissions": self.permissions,
            "role_permissions": self.role_permissions,
            "organizations": self.organizations,
            "facilities": self.facilities,
            "organization_memberships": self.memberships,
            "equipment": self.equipment,
            "datasets": self.datasets,
            "energy_records": self.energy_records,
            "ml_model_registry": self.ml_models,
            "forecast_runs": self.forecast_runs,
            "forecast_points": self.forecast_points,
            "anomaly_runs": self.anomaly_runs,
            "anomaly_events": self.anomaly_events,
            "audit_logs": self.audit_logs,
        }
        return list(buckets.get(table, []))

    def _filter_rows(self, table: str, stmt: Any) -> list[Any]:
        rows = self._bucket_by_name(table)
        criteria = getattr(stmt, "_where_criteria", ())
        for criterion in criteria:
            rows = [r for r in rows if self._matches_criterion(r, table, criterion)]

        # Support AnomalyEvent JOIN AnomalyRun filters (dataset_id, facility_id, status)
        text = str(stmt).lower()
        if table == "anomaly_events" and "join anomaly_runs" in text:
            run_map = {r.id: r for r in self.anomaly_runs}
            filtered: list[Any] = []
            for ev in rows:
                run = run_map.get(ev.anomaly_run_id)
                if run is None:
                    continue
                if all(self._matches_criterion(run, "anomaly_runs", c) for c in criteria):
                    filtered.append(ev)
            rows = filtered
        return rows

    def _primary_table(self, stmt: Any) -> str:
        froms = stmt.get_final_froms()
        if not froms:
            return ""
        first = froms[0]
        if hasattr(first, "name"):
            return first.name
        left = getattr(first, "left", None)
        return getattr(left, "name", "")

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
        if table == "forecast_points" and "forecast_points.step_index" in text:
            return rows[0].step_index if rows else None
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
        if table == "forecast_runs":
            rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        elif table == "forecast_points":
            rows.sort(key=lambda p: p.step_index)
        elif table == "anomaly_runs":
            rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        elif table == "anomaly_events":
            rows.sort(key=lambda e: e.id)
            rows.sort(key=lambda e: e.detected_at, reverse=True)
        elif table == "ml_model_registry":
            rows.sort(key=lambda m: m.created_at, reverse=True)
            rows.sort(key=lambda m: m.model_key)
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
                org = org_map.get(m.organization_id)
                role = role_map.get(m.role_id)
                if (
                    m.organization_id == org_id
                    and m.user_id == user_id
                    and m.status == "active"
                    and org is not None
                    and org.is_active
                    and org.archived_at is None
                    and role is not None
                    and role.scope == "organization"
                ):
                    rows.append((m, org, role))
            return _FakeResult(rows)

        table = self._primary_table(stmt)
        if table == "forecast_points" and "group by" in text and "forecast_run_id" in text:
            rows = self._filter_rows(table, stmt)
            counts: dict[str, int] = {}
            for p in rows:
                counts[p.forecast_run_id] = counts.get(p.forecast_run_id, 0) + 1
            return _FakeResult(list(counts.items()))

        return _FakeResult([])


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


def _seed_role(db: Phase435FakeSession, code: str, perm_codes: list[str]) -> Role:
    role = Role(code=code, name=code.replace("_", " ").title(), scope="organization", is_system=False)
    db.add(role)
    existing = {p.code: p for p in db.permissions}
    for perm_code in perm_codes:
        perm = existing.get(perm_code)
        if perm is None:
            perm = Permission(code=perm_code, domain=perm_code.split(":")[0])
            db.add(perm)
            existing[perm_code] = perm
        db.add(RolePermission(role_id=role.id, permission_id=perm.id))
    return role


@pytest.fixture()
def seeded(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    get_settings.cache_clear()

    db = Phase435FakeSession()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    mgr_role = _seed_role(db, "operations_manager", [p[0] for p in OPERATIONS_MANAGER_PERMISSION_CATALOG])
    viewer_role = _seed_role(db, "analytics_viewer", ["analytics:read"])
    energy_only_role = _seed_role(db, "energy_only", ["energy:read"])

    org_a = Organization(name="Apex", slug="apex", is_active=True)
    org_b = Organization(name="Boreal", slug="boreal", is_active=True)
    db.add(org_a)
    db.add(org_b)

    fac_a1 = Facility(organization_id=org_a.id, name="Plant A1", code="A1", is_active=True)
    fac_a2 = Facility(organization_id=org_a.id, name="Plant A2", code="A2", is_active=True)
    fac_b1 = Facility(organization_id=org_b.id, name="Plant B1", code="B1", is_active=True)
    for f in (fac_a1, fac_a2, fac_b1):
        db.add(f)

    ds_a1 = Dataset(organization_id=org_a.id, facility_id=fac_a1.id, name="Jan A1", source_filename="a1.csv", category="combined", review_status="ready_for_analysis")
    ds_a2 = Dataset(organization_id=org_a.id, facility_id=fac_a2.id, name="Jan A2", source_filename="a2.csv", category="combined", review_status="ready_for_analysis")
    ds_b1 = Dataset(organization_id=org_b.id, facility_id=fac_b1.id, name="Jan B1", source_filename="b1.csv", category="combined", review_status="ready_for_analysis")
    eq_a1 = Equipment(organization_id=org_a.id, facility_id=fac_a1.id, name="CNC-1")
    eq_a2 = Equipment(organization_id=org_a.id, facility_id=fac_a2.id, name="Kiln-2")
    eq_b1 = Equipment(organization_id=org_b.id, facility_id=fac_b1.id, name="Press-B")
    for obj in (ds_a1, ds_a2, ds_b1, eq_a1, eq_a2, eq_b1):
        db.add(obj)

    rec_a1 = EnergyRecord(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        equipment_id=eq_a1.id,
        row_index=0,
        recorded_at=datetime(2026, 1, 10, 8, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("420.5000"),
        data_origin="observed_upload",
        energy_cost_origin="missing",
        is_disruption_event=False,
    )
    rec_a2 = EnergyRecord(
        organization_id=org_a.id,
        facility_id=fac_a2.id,
        dataset_id=ds_a2.id,
        equipment_id=eq_a2.id,
        row_index=0,
        recorded_at=datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("100.0000"),
        data_origin="observed_upload",
        energy_cost_origin="missing",
        is_disruption_event=False,
    )
    rec_b1 = EnergyRecord(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        dataset_id=ds_b1.id,
        equipment_id=eq_b1.id,
        row_index=0,
        recorded_at=datetime(2026, 1, 10, 8, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("900.0000"),
        data_origin="observed_upload",
        energy_cost_origin="missing",
        is_disruption_event=False,
    )
    for rec in (rec_a1, rec_a2, rec_b1):
        db.add(rec)

    global_fc_model = MlModelRegistry(
        organization_id=None,
        model_key="holt_linear",
        version="1.0.0",
        task_type="demand_forecast",
        algorithm_name="Holt Linear Exponential Smoothing",
        status="active",
        metrics_json={"rmse": 12.4},
    )
    org_a_anom_model = MlModelRegistry(
        organization_id=org_a.id,
        model_key="mad_zscore",
        version="1.0.0",
        task_type="anomaly_detection",
        algorithm_name="Modified Z-Score (MAD)",
        status="active",
    )
    org_b_fc_model = MlModelRegistry(
        organization_id=org_b.id,
        model_key="boreal_private_fc",
        version="2.0.0",
        task_type="demand_forecast",
        algorithm_name="Private Model",
        status="registered",
    )
    for m in (global_fc_model, org_a_anom_model, org_b_fc_model):
        db.add(m)

    alice = User(email="alice@apex.example", full_name="Alice", is_active=True, is_verified=True)
    bob = User(email="bob@apex.example", full_name="Bob", is_active=True, is_verified=True)
    eve = User(email="eve@apex.example", full_name="Eve", is_active=True, is_verified=True)
    carol = User(email="carol@boreal.example", full_name="Carol", is_active=True, is_verified=True)
    for u in (alice, bob, eve, carol):
        db.add(u)

    db.add(OrganizationMembership(organization_id=org_a.id, user_id=alice.id, role_id=mgr_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=bob.id, role_id=viewer_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=eve.id, role_id=energy_only_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_b.id, user_id=carol.id, role_id=mgr_role.id, status="active"))
    db.commit()

    with TestClient(app) as client:
        yield {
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
            "eq_a1": eq_a1,
            "eq_a2": eq_a2,
            "eq_b1": eq_b1,
            "rec_a1": rec_a1,
            "rec_a2": rec_a2,
            "rec_b1": rec_b1,
            "global_fc_model": global_fc_model,
            "org_a_anom_model": org_a_anom_model,
            "org_b_fc_model": org_b_fc_model,
            "alice": alice,
            "bob": bob,
            "eve": eve,
            "carol": carol,
        }
    get_settings.cache_clear()


def test_forecast_run_creation_points_filtering_and_ml_registry(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, fac_a2, ds_a1, global_fc_model, org_a_anom_model, org_b_fc_model, alice, bob = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["fac_a2"],
        seeded["ds_a1"], seeded["global_fc_model"], seeded["org_a_anom_model"], seeded["org_b_fc_model"],
        seeded["alice"], seeded["bob"],
    )
    base = f"/api/v1/organizations/{org_a.id}"
    hdrs_a = _auth(alice.id)
    hdrs_b_viewer = _auth(bob.id)

    # Read-only ML registry exposes global + Org A models, never Org B private model
    r_models = client.get(f"{base}/ml-models", headers=hdrs_b_viewer)
    assert r_models.status_code == 200
    model_ids = {m["id"] for m in r_models.json()["items"]}
    assert global_fc_model.id in model_ids
    assert org_a_anom_model.id in model_ids
    assert org_b_fc_model.id not in model_ids

    # Facility/dataset mismatch rejected
    assert client.post(
        f"{base}/forecasts/runs",
        headers=hdrs_a,
        json={"facility_id": fac_a2.id, "dataset_id": ds_a1.id, "horizon_steps": 3},
    ).status_code == 400

    # Wrong model task_type rejected
    r_task = client.post(
        f"{base}/forecasts/runs",
        headers=hdrs_a,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "model_registry_id": org_a_anom_model.id,
            "horizon_steps": 3,
        },
    )
    assert r_task.status_code == 400
    assert r_task.json()["error"]["code"] == "MODEL_TASK_MISMATCH"

    # Cross-tenant private model rejected with 404
    assert client.post(
        f"{base}/forecasts/runs",
        headers=hdrs_a,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "model_registry_id": org_b_fc_model.id,
            "horizon_steps": 3,
        },
    ).status_code == 404

    # Create running forecast run with inline points (preserving missing bounds as None on step 1)
    r_create = client.post(
        f"{base}/forecasts/runs",
        headers=hdrs_a,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "model_registry_id": global_fc_model.id,
            "method_name": "holt_linear",
            "result_origin": "statistical_engine",
            "status": "running",
            "interval_granularity": "daily",
            "horizon_steps": 4,
            "parameters_json": {"alpha": 0.4, "beta": 0.15},
            "summary_metrics_json": {"mae": 10.5, "rmse": 12.4, "mape": None},
            "points": [
                {
                    "step_index": 0,
                    "target_timestamp": "2026-01-11T00:00:00Z",
                    "predicted_value": "150.2500",
                    "lower_bound": "130.0000",
                    "upper_bound": "170.5000",
                    "is_peak_risk": True,
                    "peak_risk_level": "high",
                },
                {
                    "step_index": 1,
                    "target_timestamp": "2026-01-12T00:00:00Z",
                    "predicted_value": "155.0000",
                    "lower_bound": None,
                    "upper_bound": None,
                    "is_peak_risk": False,
                },
            ],
        },
    )
    assert r_create.status_code == 201, r_create.text
    run = r_create.json()
    run_id = run["id"]
    assert run["point_count"] == 2
    assert run["model"]["version"] == "1.0.0"
    assert run["summary_metrics_json"]["mape"] is None
    assert run["peak_risk_threshold_kw"] is None

    # Append remaining points (steps 2, 3)
    r_add = client.post(
        f"{base}/forecasts/runs/{run_id}/points",
        headers=hdrs_a,
        json={
            "points": [
                {
                    "step_index": 2,
                    "target_timestamp": "2026-01-13T00:00:00Z",
                    "predicted_value": "160.0000",
                },
                {
                    "step_index": 3,
                    "target_timestamp": "2026-01-14T00:00:00Z",
                    "predicted_value": "165.0000",
                },
            ]
        },
    )
    assert r_add.status_code == 201
    assert r_add.json()["persisted_count"] == 2
    assert r_add.json()["total_point_count"] == 4

    # Transition running -> completed succeeds; completed -> running rejected (409)
    r_upd = client.patch(
        f"{base}/forecasts/runs/{run_id}",
        headers=hdrs_a,
        json={"status": "completed"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["status"] == "completed"
    assert client.patch(
        f"{base}/forecasts/runs/{run_id}",
        headers=hdrs_a,
        json={"status": "running"},
    ).status_code == 409

    # Filtering & pagination on runs and points
    r_runs = client.get(
        f"{base}/forecasts/runs?facility_id={fac_a1.id}&dataset_id={ds_a1.id}&model_registry_id={global_fc_model.id}&status=completed",
        headers=hdrs_b_viewer,
    )
    assert r_runs.status_code == 200
    assert r_runs.json()["meta"]["total"] == 1
    assert r_runs.json()["items"][0]["point_count"] == 4

    r_pts_risk = client.get(
        f"{base}/forecasts/runs/{run_id}/points?is_peak_risk=true",
        headers=hdrs_b_viewer,
    )
    assert r_pts_risk.status_code == 200
    assert [p["step_index"] for p in r_pts_risk.json()["items"]] == [0]

    r_pts_page = client.get(
        f"{base}/forecasts/runs/{run_id}/points?page=2&page_size=2",
        headers=hdrs_b_viewer,
    )
    assert r_pts_page.status_code == 200
    assert [p["step_index"] for p in r_pts_page.json()["items"]] == [2, 3]
    assert r_pts_page.json()["meta"]["total"] == 4

    # Verify audit entries recorded
    actions = {a.action for a in db.audit_logs}
    assert {"forecast_run.created", "forecast_points.persisted", "forecast_run.updated"}.issubset(actions)


def test_forecast_point_prediction_bounds_and_injection_validation(seeded: dict[str, Any]) -> None:
    client, org_a, fac_a1, ds_a1, alice = (
        seeded["client"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"], seeded["alice"]
    )
    base = f"/api/v1/organizations/{org_a.id}/forecasts/runs"
    hdrs = _auth(alice.id)

    # Create a 3-step run and a failed run
    r_run = client.post(
        base,
        headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 3},
    )
    assert r_run.status_code == 201
    run_id = r_run.json()["id"]

    r_failed = client.post(
        base,
        headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 3, "status": "failed"},
    )
    assert r_failed.status_code == 201
    failed_id = r_failed.json()["id"]

    # upper_bound < lower_bound rejected
    assert client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100", "lower_bound": "120", "upper_bound": "80"}]},
    ).status_code == 422

    # lower_bound > predicted_value rejected
    assert client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100", "lower_bound": "105", "upper_bound": "120"}]},
    ).status_code == 422

    # upper_bound < predicted_value rejected
    assert client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100", "lower_bound": "80", "upper_bound": "95"}]},
    ).status_code == 422

    # Cross-run injection (forecast_run_id in point body) rejected
    assert client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [{"forecast_run_id": failed_id, "step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100"}]},
    ).status_code == 422

    # step_index >= horizon_steps rejected
    r_step = client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [{"step_index": 3, "target_timestamp": "2026-01-14T00:00:00Z", "predicted_value": "100"}]},
    )
    assert r_step.status_code == 400
    assert r_step.json()["error"]["code"] == "INVALID_STEP_INDEX"

    # Duplicate step_index in payload rejected (422)
    assert client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [
            {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100"},
            {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "101"},
        ]},
    ).status_code == 422

    # Persist step 0, then duplicate step 0 against DB rejected (409)
    assert client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100"}]},
    ).status_code == 201
    r_dup = client.post(
        f"{base}/{run_id}/points",
        headers=hdrs,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "102"}]},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "DUPLICATE_STEP_INDEX"

    # Cannot attach points to failed run (409)
    r_fail_pts = client.post(
        f"{base}/{failed_id}/points",
        headers=hdrs,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100"}]},
    )
    assert r_fail_pts.status_code == 409
    assert r_fail_pts.json()["error"]["code"] == "RUN_NOT_ACCEPTING_RESULTS"


def test_anomaly_run_events_review_and_parent_consistency(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, ds_a1, eq_a1, eq_a2, rec_a1, rec_a2, rec_b1, org_a_anom_model, alice, bob = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"],
        seeded["eq_a1"], seeded["eq_a2"], seeded["rec_a1"], seeded["rec_a2"], seeded["rec_b1"],
        seeded["org_a_anom_model"], seeded["alice"], seeded["bob"],
    )
    base = f"/api/v1/organizations/{org_a.id}/anomalies"
    hdrs = _auth(alice.id)
    hdrs_v = _auth(bob.id)

    # Inline anomaly_count mismatch rejected (422)
    assert client.post(
        f"{base}/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "anomaly_count": 2,
            "events": [{
                "detected_at": "2026-01-10T08:00:00Z",
                "observed_value": "420.5000",
            }],
        },
    ).status_code == 422

    # Cross-dataset EnergyRecord rejected (400)
    r_bad_rec = client.post(
        f"{base}/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "events": [{
                "energy_record_id": rec_a2.id,
                "detected_at": "2026-01-10T08:00:00Z",
                "observed_value": "100.0000",
            }],
        },
    )
    assert r_bad_rec.status_code == 400
    assert r_bad_rec.json()["error"]["code"] == "ENERGY_RECORD_DATASET_MISMATCH"

    # Cross-tenant EnergyRecord rejected (404)
    assert client.post(
        f"{base}/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "events": [{
                "energy_record_id": rec_b1.id,
                "detected_at": "2026-01-10T08:00:00Z",
                "observed_value": "900.0000",
            }],
        },
    ).status_code == 404

    # Cross-facility Equipment rejected (400)
    r_bad_eq = client.post(
        f"{base}/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "events": [{
                "equipment_id": eq_a2.id,
                "detected_at": "2026-01-10T08:00:00Z",
                "observed_value": "100.0000",
            }],
        },
    )
    assert r_bad_eq.status_code == 400
    assert r_bad_eq.json()["error"]["code"] == "EQUIPMENT_FACILITY_MISMATCH"

    # Create valid run with 1 high spike + 1 low drop (negative deviation_pct allowed, missing expected preserved)
    r_create = client.post(
        f"{base}/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "model_registry_id": org_a_anom_model.id,
            "method_name": "mad_zscore",
            "sensitivity_threshold": "2.5000",
            "events": [
                {
                    "energy_record_id": rec_a1.id,
                    "equipment_id": eq_a1.id,
                    "detected_at": "2026-01-10T08:00:00Z",
                    "observed_value": "420.5000",
                    "expected_value": "150.0000",
                    "deviation_score": "3.8500",
                    "deviation_pct": "180.3333",
                    "severity": "High",
                    "direction": "high",
                },
                {
                    "detected_at": "2026-01-11T09:00:00Z",
                    "observed_value": "0.0000",
                    "expected_value": None,
                    "deviation_score": None,
                    "deviation_pct": "-100.0000",
                    "severity": "Moderate",
                    "direction": "low",
                },
            ],
        },
    )
    assert r_create.status_code == 201, r_create.text
    run = r_create.json()
    run_id = run["id"]
    assert run["anomaly_count"] == 2
    assert run["model"]["model_key"] == "mad_zscore"

    # Fetch events for run, verify missing values preserved as None and reviewed_at is None
    r_evs = client.get(f"{base}/runs/{run_id}/events", headers=hdrs_v)
    assert r_evs.status_code == 200
    evs = r_evs.json()["items"]
    assert len(evs) == 2
    low_ev = next(e for e in evs if e["direction"] == "low")
    high_ev = next(e for e in evs if e["direction"] == "high")
    assert low_ev["expected_value"] is None
    assert low_ev["deviation_score"] is None
    assert Decimal(low_ev["deviation_pct"]) == Decimal("-100.0000")
    assert high_ev["reviewed_at"] is None

    # Cannot mutate detection measurements during review (422)
    assert client.patch(
        f"{base}/events/{high_ev['id']}",
        headers=hdrs,
        json={"observed_value": "10.0000"},
    ).status_code == 422

    # Valid operator review stamps reviewed_by_user_id and reviewed_at
    r_rev = client.patch(
        f"{base}/events/{high_ev['id']}",
        headers=hdrs,
        json={"classification": "Equipment Issue", "review_notes": "Bearing overheating observed."},
    )
    assert r_rev.status_code == 200
    reviewed = r_rev.json()
    assert reviewed["classification"] == "Equipment Issue"
    assert reviewed["reviewed_by_user_id"] == alice.id
    assert reviewed["reviewed_at"] is not None

    # Cross-run event filters (dataset_id, facility_id, severity, classification, reviewed, date range)
    r_flt = client.get(
        f"{base}/events?dataset_id={ds_a1.id}&facility_id={fac_a1.id}&severity=High&classification=Equipment+Issue&reviewed=true",
        headers=hdrs_v,
    )
    assert r_flt.status_code == 200
    assert r_flt.json()["meta"]["total"] == 1
    assert r_flt.json()["items"][0]["id"] == high_ev["id"]

    # Unreviewed filter returns only the low drop event
    r_unrev = client.get(f"{base}/events?reviewed=false", headers=hdrs_v)
    assert r_unrev.status_code == 200
    assert [e["id"] for e in r_unrev.json()["items"]] == [low_ev["id"]]

    assert {"anomaly_run.created", "anomaly_events.persisted", "anomaly_event.reviewed"}.issubset(
        {a.action for a in db.audit_logs}
    )


def test_bounded_batch_insertion_for_forecast_points_and_anomaly_events(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, ds_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"], seeded["alice"]
    )
    hdrs = _auth(alice.id)
    start = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)

    # 620 forecast points -> flushed in [500, 120]
    fc_run = client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 620, "interval_granularity": "hourly"},
    ).json()
    db.batch_flush_sizes.clear()
    points_payload = [
        {
            "step_index": i,
            "target_timestamp": (start + timedelta(hours=i)).isoformat(),
            "predicted_value": str(100 + (i % 15)),
        }
        for i in range(620)
    ]
    r_fc_batch = client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs/{fc_run['id']}/points",
        headers=hdrs,
        json={"points": points_payload},
    )
    assert r_fc_batch.status_code == 201
    assert r_fc_batch.json()["persisted_count"] == 620
    assert db.batch_flush_sizes == [PERSIST_BATCH_SIZE, 120]

    # 550 anomaly events -> flushed in [500, 50]
    an_run = client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id},
    ).json()
    db.batch_flush_sizes.clear()
    events_payload = [
        {
            "detected_at": (start + timedelta(hours=i)).isoformat(),
            "observed_value": str(200 + (i % 5)),
            "severity": "Moderate",
            "direction": "high",
        }
        for i in range(550)
    ]
    r_an_batch = client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs/{an_run['id']}/events",
        headers=hdrs,
        json={"events": events_payload},
    )
    assert r_an_batch.status_code == 201
    assert r_an_batch.json()["persisted_count"] == 550
    assert r_an_batch.json()["anomaly_count"] == 550
    assert db.batch_flush_sizes == [PERSIST_BATCH_SIZE, 50]


def test_cross_tenant_isolation_and_rbac_permissions(seeded: dict[str, Any]) -> None:
    client, org_a, org_b, fac_a1, ds_a1, alice, bob, eve, carol = (
        seeded["client"], seeded["org_a"], seeded["org_b"], seeded["fac_a1"], seeded["ds_a1"],
        seeded["alice"], seeded["bob"], seeded["eve"], seeded["carol"],
    )
    fc_run_id = client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs",
        headers=_auth(alice.id),
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 2},
    ).json()["id"]
    an_run_id = client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        headers=_auth(alice.id),
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "events": [{"detected_at": "2026-01-10T08:00:00Z", "observed_value": "300.0000"}],
        },
    ).json()["id"]
    ev_id = client.get(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs/{an_run_id}/events",
        headers=_auth(alice.id),
    ).json()["items"][0]["id"]

    # Org B (Carol) cannot read or mutate Org A runs, points, or events (404)
    hdrs_b = _auth(carol.id)
    assert client.get(f"/api/v1/organizations/{org_b.id}/forecasts/runs/{fc_run_id}", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/forecasts/runs/{fc_run_id}/points", headers=hdrs_b).status_code == 404
    assert client.post(
        f"/api/v1/organizations/{org_b.id}/forecasts/runs/{fc_run_id}/points",
        headers=hdrs_b,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "10"}]},
    ).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/anomalies/runs/{an_run_id}", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/anomalies/runs/{an_run_id}/events", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/anomalies/events/{ev_id}", headers=hdrs_b).status_code == 404
    assert client.patch(
        f"/api/v1/organizations/{org_b.id}/anomalies/events/{ev_id}",
        headers=hdrs_b,
        json={"classification": "Meter Issue"},
    ).status_code == 404

    # Analytics viewer (Bob) can read but cannot write (403)
    hdrs_bob = _auth(bob.id)
    assert client.get(f"/api/v1/organizations/{org_a.id}/forecasts/runs", headers=hdrs_bob).status_code == 200
    assert client.get(f"/api/v1/organizations/{org_a.id}/anomalies/events", headers=hdrs_bob).status_code == 200
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs",
        headers=hdrs_bob,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 2},
    ).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        headers=hdrs_bob,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id},
    ).status_code == 403
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/anomalies/events/{ev_id}",
        headers=hdrs_bob,
        json={"classification": "Meter Issue"},
    ).status_code == 403

    # User without analytics:read (Eve) gets 403 on all read endpoints
    hdrs_eve = _auth(eve.id)
    assert client.get(f"/api/v1/organizations/{org_a.id}/ml-models", headers=hdrs_eve).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/forecasts/runs", headers=hdrs_eve).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/anomalies/runs", headers=hdrs_eve).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/anomalies/events", headers=hdrs_eve).status_code == 403


def test_transactional_rollback_on_commit_failure(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, ds_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"], seeded["alice"]
    )
    hdrs = _auth(alice.id)

    # ForecastRun + inline ForecastPoints rollback together
    runs_before, pts_before, audit_before = len(db.forecast_runs), len(db.forecast_points), len(db.audit_logs)
    db.fail_on_commit = RuntimeError("Simulated forecast commit failure")
    r_fc = client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "horizon_steps": 2,
            "points": [
                {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100"},
                {"step_index": 1, "target_timestamp": "2026-01-12T00:00:00Z", "predicted_value": "110"},
            ],
        },
    )
    assert r_fc.status_code == 500
    assert db.rollbacks == 1
    assert len(db.forecast_runs) == runs_before
    assert len(db.forecast_points) == pts_before
    assert len(db.audit_logs) == audit_before

    # AnomalyRun + inline AnomalyEvents rollback together
    an_runs_before, an_evs_before, audit_before = len(db.anomaly_runs), len(db.anomaly_events), len(db.audit_logs)
    db.fail_on_commit = RuntimeError("Simulated anomaly commit failure")
    r_an = client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "events": [{"detected_at": "2026-01-10T08:00:00Z", "observed_value": "300"}],
        },
    )
    assert r_an.status_code == 500
    assert db.rollbacks == 2
    assert len(db.anomaly_runs) == an_runs_before
    assert len(db.anomaly_events) == an_evs_before
    assert len(db.audit_logs) == audit_before


def test_forecast_invalid_intervals_horizon_and_null_status_validation(seeded: dict[str, Any]) -> None:
    client, org_a, fac_a1, ds_a1, alice, bob = (
        seeded["client"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"], seeded["alice"], seeded["bob"]
    )
    base = f"/api/v1/organizations/{org_a.id}/forecasts/runs"
    hdrs = _auth(alice.id)
    hdrs_v = _auth(bob.id)

    # Unsupported interval granularity ("monthly" not in FORECAST_INTERVALS)
    assert client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 3, "interval_granularity": "monthly"},
    ).status_code == 422

    # Invalid horizon values (0, negative, > 5000)
    for bad_horizon in (0, -5, 5001):
        assert client.post(
            base, headers=hdrs,
            json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": bad_horizon},
        ).status_code == 422

    # Non-positive peak_risk_threshold_kw rejected
    assert client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 3, "peak_risk_threshold_kw": "0"},
    ).status_code == 422

    # status='failed' with inline points rejected
    assert client.post(
        base, headers=hdrs,
        json={
            "facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 2, "status": "failed",
            "points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "50"}],
        },
    ).status_code == 422

    # Create valid run preserving NULL metadata fields
    r_run = client.post(
        base, headers=hdrs,
        json={
            "facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 2,
            "method_name": "moving_average", "target_metric": "demand_kw",
            "interval_granularity": "weekly", "status": "running",
            "points": [
                {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "100.0000"},
                {"step_index": 1, "target_timestamp": "2026-01-18T00:00:00Z", "predicted_value": "110.0000"},
            ],
        },
    )
    assert r_run.status_code == 201
    run = r_run.json()
    assert run["parameters_json"] is None
    assert run["summary_metrics_json"] is None
    assert run["peak_risk_threshold_kw"] is None

    # Negative predicted_value / lower_bound / upper_bound and organization_id injection rejected
    for bad_pt in (
        {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "-1"},
        {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "10", "lower_bound": "-1"},
        {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "10", "upper_bound": "-1"},
        {"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "10", "organization_id": org_a.id},
    ):
        assert client.post(f"{base}/{run['id']}/points", headers=hdrs, json={"points": [bad_pt]}).status_code == 422

    # Explicit null status rejected on PATCH (422)
    assert client.patch(f"{base}/{run['id']}", headers=hdrs, json={"status": None}).status_code == 422

    # Filters: interval_granularity, method_name, target_metric, and ForecastPoint date window
    assert client.get(
        f"{base}?interval_granularity=weekly&method_name=moving_average&target_metric=demand_kw",
        headers=hdrs_v,
    ).json()["meta"]["total"] == 1
    assert client.get(
        f"{base}?start_at=2026-02-01T00:00:00Z&end_at=2026-01-01T00:00:00Z",
        headers=hdrs_v,
    ).status_code == 400
    r_pt_win = client.get(
        f"{base}/{run['id']}/points?start_at=2026-01-15T00:00:00Z&end_at=2026-01-20T00:00:00Z",
        headers=hdrs_v,
    )
    assert r_pt_win.status_code == 200
    assert [p["step_index"] for p in r_pt_win.json()["items"]] == [1]
    assert r_pt_win.json()["items"][0]["lower_bound"] is None
    assert r_pt_win.json()["items"][0]["upper_bound"] is None
    assert r_pt_win.json()["items"][0]["peak_risk_level"] is None


def test_anomaly_invalid_models_review_restrictions_and_lifecycle(seeded: dict[str, Any]) -> None:
    client, org_a, fac_a1, ds_a1, eq_a1, global_fc_model, org_b_fc_model, alice, bob = (
        seeded["client"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"], seeded["eq_a1"],
        seeded["global_fc_model"], seeded["org_b_fc_model"], seeded["alice"], seeded["bob"],
    )
    base = f"/api/v1/organizations/{org_a.id}/anomalies"
    hdrs = _auth(alice.id)
    hdrs_v = _auth(bob.id)

    # Wrong task_type, cross-tenant private model, and non-existent model ID rejected
    r_wrong = client.post(
        f"{base}/runs", headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "model_registry_id": global_fc_model.id},
    )
    assert r_wrong.status_code == 400
    assert r_wrong.json()["error"]["code"] == "MODEL_TASK_MISMATCH"
    assert client.post(
        f"{base}/runs", headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "model_registry_id": org_b_fc_model.id},
    ).status_code == 404
    assert client.post(
        f"{base}/runs", headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "model_registry_id": str(uuid.uuid4())},
    ).status_code == 404

    # Running anomaly run without inline events cannot claim non-zero anomaly_count
    assert client.post(
        f"{base}/runs", headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "status": "running", "anomaly_count": 5},
    ).status_code == 422

    # Failed run with inline events rejected; appending to failed run rejected (409)
    assert client.post(
        f"{base}/runs", headers=hdrs,
        json={
            "facility_id": fac_a1.id, "dataset_id": ds_a1.id, "status": "failed",
            "events": [{"detected_at": "2026-01-10T08:00:00Z", "observed_value": "100"}],
        },
    ).status_code == 422
    failed_id = client.post(
        f"{base}/runs", headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "status": "failed"},
    ).json()["id"]
    assert client.post(
        f"{base}/runs/{failed_id}/events", headers=hdrs,
        json={"events": [{"detected_at": "2026-01-10T08:00:00Z", "observed_value": "100"}]},
    ).status_code == 409

    # Cross-run & org injection on AnomalyEventInput rejected (422)
    run = client.post(
        f"{base}/runs", headers=hdrs,
        json={
            "facility_id": fac_a1.id, "dataset_id": ds_a1.id, "status": "completed",
            "method_name": "z_score",
            "events": [{
                "equipment_id": eq_a1.id,
                "detected_at": "2026-01-10T08:00:00Z",
                "observed_value": "450.0000",
                "direction": "high",
                "severity": "High",
            }],
        },
    ).json()
    run_id = run["id"]
    assert run["sensitivity_threshold"] is None
    assert client.post(
        f"{base}/runs/{run_id}/events", headers=hdrs,
        json={"events": [{"anomaly_run_id": failed_id, "detected_at": "2026-01-10T08:00:00Z", "observed_value": "100"}]},
    ).status_code == 422
    assert client.post(
        f"{base}/runs/{run_id}/events", headers=hdrs,
        json={"events": [{"organization_id": org_a.id, "detected_at": "2026-01-10T08:00:00Z", "observed_value": "100"}]},
    ).status_code == 422

    # Completed run cannot revert to running; explicit status=null rejected
    assert client.patch(f"{base}/runs/{run_id}", headers=hdrs, json={"status": "running"}).status_code == 409
    assert client.patch(f"{base}/runs/{run_id}", headers=hdrs, json={"status": None}).status_code == 422

    # Protected review fields, empty body, and explicit classification=null rejected
    ev_id = client.get(f"{base}/runs/{run_id}/events", headers=hdrs_v).json()["items"][0]["id"]
    for bad_review in (
        {},
        {"classification": None},
        {"severity": "Low"},
        {"direction": "low"},
        {"deviation_score": "1.0"},
        {"detected_at": "2026-01-11T00:00:00Z"},
        {"energy_record_id": str(uuid.uuid4())},
        {"organization_id": org_a.id},
        {"anomaly_run_id": failed_id},
    ):
        assert client.patch(f"{base}/events/{ev_id}", headers=hdrs, json=bad_review).status_code == 422

    # Additional filters: AnomalyRun status/method, AnomalyEvent direction/equipment/run_status/date
    assert client.get(f"{base}/runs?method_name=z_score&status=completed", headers=hdrs_v).json()["meta"]["total"] == 1
    assert client.get(
        f"{base}/events?direction=high&equipment_id={eq_a1.id}&run_status=completed"
        "&start_at=2026-01-10T00:00:00Z&end_at=2026-01-10T23:59:59Z",
        headers=hdrs_v,
    ).json()["meta"]["total"] == 1


def test_additional_cross_tenant_filters_and_unauthenticated_guards(seeded: dict[str, Any]) -> None:
    client, org_a, org_b, fac_a1, fac_b1, ds_a1, ds_b1, eq_b1, org_b_fc_model, alice, bob, eve, carol = (
        seeded["client"], seeded["org_a"], seeded["org_b"], seeded["fac_a1"], seeded["fac_b1"],
        seeded["ds_a1"], seeded["ds_b1"], seeded["eq_b1"], seeded["org_b_fc_model"],
        seeded["alice"], seeded["bob"], seeded["eve"], seeded["carol"],
    )
    # Unauthenticated calls rejected (401)
    assert client.get(f"/api/v1/organizations/{org_a.id}/forecasts/runs").status_code == 401
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id},
    ).status_code == 401

    fc_run_id = client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs",
        headers=_auth(alice.id),
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 2},
    ).json()["id"]
    an_run_id = client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        headers=_auth(alice.id),
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "status": "running"},
    ).json()["id"]

    # Cross-tenant PATCH / POST / query filter probes rejected (404)
    hdrs_a, hdrs_b = _auth(alice.id), _auth(carol.id)
    assert client.patch(f"/api/v1/organizations/{org_b.id}/forecasts/runs/{fc_run_id}", headers=hdrs_b, json={"status": "completed"}).status_code == 404
    assert client.patch(f"/api/v1/organizations/{org_b.id}/anomalies/runs/{an_run_id}", headers=hdrs_b, json={"status": "completed"}).status_code == 404
    assert client.post(
        f"/api/v1/organizations/{org_b.id}/anomalies/runs/{an_run_id}/events",
        headers=hdrs_b,
        json={"events": [{"detected_at": "2026-01-10T08:00:00Z", "observed_value": "100"}]},
    ).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_a.id}/forecasts/runs?facility_id={fac_b1.id}", headers=hdrs_a).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_a.id}/forecasts/runs?dataset_id={ds_b1.id}", headers=hdrs_a).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_a.id}/forecasts/runs?model_registry_id={org_b_fc_model.id}", headers=hdrs_a).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_a.id}/anomalies/events?equipment_id={eq_b1.id}", headers=hdrs_a).status_code == 404
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs",
        headers=hdrs_a,
        json={"facility_id": fac_b1.id, "dataset_id": ds_b1.id, "horizon_steps": 2},
    ).status_code == 404

    # Read-only viewer (Bob) denied on PATCH and batch POST (403); Eve denied on POST (403)
    hdrs_bob, hdrs_eve = _auth(bob.id), _auth(eve.id)
    assert client.patch(f"/api/v1/organizations/{org_a.id}/forecasts/runs/{fc_run_id}", headers=hdrs_bob, json={"status": "completed"}).status_code == 403
    assert client.patch(f"/api/v1/organizations/{org_a.id}/anomalies/runs/{an_run_id}", headers=hdrs_bob, json={"status": "completed"}).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs/{fc_run_id}/points",
        headers=hdrs_bob,
        json={"points": [{"step_index": 0, "target_timestamp": "2026-01-11T00:00:00Z", "predicted_value": "10"}]},
    ).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs/{an_run_id}/events",
        headers=hdrs_bob,
        json={"events": [{"detected_at": "2026-01-10T08:00:00Z", "observed_value": "10"}]},
    ).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/forecasts/runs",
        headers=hdrs_eve,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 2},
    ).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        headers=hdrs_eve,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id},
    ).status_code == 403


def test_multi_batch_append_and_review_commit_failure_rollbacks(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, ds_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"], seeded["alice"]
    )
    hdrs = _auth(alice.id)
    start = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)

    # Create running anomaly run (anomaly_count=0)
    run_id = client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "status": "running"},
    ).json()["id"]

    # Simulate mid-batch flush failure on batch 2 (after batch 1 of 500 events flushed)
    evs_before, audit_before = len(db.anomaly_events), len(db.audit_logs)
    events_payload = [
        {"detected_at": (start + timedelta(hours=i)).isoformat(), "observed_value": str(150 + (i % 7))}
        for i in range(550)
    ]
    db._flush_call_count = 0
    db.fail_on_flush_call = 2
    r_mid = client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs/{run_id}/events",
        headers=hdrs,
        json={"events": events_payload},
    )
    assert r_mid.status_code == 500
    assert db.rollbacks >= 1
    assert len(db.anomaly_events) == evs_before
    assert len(db.audit_logs) == audit_before
    assert client.get(f"/api/v1/organizations/{org_a.id}/anomalies/runs/{run_id}", headers=hdrs).json()["anomaly_count"] == 0

    # Persist 1 valid event, then verify review commit failure rolls back review state & audit
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/anomalies/runs/{run_id}/events",
        headers=hdrs,
        json={"events": [{"detected_at": "2026-01-10T08:00:00Z", "observed_value": "250.0000"}]},
    ).status_code == 201
    ev_id = client.get(f"/api/v1/organizations/{org_a.id}/anomalies/runs/{run_id}/events", headers=hdrs).json()["items"][0]["id"]
    audit_before_rev = len(db.audit_logs)
    db.fail_on_commit = RuntimeError("Simulated review commit failure")
    r_rev = client.patch(
        f"/api/v1/organizations/{org_a.id}/anomalies/events/{ev_id}",
        headers=hdrs,
        json={"classification": "Grid Disruption", "review_notes": "Should roll back"},
    )
    assert r_rev.status_code == 500
    ev_after = client.get(f"/api/v1/organizations/{org_a.id}/anomalies/events/{ev_id}", headers=hdrs).json()
    assert ev_after["classification"] == "Unclassified"
    assert ev_after["review_notes"] is None
    assert ev_after["reviewed_by_user_id"] is None
    assert ev_after["reviewed_at"] is None
    assert len(db.audit_logs) == audit_before_rev
