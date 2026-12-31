"""Automated mocked-session tests for Phase 4.3.6 Production Orders, Queue & Scheduling Persistence APIs.

Uses dependency-overridden in-memory fake sessions (zero database connections and zero
external services).
"""

from __future__ import annotations

from collections.abc import Iterator
import copy
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import create_app
from app.models.analytics import ForecastRun
from app.models.energy import Dataset, Equipment, ProductionShift
from app.models.identity import (
    Facility,
    Organization,
    OrganizationMembership,
    Permission,
    Role,
    RolePermission,
    User,
)
from app.models.production import ProductionOrder, ProductionQueueItem
from app.models.reporting import AuditLog
from app.models.scheduling import (
    BusinessImpactComparison,
    ScheduleAlternative,
    ScheduleRun,
    ScheduleSlot,
)
from app.services.auth_service import OPERATIONS_MANAGER_PERMISSION_CATALOG
from app.services.scheduling_service import PERSIST_BATCH_SIZE

TEST_JWT_SECRET = "test_only_production_scheduling_key_0123456789abcdef0123456789abcdef"


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


class Phase436FakeSession:
    """In-memory SQLAlchemy Session double supporting Phase 4.3.6 persistence workflows."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.roles: list[Role] = []
        self.permissions: list[Permission] = []
        self.role_permissions: list[RolePermission] = []
        self.organizations: list[Organization] = []
        self.facilities: list[Facility] = []
        self.memberships: list[OrganizationMembership] = []
        self.equipment: list[Equipment] = []
        self.shifts: list[ProductionShift] = []
        self.datasets: list[Dataset] = []
        self.forecast_runs: list[ForecastRun] = []
        self.production_orders: list[ProductionOrder] = []
        self.production_queue_items: list[ProductionQueueItem] = []
        self.schedule_runs: list[ScheduleRun] = []
        self.schedule_alternatives: list[ScheduleAlternative] = []
        self.schedule_slots: list[ScheduleSlot] = []
        self.impact_comparisons: list[BusinessImpactComparison] = []
        self.audit_logs: list[AuditLog] = []
        self._pending_adds: list[tuple[list[Any], Any]] = []
        self._pending_deletes: list[tuple[list[Any], Any]] = []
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
            (ProductionShift, self.shifts),
            (Dataset, self.datasets),
            (ForecastRun, self.forecast_runs),
            (ProductionOrder, self.production_orders),
            (ProductionQueueItem, self.production_queue_items),
            (ScheduleRun, self.schedule_runs),
            (ScheduleAlternative, self.schedule_alternatives),
            (ScheduleSlot, self.schedule_slots),
            (BusinessImpactComparison, self.impact_comparisons),
            (AuditLog, self.audit_logs),
        )
        for cls, bucket in mapping:
            if isinstance(obj, cls):
                return bucket
        return None

    def _all_mutable_objects(self) -> list[Any]:
        return (
            self.production_orders
            + self.production_queue_items
            + self.schedule_runs
            + self.schedule_alternatives
            + self.schedule_slots
            + self.impact_comparisons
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

    def delete(self, obj: Any) -> None:
        bucket = self._bucket_for(obj)
        if bucket is not None and obj in bucket:
            bucket.remove(obj)
            self._pending_deletes.append((bucket, obj))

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
        self._pending_deletes.clear()
        self._take_snapshots()
        self.commits += 1

    def rollback(self) -> None:
        self._batch_buffer_count = 0
        while self._pending_adds:
            bucket, obj = self._pending_adds.pop()
            if obj in bucket:
                bucket.remove(obj)
        while self._pending_deletes:
            bucket, obj = self._pending_deletes.pop()
            if obj not in bucket:
                bucket.append(obj)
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
        if op_name == "ne":
            return attr != val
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
            "production_shifts": self.shifts,
            "datasets": self.datasets,
            "forecast_runs": self.forecast_runs,
            "production_orders": self.production_orders,
            "production_queue_items": self.production_queue_items,
            "schedule_runs": self.schedule_runs,
            "schedule_alternatives": self.schedule_alternatives,
            "schedule_slots": self.schedule_slots,
            "business_impact_comparisons": self.impact_comparisons,
            "audit_logs": self.audit_logs,
        }
        return list(buckets.get(table, []))

    def _filter_rows(self, table: str, stmt: Any) -> list[Any]:
        rows = self._bucket_by_name(table)
        criteria = getattr(stmt, "_where_criteria", ())
        for criterion in criteria:
            rows = [r for r in rows if self._matches_criterion(r, table, criterion)]

        text = str(stmt).lower()
        if table == "business_impact_comparisons" and "join schedule_runs" in text:
            run_map = {r.id: r for r in self.schedule_runs}
            filtered: list[Any] = []
            for comp in rows:
                run = run_map.get(comp.schedule_run_id)
                if run is None:
                    continue
                if all(self._matches_criterion(run, "schedule_runs", c) for c in criteria):
                    filtered.append(comp)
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
        if table == "production_queue_items" and "max(" in text and "queue_position" in text:
            return max((r.queue_position for r in rows), default=None)
        if table == "schedule_slots" and "schedule_slots.sequence_index" in text:
            return rows[0].sequence_index if rows else None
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
        if table == "production_orders":
            rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        elif table == "production_queue_items":
            rows.sort(key=lambda r: (r.queue_position, r.created_at, r.id))
        elif table == "schedule_runs":
            rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        elif table == "schedule_alternatives":
            rows.sort(key=lambda a: (not a.is_recommended, a.strategy_key))
        elif table == "schedule_slots":
            rows.sort(key=lambda s: (s.strategy_key, s.sequence_index))
        elif table == "business_impact_comparisons":
            rows.sort(key=lambda c: (c.created_at, c.id), reverse=True)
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
        if table in ("schedule_alternatives", "business_impact_comparisons") and "group by" in text:
            rows = self._filter_rows(table, stmt)
            counts: dict[str, int] = {}
            for r in rows:
                counts[r.schedule_run_id] = counts.get(r.schedule_run_id, 0) + 1
            return _FakeResult(list(counts.items()))

        if table == "schedule_slots":
            rows = self._filter_rows(table, stmt)
            if "group by" in text and "alternative_id" in text:
                counts: dict[str, int] = {}
                for s in rows:
                    if s.alternative_id is not None:
                        counts[s.alternative_id] = counts.get(s.alternative_id, 0) + 1
                return _FakeResult(list(counts.items()))
            if "group by" in text and "schedule_run_id" in text:
                counts = {}
                for s in rows:
                    counts[s.schedule_run_id] = counts.get(s.schedule_run_id, 0) + 1
                return _FakeResult(list(counts.items()))
            if "strategy_key" in text and "sequence_index" in text:
                return _FakeResult([(s.strategy_key, s.sequence_index) for s in rows])

        return _FakeResult([])


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


def _seed_role(db: Phase436FakeSession, code: str, perm_codes: list[str]) -> Role:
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

    db = Phase436FakeSession()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    mgr_role = _seed_role(db, "operations_manager", [p[0] for p in OPERATIONS_MANAGER_PERMISSION_CATALOG])
    viewer_role = _seed_role(db, "ops_viewer", ["production:read", "scheduling:read"])
    no_ops_role = _seed_role(db, "energy_only", ["energy:read"])

    org_a = Organization(name="Apex", slug="apex", is_active=True)
    org_b = Organization(name="Boreal", slug="boreal", is_active=True)
    db.add(org_a)
    db.add(org_b)

    fac_a1 = Facility(organization_id=org_a.id, name="Plant A1", code="A1", is_active=True)
    fac_a2 = Facility(organization_id=org_a.id, name="Plant A2", code="A2", is_active=True)
    fac_b1 = Facility(organization_id=org_b.id, name="Plant B1", code="B1", is_active=True)
    for f in (fac_a1, fac_a2, fac_b1):
        db.add(f)

    eq_a1 = Equipment(organization_id=org_a.id, facility_id=fac_a1.id, name="CNC-1")
    eq_a2 = Equipment(organization_id=org_a.id, facility_id=fac_a2.id, name="Kiln-2")
    eq_b1 = Equipment(organization_id=org_b.id, facility_id=fac_b1.id, name="Press-B")
    sh_a1 = ProductionShift(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="Morning",
        start_time=time(6, 0),
        end_time=time(14, 0),
    )
    sh_a2 = ProductionShift(
        organization_id=org_a.id,
        facility_id=fac_a2.id,
        name="Morning A2",
        start_time=time(6, 0),
        end_time=time(14, 0),
    )
    ds_a1 = Dataset(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="Jan A1",
        source_filename="a1.csv",
        category="combined",
        review_status="ready_for_analysis",
    )
    ds_a2 = Dataset(
        organization_id=org_a.id,
        facility_id=fac_a2.id,
        name="Jan A2",
        source_filename="a2.csv",
        category="combined",
        review_status="ready_for_analysis",
    )
    fc_a1 = ForecastRun(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        horizon_steps=24,
    )
    fc_b1 = ForecastRun(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        dataset_id=ds_a1.id,
        horizon_steps=24,
    )
    for obj in (eq_a1, eq_a2, eq_b1, sh_a1, sh_a2, ds_a1, ds_a2, fc_a1, fc_b1):
        db.add(obj)

    alice = User(email="alice@apex.example", full_name="Alice", is_active=True, is_verified=True)
    bob = User(email="bob@apex.example", full_name="Bob", is_active=True, is_verified=True)
    eve = User(email="eve@apex.example", full_name="Eve", is_active=True, is_verified=True)
    carol = User(email="carol@boreal.example", full_name="Carol", is_active=True, is_verified=True)
    for u in (alice, bob, eve, carol):
        db.add(u)

    db.add(OrganizationMembership(organization_id=org_a.id, user_id=alice.id, role_id=mgr_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=bob.id, role_id=viewer_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=eve.id, role_id=no_ops_role.id, status="active"))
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
            "eq_a1": eq_a1,
            "eq_a2": eq_a2,
            "eq_b1": eq_b1,
            "sh_a1": sh_a1,
            "sh_a2": sh_a2,
            "ds_a1": ds_a1,
            "ds_a2": ds_a2,
            "fc_a1": fc_a1,
            "fc_b1": fc_b1,
            "alice": alice,
            "bob": bob,
            "eve": eve,
            "carol": carol,
        }
    get_settings.cache_clear()


def test_production_order_crud_validation_and_archive(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, fac_a2, eq_a1, eq_a2, eq_b1, ds_a1, ds_a2, alice, bob = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["fac_a2"],
        seeded["eq_a1"], seeded["eq_a2"], seeded["eq_b1"], seeded["ds_a1"], seeded["ds_a2"],
        seeded["alice"], seeded["bob"],
    )
    base = f"/api/v1/organizations/{org_a.id}/production/orders"
    hdrs = _auth(alice.id)
    hdrs_v = _auth(bob.id)

    # Cross-facility equipment rejected (400)
    r_bad_eq = client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "equipment_id": eq_a2.id, "order_code": "PO-BAD1", "name": "Bad Eq"},
    )
    assert r_bad_eq.status_code == 400
    assert r_bad_eq.json()["error"]["code"] == "EQUIPMENT_FACILITY_MISMATCH"

    # Cross-tenant equipment rejected (404)
    assert client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "equipment_id": eq_b1.id, "order_code": "PO-BAD2", "name": "Foreign Eq"},
    ).status_code == 404

    # Cross-facility dataset rejected (400)
    assert client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "source_dataset_id": ds_a2.id, "order_code": "PO-BAD3", "name": "Bad DS"},
    ).status_code == 400

    # Organization ID injection rejected (422)
    assert client.post(
        base, headers=hdrs,
        json={"organization_id": org_a.id, "facility_id": fac_a1.id, "order_code": "PO-INJ", "name": "Inject"},
    ).status_code == 422

    # Invalid quantities (0, negative) and inverted deadline rejected (422)
    assert client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "order_code": "PO-Q0", "name": "Zero Qty", "required_quantity": "0"},
    ).status_code == 422
    assert client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "order_code": "PO-DN", "name": "Neg Dur", "production_duration_hours": "-2"},
    ).status_code == 422
    assert client.post(
        base, headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "order_code": "PO-INV",
            "name": "Inverted Deadline",
            "earliest_start_at": "2026-02-10T08:00:00Z",
            "due_at": "2026-02-09T08:00:00Z",
        },
    ).status_code == 422

    # imported_dataset without source_dataset_id rejected (422)
    assert client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "order_code": "PO-IMP", "name": "Imp", "source_origin": "imported_dataset"},
    ).status_code == 422

    # Create valid order preserving NULLs for missing fields
    r_create = client.post(
        base, headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "equipment_id": eq_a1.id,
            "source_dataset_id": ds_a1.id,
            "order_code": "PO-1001",
            "name": "Batch Alpha",
            "priority": "high",
            "status": "draft",
            "required_quantity": "250.0000",
            "production_duration_hours": "8.0000",
            "available_capacity_per_hr": None,
            "earliest_start_at": "2026-02-01T06:00:00Z",
            "due_at": "2026-02-05T18:00:00Z",
            "allowed_shifts_json": ["morning", "afternoon", "morning"],
        },
    )
    assert r_create.status_code == 201, r_create.text
    order = r_create.json()
    order_id = order["id"]
    assert order["available_capacity_per_hr"] is None
    assert order["estimated_energy_kwh"] is None
    assert order["allowed_shifts_json"] == ["morning", "afternoon"]

    # Duplicate order_code in same facility rejected (409)
    r_dup = client.post(
        base, headers=hdrs,
        json={"facility_id": fac_a1.id, "order_code": "PO-1001", "name": "Duplicate"},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "ORDER_CODE_EXISTS"

    # Update with inverted merged deadline rejected (400)
    assert client.patch(
        f"{base}/{order_id}", headers=hdrs,
        json={"due_at": "2026-01-20T00:00:00Z"},
    ).status_code == 400

    # Explicit null on non-nullable status rejected (422)
    assert client.patch(
        f"{base}/{order_id}", headers=hdrs,
        json={"status": None},
    ).status_code == 422

    # Valid update
    r_upd = client.patch(
        f"{base}/{order_id}", headers=hdrs,
        json={"priority": "urgent", "status": "queued", "available_capacity_per_hr": "40.0000"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["priority"] == "urgent"
    assert Decimal(r_upd.json()["available_capacity_per_hr"]) == Decimal("40.0000")

    # Filtering & pagination
    r_list = client.get(
        f"{base}?facility_id={fac_a1.id}&status=queued&priority=urgent&due_from=2026-02-01T00:00:00Z&due_to=2026-02-06T00:00:00Z",
        headers=hdrs_v,
    )
    assert r_list.status_code == 200
    assert r_list.json()["meta"]["total"] == 1

    # Soft archive preserves record and blocks default listing & updates
    r_arch = client.post(f"{base}/{order_id}/archive", headers=hdrs)
    assert r_arch.status_code == 200
    assert r_arch.json()["archived_at"] is not None
    assert client.post(f"{base}/{order_id}/archive", headers=hdrs).status_code == 409
    assert client.get(f"{base}/{order_id}", headers=hdrs_v).status_code == 404
    assert client.get(f"{base}/{order_id}?include_archived=true", headers=hdrs_v).status_code == 200
    assert client.patch(f"{base}/{order_id}", headers=hdrs, json={"name": "Edit Archived"}).status_code == 404

    assert {"production_order.created", "production_order.updated", "production_order.archived"}.issubset(
        {a.action for a in db.audit_logs}
    )


def test_production_queue_deduplication_reorder_and_removal(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, fac_a2, alice, bob = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["fac_a2"],
        seeded["alice"], seeded["bob"],
    )
    orders_url = f"/api/v1/organizations/{org_a.id}/production/orders"
    queue_url = f"/api/v1/organizations/{org_a.id}/production/queue"
    hdrs = _auth(alice.id)
    hdrs_v = _auth(bob.id)

    o1 = client.post(orders_url, headers=hdrs, json={"facility_id": fac_a1.id, "order_code": "Q-1", "name": "Order 1"}).json()
    o2 = client.post(orders_url, headers=hdrs, json={"facility_id": fac_a1.id, "order_code": "Q-2", "name": "Order 2"}).json()
    o3 = client.post(orders_url, headers=hdrs, json={"facility_id": fac_a2.id, "order_code": "Q-3", "name": "Order 3"}).json()
    o_done = client.post(
        orders_url, headers=hdrs,
        json={"facility_id": fac_a1.id, "order_code": "Q-DONE", "name": "Done", "status": "completed"},
    ).json()

    # Completed order cannot be queued (409)
    r_done = client.post(queue_url, headers=hdrs, json={"facility_id": fac_a1.id, "production_order_id": o_done["id"]})
    assert r_done.status_code == 409
    assert r_done.json()["error"]["code"] == "ORDER_NOT_QUEUEABLE"

    # Cross-facility order rejected (400)
    assert client.post(
        queue_url, headers=hdrs,
        json={"facility_id": fac_a1.id, "production_order_id": o3["id"]},
    ).status_code == 400

    # Auto-assign sequential positions 0, 1
    q1 = client.post(queue_url, headers=hdrs, json={"facility_id": fac_a1.id, "production_order_id": o1["id"]})
    q2 = client.post(queue_url, headers=hdrs, json={"facility_id": fac_a1.id, "production_order_id": o2["id"]})
    assert q1.status_code == 201 and q1.json()["queue_position"] == 0
    assert q2.status_code == 201 and q2.json()["queue_position"] == 1
    q1_id, q2_id = q1.json()["id"], q2.json()["id"]

    # Duplicate queue entry rejected (409)
    r_dup = client.post(queue_url, headers=hdrs, json={"facility_id": fac_a1.id, "production_order_id": o1["id"]})
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "ORDER_ALREADY_QUEUED"

    # Incomplete reorder and duplicate IDs rejected
    assert client.post(
        f"{queue_url}/reorder", headers=hdrs,
        json={"facility_id": fac_a1.id, "ordered_item_ids": [q1_id]},
    ).status_code == 400
    assert client.post(
        f"{queue_url}/reorder", headers=hdrs,
        json={"facility_id": fac_a1.id, "ordered_item_ids": [q1_id, q1_id]},
    ).status_code == 422

    # Valid atomic reorder flips [q1, q2] -> [q2, q1]
    r_reord = client.post(
        f"{queue_url}/reorder", headers=hdrs,
        json={"facility_id": fac_a1.id, "ordered_item_ids": [q2_id, q1_id]},
    )
    assert r_reord.status_code == 200
    assert [(it["id"], it["queue_position"]) for it in r_reord.json()["items"]] == [(q2_id, 0), (q1_id, 1)]

    # Update priority override and risk flag, filter queue
    r_upd = client.patch(
        f"{queue_url}/{q1_id}", headers=hdrs,
        json={"priority_override": "urgent", "deadline_risk_flag": True, "queue_status": "active"},
    )
    assert r_upd.status_code == 200
    r_flt = client.get(f"{queue_url}?facility_id={fac_a1.id}&deadline_risk_flag=true&priority_override=urgent", headers=hdrs_v)
    assert r_flt.status_code == 200
    assert [it["id"] for it in r_flt.json()["items"]] == [q1_id]

    # Delete queue item preserves underlying ProductionOrder
    r_del = client.delete(f"{queue_url}/{q2_id}", headers=hdrs)
    assert r_del.status_code == 200
    assert client.get(f"{queue_url}/{q2_id}", headers=hdrs_v).status_code == 404
    assert client.get(f"{orders_url}/{o2['id']}", headers=hdrs_v).status_code == 200

    assert {
        "production_queue.added",
        "production_queue.reordered",
        "production_queue.updated",
        "production_queue.removed",
    }.issubset({a.action for a in db.audit_logs})


def test_schedule_run_alternatives_slots_and_impact_comparisons(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, fac_a2, eq_a1, eq_a2, sh_a1, ds_a1, fc_a1, fc_b1, alice, bob = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["fac_a2"],
        seeded["eq_a1"], seeded["eq_a2"], seeded["sh_a1"], seeded["ds_a1"],
        seeded["fc_a1"], seeded["fc_b1"], seeded["alice"], seeded["bob"],
    )
    base = f"/api/v1/organizations/{org_a.id}/schedules"
    orders_url = f"/api/v1/organizations/{org_a.id}/production/orders"
    hdrs = _auth(alice.id)
    hdrs_v = _auth(bob.id)

    order = client.post(orders_url, headers=hdrs, json={"facility_id": fac_a1.id, "order_code": "S-1", "name": "Run Order"}).json()

    # Cross-tenant forecast_run_id rejected (404)
    assert client.post(
        f"{base}/runs", headers=hdrs,
        json={"facility_id": fac_a1.id, "forecast_run_id": fc_b1.id, "name": "Foreign FC"},
    ).status_code == 404

    # is_realized_actual=True rejected (422)
    assert client.post(
        f"{base}/runs", headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "name": "Fake Actuals",
            "impact_comparisons": [{
                "baseline_label": "Earliest",
                "recommended_label": "Cost Min",
                "is_realized_actual": True,
            }],
        },
    ).status_code == 422

    # Create run with inline alternatives, slots, and business impact comparison (negative delta preserved)
    r_create = client.post(
        f"{base}/runs", headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "source_dataset_id": ds_a1.id,
            "forecast_run_id": fc_a1.id,
            "name": "Feb Week 1 Plan",
            "mode": "multi_order_queue",
            "status": "completed",
            "recommended_strategy_key": "cost_min",
            "alternatives": [
                {
                    "strategy_key": "earliest",
                    "label": "Earliest Start",
                    "is_recommended": False,
                    "estimated_total_cost": "1200.0000",
                    "estimated_energy_kwh": "600.0000",
                    "estimated_peak_kw": "140.0000",
                },
                {
                    "strategy_key": "cost_min",
                    "label": "Lowest Energy Cost",
                    "is_recommended": True,
                    "estimated_total_cost": "980.0000",
                    "estimated_energy_kwh": None,
                    "estimated_peak_kw": "110.0000",
                },
            ],
            "slots": [
                {
                    "production_order_id": order["id"],
                    "equipment_id": eq_a1.id,
                    "shift_id": sh_a1.id,
                    "strategy_key": "cost_min",
                    "sequence_index": 0,
                    "starts_at": "2026-02-01T06:00:00Z",
                    "ends_at": "2026-02-01T07:00:00Z",
                    "planned_units": "30.0000",
                    "allocated_energy_kwh": "80.0000",
                    "estimated_cost": "12.5000",
                    "tariff_band": "Off-Peak",
                    "is_backup_slot": False,
                },
                {
                    "production_order_id": order["id"],
                    "strategy_key": "cost_min",
                    "sequence_index": 1,
                    "starts_at": "2026-02-01T07:00:00Z",
                    "ends_at": "2026-02-01T08:00:00Z",
                    "planned_units": None,
                    "tariff_band": "Backup",
                    "is_backup_slot": True,
                },
            ],
            "impact_comparisons": [
                {
                    "baseline_strategy_key": "earliest",
                    "recommended_strategy_key": "cost_min",
                    "baseline_label": "Earliest Start",
                    "recommended_label": "Lowest Energy Cost",
                    "currency_code": "usd",
                    "estimated_cost_delta": "-220.0000",
                    "estimated_cost_delta_pct": "-18.3333",
                    "estimated_energy_kwh_delta": None,
                    "is_realized_actual": False,
                }
            ],
        },
    )
    assert r_create.status_code == 201, r_create.text
    run = r_create.json()
    run_id = run["id"]
    assert run["alternative_count"] == 2
    assert run["slot_count"] == 2
    assert run["comparison_count"] == 1

    # Verify alternatives auto-linked to slots and missing energy preserved as None
    alts = client.get(f"{base}/runs/{run_id}/alternatives", headers=hdrs_v).json()["items"]
    alt_by_key = {a["strategy_key"]: a for a in alts}
    assert alt_by_key["cost_min"]["slot_count"] == 2
    assert alt_by_key["cost_min"]["estimated_energy_kwh"] is None

    # Duplicate strategy_key rejected (409)
    assert client.post(
        f"{base}/runs/{run_id}/alternatives", headers=hdrs,
        json={"alternatives": [{"strategy_key": "earliest", "label": "Dup"}]},
    ).status_code == 409

    # Slot with mismatched alternative_id <-> strategy_key rejected (400)
    r_bad_alt = client.post(
        f"{base}/runs/{run_id}/slots", headers=hdrs,
        json={
            "slots": [{
                "alternative_id": alt_by_key["earliest"]["id"],
                "strategy_key": "cost_min",
                "sequence_index": 2,
                "starts_at": "2026-02-01T08:00:00Z",
                "ends_at": "2026-02-01T09:00:00Z",
            }]
        },
    )
    assert r_bad_alt.status_code == 400
    assert r_bad_alt.json()["error"]["code"] == "ALTERNATIVE_STRATEGY_MISMATCH"

    # Slot with cross-facility equipment rejected (400)
    r_bad_eq = client.post(
        f"{base}/runs/{run_id}/slots", headers=hdrs,
        json={
            "slots": [{
                "equipment_id": eq_a2.id,
                "strategy_key": "cost_min",
                "sequence_index": 3,
                "starts_at": "2026-02-01T09:00:00Z",
                "ends_at": "2026-02-01T10:00:00Z",
            }]
        },
    )
    assert r_bad_eq.status_code == 400
    assert r_bad_eq.json()["error"]["code"] == "EQUIPMENT_FACILITY_MISMATCH"

    # Duplicate (strategy_key, sequence_index) rejected (409)
    assert client.post(
        f"{base}/runs/{run_id}/slots", headers=hdrs,
        json={
            "slots": [{
                "strategy_key": "cost_min",
                "sequence_index": 0,
                "starts_at": "2026-02-01T06:00:00Z",
                "ends_at": "2026-02-01T07:00:00Z",
            }]
        },
    ).status_code == 409

    # Slot filtering (backup slot, tariff_band)
    r_bkp = client.get(f"{base}/runs/{run_id}/slots?is_backup_slot=true&tariff_band=Backup", headers=hdrs_v)
    assert r_bkp.status_code == 200
    assert len(r_bkp.json()["items"]) == 1
    assert r_bkp.json()["items"][0]["planned_units"] is None

    # Impact comparison preserves signed negative delta, normalized currency, and is_realized_actual=False
    r_comp = client.get(f"{base}/impact-comparisons?facility_id={fac_a1.id}&currency_code=USD", headers=hdrs_v)
    assert r_comp.status_code == 200
    assert r_comp.json()["meta"]["total"] == 1
    comp = r_comp.json()["items"][0]
    assert Decimal(comp["estimated_cost_delta"]) == Decimal("-220.0000")
    assert comp["estimated_energy_kwh_delta"] is None
    assert comp["is_realized_actual"] is False
    assert comp["currency_code"] == "USD"

    # Facility filter excludes other facilities
    assert client.get(f"{base}/impact-comparisons?facility_id={fac_a2.id}", headers=hdrs_v).json()["meta"]["total"] == 0

    # Archive transition blocks further additions and reverting status
    assert client.patch(f"{base}/runs/{run_id}", headers=hdrs, json={"status": "archived"}).status_code == 200
    assert client.patch(f"{base}/runs/{run_id}", headers=hdrs, json={"status": "completed"}).status_code == 409
    assert client.post(
        f"{base}/runs/{run_id}/slots", headers=hdrs,
        json={"slots": [{"strategy_key": "earliest", "sequence_index": 0, "starts_at": "2026-02-01T06:00:00Z", "ends_at": "2026-02-01T07:00:00Z"}]},
    ).status_code == 409

    assert {"schedule_run.created", "schedule_slots.persisted", "schedule_run.updated"}.issubset(
        {a.action for a in db.audit_logs}
    )


def test_schedule_slots_bounded_batch_insertion(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["alice"]
    )
    hdrs = _auth(alice.id)
    run = client.post(
        f"/api/v1/organizations/{org_a.id}/schedules/runs",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "name": "Large Slot Batch"},
    ).json()

    start = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
    slots_payload = [
        {
            "strategy_key": "peak_smooth",
            "sequence_index": i,
            "starts_at": (start + timedelta(hours=i)).isoformat(),
            "ends_at": (start + timedelta(hours=i + 1)).isoformat(),
            "planned_units": "10.0000",
        }
        for i in range(610)
    ]
    db.batch_flush_sizes.clear()
    r_batch = client.post(
        f"/api/v1/organizations/{org_a.id}/schedules/runs/{run['id']}/slots",
        headers=hdrs,
        json={"slots": slots_payload},
    )
    assert r_batch.status_code == 201
    assert r_batch.json()["persisted_count"] == 610
    assert r_batch.json()["total_slot_count"] == 610
    assert db.batch_flush_sizes == [PERSIST_BATCH_SIZE, 110]


def test_tenant_isolation_and_rbac_enforcement(seeded: dict[str, Any]) -> None:
    client, org_a, org_b, fac_a1, alice, bob, eve, carol = (
        seeded["client"], seeded["org_a"], seeded["org_b"], seeded["fac_a1"],
        seeded["alice"], seeded["bob"], seeded["eve"], seeded["carol"],
    )
    hdrs_a = _auth(alice.id)
    order = client.post(
        f"/api/v1/organizations/{org_a.id}/production/orders",
        headers=hdrs_a,
        json={"facility_id": fac_a1.id, "order_code": "ISO-1", "name": "Tenant Order"},
    ).json()
    queue_item = client.post(
        f"/api/v1/organizations/{org_a.id}/production/queue",
        headers=hdrs_a,
        json={"facility_id": fac_a1.id, "production_order_id": order["id"]},
    ).json()
    run = client.post(
        f"/api/v1/organizations/{org_a.id}/schedules/runs",
        headers=hdrs_a,
        json={"facility_id": fac_a1.id, "name": "Tenant Run"},
    ).json()

    # Org B (Carol) cannot read or mutate Org A resources (404)
    hdrs_b = _auth(carol.id)
    assert client.get(f"/api/v1/organizations/{org_b.id}/production/orders/{order['id']}", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/production/queue/{queue_item['id']}", headers=hdrs_b).status_code == 404
    assert client.delete(f"/api/v1/organizations/{org_b.id}/production/queue/{queue_item['id']}", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/schedules/runs/{run['id']}", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/schedules/runs/{run['id']}/slots", headers=hdrs_b).status_code == 404

    # Read-only viewer (Bob) can read but gets 403 on mutations
    hdrs_bob = _auth(bob.id)
    assert client.get(f"/api/v1/organizations/{org_a.id}/production/orders", headers=hdrs_bob).status_code == 200
    assert client.get(f"/api/v1/organizations/{org_a.id}/schedules/runs", headers=hdrs_bob).status_code == 200
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/production/orders",
        headers=hdrs_bob,
        json={"facility_id": fac_a1.id, "order_code": "NO-WRITE", "name": "Denied"},
    ).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/schedules/runs",
        headers=hdrs_bob,
        json={"facility_id": fac_a1.id, "name": "Denied Run"},
    ).status_code == 403

    # Energy-only user (Eve) gets 403 on read endpoints
    hdrs_eve = _auth(eve.id)
    assert client.get(f"/api/v1/organizations/{org_a.id}/production/orders", headers=hdrs_eve).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/production/queue", headers=hdrs_eve).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/schedules/runs", headers=hdrs_eve).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/schedules/impact-comparisons", headers=hdrs_eve).status_code == 403


def test_transactional_rollback_on_failure(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["alice"]
    )
    hdrs = _auth(alice.id)

    # Order create rolls back atomically on commit error
    orders_before, audit_before = len(db.production_orders), len(db.audit_logs)
    db.fail_on_commit = RuntimeError("Simulated order commit failure")
    r_ord = client.post(
        f"/api/v1/organizations/{org_a.id}/production/orders",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "order_code": "RB-1", "name": "Rollback Order"},
    )
    assert r_ord.status_code == 500
    assert db.rollbacks == 1
    assert len(db.production_orders) == orders_before
    assert len(db.audit_logs) == audit_before

    # ScheduleRun + inline alternatives + slots + impact comparison roll back together
    runs_before = len(db.schedule_runs)
    alts_before = len(db.schedule_alternatives)
    slots_before = len(db.schedule_slots)
    comps_before = len(db.impact_comparisons)
    db.fail_on_commit = RuntimeError("Simulated schedule commit failure")
    r_run = client.post(
        f"/api/v1/organizations/{org_a.id}/schedules/runs",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "name": "Rollback Run",
            "alternatives": [{"strategy_key": "earliest", "label": "Earliest"}],
            "slots": [{
                "strategy_key": "earliest",
                "sequence_index": 0,
                "starts_at": "2026-04-01T06:00:00Z",
                "ends_at": "2026-04-01T07:00:00Z",
            }],
            "impact_comparisons": [{
                "baseline_label": "A",
                "recommended_label": "B",
            }],
        },
    )
    assert r_run.status_code == 500
    assert db.rollbacks == 2
    assert len(db.schedule_runs) == runs_before
    assert len(db.schedule_alternatives) == alts_before
    assert len(db.schedule_slots) == slots_before
    assert len(db.impact_comparisons) == comps_before
    assert len(db.audit_logs) == audit_before


def test_queue_reorder_and_removal_rollback(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["alice"]
    )
    orders_url = f"/api/v1/organizations/{org_a.id}/production/orders"
    queue_url = f"/api/v1/organizations/{org_a.id}/production/queue"
    hdrs = _auth(alice.id)

    o1 = client.post(orders_url, headers=hdrs, json={"facility_id": fac_a1.id, "order_code": "RBQ-1", "name": "Q1"}).json()
    o2 = client.post(orders_url, headers=hdrs, json={"facility_id": fac_a1.id, "order_code": "RBQ-2", "name": "Q2"}).json()
    q1 = client.post(queue_url, headers=hdrs, json={"facility_id": fac_a1.id, "production_order_id": o1["id"]}).json()
    q2 = client.post(queue_url, headers=hdrs, json={"facility_id": fac_a1.id, "production_order_id": o2["id"]}).json()

    # Reorder commit failure reverts positions to [q1=0, q2=1] and writes zero audits
    audit_before = len(db.audit_logs)
    rollbacks_before = db.rollbacks
    db.fail_on_commit = RuntimeError("Simulated queue reorder commit failure")
    r_reord = client.post(
        f"{queue_url}/reorder",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "ordered_item_ids": [q2["id"], q1["id"]]},
    )
    assert r_reord.status_code == 500
    assert db.rollbacks == rollbacks_before + 1
    assert len(db.audit_logs) == audit_before
    items_after = client.get(f"{queue_url}?facility_id={fac_a1.id}", headers=hdrs).json()["items"]
    assert [(it["id"], it["queue_position"]) for it in items_after] == [(q1["id"], 0), (q2["id"], 1)]

    # Reorder IntegrityError maps cleanly to 409 QUEUE_CONFLICT with rollback
    db.fail_on_commit = IntegrityError("UPDATE production_queue_items", {}, Exception("concurrent race"))
    r_conflict = client.post(
        f"{queue_url}/reorder",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "ordered_item_ids": [q2["id"], q1["id"]]},
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["error"]["code"] == "QUEUE_CONFLICT"
    assert len(db.audit_logs) == audit_before

    # Queue removal failure restores deleted queue item and writes zero audits
    count_before = len(db.production_queue_items)
    db.fail_on_commit = RuntimeError("Simulated queue delete commit failure")
    r_del = client.delete(f"{queue_url}/{q1['id']}", headers=hdrs)
    assert r_del.status_code == 500
    assert len(db.production_queue_items) == count_before
    assert len(db.audit_logs) == audit_before
    assert client.get(f"{queue_url}/{q1['id']}", headers=hdrs).status_code == 200


def test_schedule_slot_partial_batch_flush_failure_rollback(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["alice"]
    )
    hdrs = _auth(alice.id)
    run = client.post(
        f"/api/v1/organizations/{org_a.id}/schedules/runs",
        headers=hdrs,
        json={"facility_id": fac_a1.id, "name": "Partial Batch Fail"},
    ).json()

    start = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
    slots_payload = [
        {
            "strategy_key": "cost_min",
            "sequence_index": i,
            "starts_at": (start + timedelta(hours=i)).isoformat(),
            "ends_at": (start + timedelta(hours=i + 1)).isoformat(),
            "planned_units": "5.0000",
        }
        for i in range(610)
    ]

    # Reset flush counter and fail on the 2nd chunk flush (after 500 slots were flushed)
    db._flush_call_count = 0
    db.fail_on_flush_call = 2
    slots_before = len(db.schedule_slots)
    audit_before = len(db.audit_logs)
    rollbacks_before = db.rollbacks

    r_fail = client.post(
        f"/api/v1/organizations/{org_a.id}/schedules/runs/{run['id']}/slots",
        headers=hdrs,
        json={"slots": slots_payload},
    )
    assert r_fail.status_code == 500
    assert db.rollbacks == rollbacks_before + 1
    assert len(db.schedule_slots) == slots_before
    assert len(db.audit_logs) == audit_before
    assert client.get(f"/api/v1/organizations/{org_a.id}/schedules/runs/{run['id']}", headers=hdrs).json()["slot_count"] == 0


def test_cross_tenant_and_cross_facility_slot_and_comparison_refs(seeded: dict[str, Any]) -> None:
    client, db, org_a, org_b, fac_a1, fac_a2, fac_b1, eq_b1, sh_a2, ds_a2, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["org_b"],
        seeded["fac_a1"], seeded["fac_a2"], seeded["fac_b1"], seeded["eq_b1"],
        seeded["sh_a2"], seeded["ds_a2"], seeded["alice"],
    )
    hdrs = _auth(alice.id)
    base = f"/api/v1/organizations/{org_a.id}/schedules"
    orders_url = f"/api/v1/organizations/{org_a.id}/production/orders"

    # Seed foreign Org B order and shift + Facility A2 order
    ord_b1 = ProductionOrder(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        order_code="B-ORD-1",
        name="Foreign Order",
    )
    sh_b1 = ProductionShift(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        name="Foreign Shift",
        start_time=time(6, 0),
        end_time=time(14, 0),
    )
    db.add(ord_b1)
    db.add(sh_b1)
    db.commit()

    ord_a2 = client.post(
        orders_url, headers=hdrs,
        json={"facility_id": fac_a2.id, "order_code": "A2-ORD", "name": "Other Facility"},
    ).json()

    # Cross-facility dataset on run creation rejected (400)
    assert client.post(
        f"{base}/runs", headers=hdrs,
        json={"facility_id": fac_a1.id, "source_dataset_id": ds_a2.id, "name": "Bad DS Run"},
    ).status_code == 400

    run1 = client.post(
        f"{base}/runs", headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "name": "Ref Run 1",
            "alternatives": [{"strategy_key": "earliest", "label": "Earliest"}],
        },
    ).json()
    run2 = client.post(
        f"{base}/runs", headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "name": "Ref Run 2",
            "alternatives": [{"strategy_key": "cost_min", "label": "Cost Min"}],
        },
    ).json()
    alt1_id = client.get(f"{base}/runs/{run1['id']}/alternatives", headers=hdrs).json()["items"][0]["id"]
    alt2_id = client.get(f"{base}/runs/{run2['id']}/alternatives", headers=hdrs).json()["items"][0]["id"]

    # Cross-tenant production_order_id, equipment_id, and shift_id on slots rejected (404)
    for bad_ref in (
        {"production_order_id": ord_b1.id},
        {"equipment_id": eq_b1.id},
        {"shift_id": sh_b1.id},
    ):
        r = client.post(
            f"{base}/runs/{run1['id']}/slots", headers=hdrs,
            json={"slots": [{
                **bad_ref,
                "strategy_key": "earliest",
                "sequence_index": 0,
                "starts_at": "2026-06-01T06:00:00Z",
                "ends_at": "2026-06-01T07:00:00Z",
            }]},
        )
        assert r.status_code == 404

    # Cross-facility production_order_id and shift_id on slots rejected (400)
    r_ord_mm = client.post(
        f"{base}/runs/{run1['id']}/slots", headers=hdrs,
        json={"slots": [{
            "production_order_id": ord_a2["id"],
            "strategy_key": "earliest",
            "sequence_index": 0,
            "starts_at": "2026-06-01T06:00:00Z",
            "ends_at": "2026-06-01T07:00:00Z",
        }]},
    )
    assert r_ord_mm.status_code == 400
    assert r_ord_mm.json()["error"]["code"] == "PRODUCTION_ORDER_FACILITY_MISMATCH"

    r_sh_mm = client.post(
        f"{base}/runs/{run1['id']}/slots", headers=hdrs,
        json={"slots": [{
            "shift_id": sh_a2.id,
            "strategy_key": "earliest",
            "sequence_index": 0,
            "starts_at": "2026-06-01T06:00:00Z",
            "ends_at": "2026-06-01T07:00:00Z",
        }]},
    )
    assert r_sh_mm.status_code == 400
    assert r_sh_mm.json()["error"]["code"] == "SHIFT_FACILITY_MISMATCH"

    # Cross-run alternative_id on slot and impact comparison rejected (404)
    assert client.post(
        f"{base}/runs/{run1['id']}/slots", headers=hdrs,
        json={"slots": [{
            "alternative_id": alt2_id,
            "strategy_key": "cost_min",
            "sequence_index": 0,
            "starts_at": "2026-06-01T06:00:00Z",
            "ends_at": "2026-06-01T07:00:00Z",
        }]},
    ).status_code == 404

    assert client.post(
        f"{base}/runs/{run1['id']}/impact-comparisons", headers=hdrs,
        json={
            "baseline_alternative_id": alt1_id,
            "recommended_alternative_id": alt2_id,
            "baseline_label": "A",
            "recommended_label": "B",
        },
    ).status_code == 404

    # Identical baseline and recommended alternatives rejected (422)
    assert client.post(
        f"{base}/runs/{run1['id']}/impact-comparisons", headers=hdrs,
        json={
            "baseline_alternative_id": alt1_id,
            "recommended_alternative_id": alt1_id,
            "baseline_label": "A",
            "recommended_label": "A",
        },
    ).status_code == 422


def test_invalid_alternative_relationships_and_archived_run_immutability(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, alice = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["alice"]
    )
    hdrs = _auth(alice.id)
    base = f"/api/v1/organizations/{org_a.id}/schedules/runs"

    # recommended_strategy_key conflicting with is_recommended=True alternative rejected (422)
    assert client.post(
        base, headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "name": "Contradictory Rec",
            "recommended_strategy_key": "earliest",
            "alternatives": [
                {"strategy_key": "earliest", "label": "Earliest", "is_recommended": False},
                {"strategy_key": "cost_min", "label": "Cost Min", "is_recommended": True},
            ],
        },
    ).status_code == 422

    # Create valid run with 1 recommended alternative
    run = client.post(
        base, headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "name": "Alt Guard Run",
            "recommended_strategy_key": "cost_min",
            "alternatives": [{"strategy_key": "cost_min", "label": "Cost Min", "is_recommended": True}],
        },
    ).json()
    run_id = run["id"]

    # Second is_recommended=True across separate POST rejected (409)
    r_rec2 = client.post(
        f"{base}/{run_id}/alternatives", headers=hdrs,
        json={"alternatives": [{"strategy_key": "peak_smooth", "label": "Peak Smooth", "is_recommended": True}]},
    )
    assert r_rec2.status_code == 409
    assert r_rec2.json()["error"]["code"] == "MULTIPLE_RECOMMENDED_ALTERNATIVES"

    # Updating recommended_strategy_key to unknown strategy rejected (400)
    r_unk = client.patch(
        f"{base}/{run_id}", headers=hdrs,
        json={"recommended_strategy_key": "priority_queue"},
    )
    assert r_unk.status_code == 400
    assert r_unk.json()["error"]["code"] == "UNKNOWN_RECOMMENDED_STRATEGY"

    # Concurrent IntegrityError on slots maps cleanly to 409
    db.fail_on_commit = IntegrityError("INSERT INTO schedule_slots", {}, Exception("unique violation"))
    r_race = client.post(
        f"{base}/{run_id}/slots", headers=hdrs,
        json={"slots": [{
            "strategy_key": "cost_min",
            "sequence_index": 0,
            "starts_at": "2026-07-01T06:00:00Z",
            "ends_at": "2026-07-01T07:00:00Z",
        }]},
    )
    assert r_race.status_code == 409
    assert r_race.json()["error"]["code"] == "DUPLICATE_SLOT_SEQUENCE"

    # Archive run -> reject metadata edits, status reverts, and new child additions (409)
    assert client.patch(f"{base}/{run_id}", headers=hdrs, json={"status": "archived"}).status_code == 200
    for body in (
        {"name": "Renamed Archived"},
        {"notes": "Added note"},
        {"status": "approved"},
    ):
        r_mut = client.patch(f"{base}/{run_id}", headers=hdrs, json=body)
        assert r_mut.status_code == 409
        assert r_mut.json()["error"]["code"] == "RUN_ARCHIVED"

    assert client.post(
        f"{base}/{run_id}/alternatives", headers=hdrs,
        json={"alternatives": [{"strategy_key": "earliest", "label": "Late"}]},
    ).status_code == 409
    assert client.post(
        f"{base}/{run_id}/impact-comparisons", headers=hdrs,
        json={"baseline_label": "A", "recommended_label": "B"},
    ).status_code == 409


def test_expanded_rbac_and_unauthenticated_access(seeded: dict[str, Any]) -> None:
    client, org_a, fac_a1, alice, bob = (
        seeded["client"], seeded["org_a"], seeded["fac_a1"], seeded["alice"], seeded["bob"]
    )
    base = f"/api/v1/organizations/{org_a.id}"
    hdrs_a = _auth(alice.id)
    hdrs_bob = _auth(bob.id)

    order = client.post(
        f"{base}/production/orders", headers=hdrs_a,
        json={"facility_id": fac_a1.id, "order_code": "RBAC-1", "name": "RBAC Order"},
    ).json()
    q_item = client.post(
        f"{base}/production/queue", headers=hdrs_a,
        json={"facility_id": fac_a1.id, "production_order_id": order["id"]},
    ).json()
    run = client.post(
        f"{base}/schedules/runs", headers=hdrs_a,
        json={"facility_id": fac_a1.id, "name": "RBAC Run"},
    ).json()

    # Unauthenticated calls rejected (401)
    assert client.get(f"{base}/production/orders").status_code == 401
    assert client.get(f"{base}/production/queue").status_code == 401
    assert client.get(f"{base}/schedules/runs").status_code == 401

    # Read-only viewer (Bob) rejected with 403 on all remaining mutation endpoints
    assert client.patch(f"{base}/production/orders/{order['id']}", headers=hdrs_bob, json={"name": "Nope"}).status_code == 403
    assert client.post(f"{base}/production/orders/{order['id']}/archive", headers=hdrs_bob).status_code == 403
    assert client.post(
        f"{base}/production/queue", headers=hdrs_bob,
        json={"facility_id": fac_a1.id, "production_order_id": order["id"]},
    ).status_code == 403
    assert client.patch(
        f"{base}/production/queue/{q_item['id']}", headers=hdrs_bob, json={"queue_status": "deferred"}
    ).status_code == 403
    assert client.post(
        f"{base}/production/queue/reorder", headers=hdrs_bob,
        json={"facility_id": fac_a1.id, "ordered_item_ids": [q_item["id"]]},
    ).status_code == 403
    assert client.delete(f"{base}/production/queue/{q_item['id']}", headers=hdrs_bob).status_code == 403
    assert client.patch(f"{base}/schedules/runs/{run['id']}", headers=hdrs_bob, json={"name": "Nope"}).status_code == 403
    assert client.post(
        f"{base}/schedules/runs/{run['id']}/alternatives", headers=hdrs_bob,
        json={"alternatives": [{"strategy_key": "earliest", "label": "Earliest"}]},
    ).status_code == 403
    assert client.post(
        f"{base}/schedules/runs/{run['id']}/slots", headers=hdrs_bob,
        json={"slots": [{
            "strategy_key": "earliest", "sequence_index": 0,
            "starts_at": "2026-08-01T06:00:00Z", "ends_at": "2026-08-01T07:00:00Z",
        }]},
    ).status_code == 403
    assert client.post(
        f"{base}/schedules/runs/{run['id']}/impact-comparisons", headers=hdrs_bob,
        json={"baseline_label": "A", "recommended_label": "B"},
    ).status_code == 403

