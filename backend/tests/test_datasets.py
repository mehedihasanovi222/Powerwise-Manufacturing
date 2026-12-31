"""Automated tests for Phase 4.3.3 dataset upload, validation, mapping, ingestion, and management APIs.

Uses dependency-overridden in-memory fake sessions and pytest tmp_path local storage
(zero database connections and zero external services).
"""

from __future__ import annotations

from collections.abc import Iterator
import copy
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import create_app
from app.models.energy import (
    DISRUPTION_STATUSES,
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
)
from app.models.production import ProductionOrder
from app.models.reporting import AuditLog
from app.services import dataset_service
from app.services.auth_service import OPERATIONS_MANAGER_PERMISSION_CATALOG
from app.services.csv_ingestion import compute_energy_record_hash

TEST_JWT_SECRET = "test_only_dataset_key_0123456789abcdef0123456789abcdef01234567"

VALID_18_COL_CSV = (
    "timestamp,energy_kwh,demand_kw,production_output,energy_source,"
    "grid_disruption_status,disruption_duration_min,downtime_duration_min,"
    "lost_production_units,backup_energy_kwh,backup_energy_cost,"
    "production_order_id,production_deadline,equipment,shift,"
    "operational_category,tariff_rate,energy_cost\n"
    "2026-01-10T08:00:00Z,120.5,45.2,300,grid,normal,0,0,0,0,0,ORD-1,2026-01-15,CNC-1,Day,Machining,0.12,14.46\n"
    "2026-01-10T09:00:00Z,140.0,52.0,280,hybrid,outage,25,20,40,18.5,6.40,ORD-1,2026-01-15,CNC-1,Day,Machining,0.15,21.00\n"
)

PRODUCTION_ONLY_CSV = (
    "timestamp,production_output,production_order_id,equipment,shift\n"
    "2026-01-10T10:00:00Z,150,ORD-P1,Press-1,Day\n"
    "2026-01-10T11:00:00Z,175,ORD-P2,Press-1,Day\n"
)


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


_DATASET_SNAPSHOT_FIELDS = (
    "name",
    "category",
    "review_status",
    "record_count",
    "period_start",
    "period_end",
    "column_mapping_json",
    "validation_summary_json",
    "is_active",
    "archived_at",
    "updated_at",
)


class DatasetFakeSession:
    """In-memory SQLAlchemy Session double for Phase 4.3.3 dataset and ingestion tests."""

    def __init__(self) -> None:
        self.users: list[User] = []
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
        self.production_orders: list[ProductionOrder] = []
        self.datasets: list[Dataset] = []
        self.upload_history: list[DatasetUploadHistory] = []
        self.energy_records: list[EnergyRecord] = []
        self.audit_logs: list[AuditLog] = []
        self._pending_adds: list[tuple[list[Any], Any]] = []
        self._dataset_snapshots: dict[str, dict[str, Any]] = {}
        self.commits: int = 0
        self.rollbacks: int = 0
        self.fail_on_commit: Exception | None = None
        self.max_row_index_queries: int = 0
        self.hash_lookup_queries: int = 0
        self.full_energy_record_loads: int = 0

    def _bucket_for(self, obj: Any) -> list[Any] | None:
        mapping = (
            (User, self.users),
            (Role, self.roles),
            (Permission, self.permissions),
            (RolePermission, self.role_permissions),
            (Organization, self.organizations),
            (Facility, self.facilities),
            (OrganizationMembership, self.memberships),
            (EnergySource, self.energy_sources),
            (Equipment, self.equipment),
            (ProductionShift, self.production_shifts),
            (ElectricityTariff, self.electricity_tariffs),
            (ProductionOrder, self.production_orders),
            (Dataset, self.datasets),
            (DatasetUploadHistory, self.upload_history),
            (EnergyRecord, self.energy_records),
            (AuditLog, self.audit_logs),
        )
        for cls, bucket in mapping:
            if isinstance(obj, cls):
                return bucket
        return None

    def _snapshot_datasets(self) -> None:
        self._dataset_snapshots = {
            ds.id: {k: copy.deepcopy(getattr(ds, k, None)) for k in _DATASET_SNAPSHOT_FIELDS}
            for ds in self.datasets
            if ds.id is not None
        }

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        if hasattr(obj, "uploaded_at") and getattr(obj, "uploaded_at", None) is None:
            obj.uploaded_at = now
        bucket = self._bucket_for(obj)
        if bucket is not None and obj not in bucket:
            bucket.append(obj)
            self._pending_adds.append((bucket, obj))

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            err = self.fail_on_commit
            self.fail_on_commit = None
            raise err
        self._pending_adds.clear()
        self._snapshot_datasets()
        self.commits += 1

    def rollback(self) -> None:
        while self._pending_adds:
            bucket, obj = self._pending_adds.pop()
            if obj in bucket:
                bucket.remove(obj)
        for ds in self.datasets:
            snap = self._dataset_snapshots.get(ds.id)
            if snap is not None:
                for k, v in snap.items():
                    setattr(ds, k, copy.deepcopy(v))
        self.rollbacks += 1

    def _extract_filters(self, stmt: Any) -> list[tuple[str, str, str, Any]]:
        filters: list[tuple[str, str, str, Any]] = []
        for criterion in getattr(stmt, "_where_criteria", ()):
            left = getattr(criterion, "left", None)
            right = getattr(criterion, "right", None)
            key = getattr(left, "key", None)
            table_name = getattr(getattr(left, "table", None), "name", None)
            op_name = getattr(getattr(criterion, "operator", None), "__name__", "")
            val = getattr(right, "value", None)
            if key and table_name:
                filters.append((table_name, key, op_name, val))
        return filters

    @staticmethod
    def _matches(obj: Any, key: str, op: str, val: Any) -> bool:
        attr = getattr(obj, key, None)
        if op == "eq":
            return attr == val
        if op == "is_":
            return attr is val
        if op == "in_op":
            return attr in (val or [])
        if op == "ge":
            return attr is not None and val is not None and attr >= val
        if op == "le":
            return attr is not None and val is not None and attr <= val
        return True

    def _filter_rows(self, table: str, filters: list[tuple[str, str, str, Any]]) -> list[Any]:
        buckets = {
            "users": self.users,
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
            "production_orders": self.production_orders,
            "datasets": self.datasets,
            "dataset_upload_history": self.upload_history,
            "energy_records": self.energy_records,
            "audit_logs": self.audit_logs,
        }
        rows = list(buckets.get(table, []))
        for t, k, op, val in filters:
            if t == table:
                rows = [r for r in rows if self._matches(r, k, op, val)]
        return rows

    def _primary_table(self, stmt: Any) -> str:
        froms = stmt.get_final_froms()
        return getattr(froms[0], "name", "") if froms else ""

    def _apply_offset_limit(self, stmt: Any, rows: list[Any]) -> list[Any]:
        offset = getattr(stmt, "_offset_clause", None)
        limit = getattr(stmt, "_limit_clause", None)
        start = getattr(offset, "value", None) or 0
        end = start + limit.value if getattr(limit, "value", None) is not None else None
        return rows[start:end]

    def scalar(self, stmt: Any) -> Any:
        text = str(stmt).lower()
        filters = self._extract_filters(stmt)
        table = self._primary_table(stmt)
        if "count(" in text:
            return len(self._filter_rows(table, filters))
        if "max(" in text and table == "energy_records" and "row_index" in text:
            self.max_row_index_queries += 1
            rows = self._filter_rows(table, filters)
            return max((r.row_index for r in rows), default=None)
        rows = self._filter_rows(table, filters)
        if table == "dataset_upload_history":
            rows.sort(key=lambda h: (h.uploaded_at, h.id), reverse=True)
        return rows[0] if rows else None

    def scalars(self, stmt: Any) -> _FakeResult:
        text = str(stmt).lower()
        filters = self._extract_filters(stmt)
        table = self._primary_table(stmt)
        if "permissions.code" in text and "role_permissions" in text:
            eq = {f"{t}.{k}": v for t, k, op, v in filters if op == "eq"}
            role_id = eq.get("role_permissions.role_id")
            perm_map = {p.id: p.code for p in self.permissions}
            return _FakeResult(
                [perm_map[rp.permission_id] for rp in self.role_permissions if rp.role_id == role_id and rp.permission_id in perm_map]
            )
        if table == "energy_records":
            col_descs = getattr(stmt, "column_descriptions", None) or []
            if len(col_descs) == 1 and col_descs[0].get("name") == "record_hash":
                self.hash_lookup_queries += 1
                rows = self._filter_rows(table, filters)
                return _FakeResult([r.record_hash for r in rows])
            self.full_energy_record_loads += 1
        rows = self._filter_rows(table, filters)
        if table == "datasets":
            rows.sort(key=lambda d: (d.created_at, d.id), reverse=True)
        elif table == "dataset_upload_history":
            rows.sort(key=lambda h: (h.uploaded_at, h.id), reverse=True)
        return _FakeResult(self._apply_offset_limit(stmt, rows))

    def execute(self, stmt: Any) -> _FakeResult:
        text = str(stmt).lower()
        filters = self._extract_filters(stmt)
        eq = {f"{t}.{k}": v for t, k, op, v in filters if op == "eq"}
        if "organization_memberships" in text and "organizations" in text and "roles" in text:
            org_id = eq.get("organization_memberships.organization_id")
            user_id = eq.get("organization_memberships.user_id")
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
        return _FakeResult([])


def _auth_header(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


def _seed_role(db: DatasetFakeSession, code: str, perm_codes: list[str]) -> Role:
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


def _upload_csv(
    client: TestClient,
    org_id: str,
    user_id: str,
    facility_id: str,
    content: bytes,
    *,
    filename: str = "data.csv",
    category: str = "combined",
    energy_unit: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    form: dict[str, str] = {"facility_id": facility_id, "category": category}
    if energy_unit is not None:
        form["energy_unit"] = energy_unit
    if name is not None:
        form["name"] = name
    r = client.post(
        f"/api/v1/organizations/{org_id}/datasets/upload",
        headers=_auth_header(user_id),
        data=form,
        files={"file": (filename, content, "text/csv")},
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture()
def seeded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[dict[str, Any]]:
    upload_root = tmp_path / "uploads"
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("UPLOAD_DIR", str(upload_root))
    monkeypatch.setenv("MAX_UPLOAD_SIZE_BYTES", "10240")
    get_settings.cache_clear()

    db = DatasetFakeSession()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    mgr_role = _seed_role(db, "operations_manager", [p[0] for p in OPERATIONS_MANAGER_PERMISSION_CATALOG])
    reader_role = _seed_role(db, "dataset_reader", ["datasets:read"])

    org_a = Organization(name="Apex", slug="apex", is_active=True)
    org_b = Organization(name="Boreal", slug="boreal", is_active=True)
    db.add(org_a)
    db.add(org_b)
    fac_a1 = Facility(organization_id=org_a.id, name="Plant A1", code="A1", is_active=True)
    fac_b1 = Facility(organization_id=org_b.id, name="Plant B1", code="B1", is_active=True)
    db.add(fac_a1)
    db.add(fac_b1)

    src_a = EnergySource(organization_id=org_a.id, facility_id=fac_a1.id, code="GRID", name="Main Grid", source_type="grid")
    src_b = EnergySource(organization_id=org_b.id, facility_id=fac_b1.id, code="GRID", name="Boreal Grid", source_type="grid")
    eq_a = Equipment(organization_id=org_a.id, facility_id=fac_a1.id, name="CNC-1")
    eq_b = Equipment(organization_id=org_b.id, facility_id=fac_b1.id, name="CNC-B")
    shift_a = ProductionShift(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="Day",
        start_time=time(8, 0),
        end_time=time(16, 0),
    )
    shift_b = ProductionShift(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        name="Night",
        start_time=time(22, 0),
        end_time=time(6, 0),
    )
    tariff_a = ElectricityTariff(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="Industrial Flat",
        base_rate_per_kwh=Decimal("0.120000"),
        effective_from=date(2026, 1, 1),
    )
    tariff_b = ElectricityTariff(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        name="Boreal Flat",
        base_rate_per_kwh=Decimal("0.140000"),
        effective_from=date(2026, 1, 1),
    )
    order_a = ProductionOrder(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        order_code="ORD-1",
        name="Batch 1",
    )
    order_b = ProductionOrder(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        order_code="ORD-B1",
        name="Boreal Batch 1",
    )
    for obj in (src_a, src_b, eq_a, eq_b, shift_a, shift_b, tariff_a, tariff_b, order_a, order_b):
        db.add(obj)

    user_a = User(email="alice@apex.example", full_name="Alice", is_active=True, is_verified=True)
    reader_a = User(email="bob@apex.example", full_name="Bob", is_active=True, is_verified=True)
    user_b = User(email="carol@boreal.example", full_name="Carol", is_active=True, is_verified=True)
    db.add(user_a)
    db.add(reader_a)
    db.add(user_b)

    db.add(OrganizationMembership(organization_id=org_a.id, user_id=user_a.id, role_id=mgr_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=reader_a.id, role_id=reader_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_b.id, user_id=user_b.id, role_id=mgr_role.id, status="active"))
    db.commit()

    with TestClient(app) as client:
        yield {
            "client": client,
            "db": db,
            "upload_root": upload_root,
            "org_a": org_a,
            "org_b": org_b,
            "fac_a1": fac_a1,
            "fac_b1": fac_b1,
            "user_a": user_a,
            "reader_a": reader_a,
            "user_b": user_b,
            "refs_a": {
                "energy_source_id": src_a.id,
                "equipment_id": eq_a.id,
                "shift_id": shift_a.id,
                "tariff_id": tariff_a.id,
                "production_order_ref_id": order_a.id,
            },
            "refs_b": {
                "energy_source_id": src_b.id,
                "equipment_id": eq_b.id,
                "shift_id": shift_b.id,
                "tariff_id": tariff_b.id,
                "production_order_ref_id": order_b.id,
            },
        }
    get_settings.cache_clear()


def test_upload_utf8_bom_18_column_csv_and_server_storage_path(seeded: dict[str, Any]) -> None:
    client, db, upload_root, org_a, fac_a1, user_a = (
        seeded["client"], seeded["db"], seeded["upload_root"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    )
    bom_bytes = b"\xef\xbb\xbf" + VALID_18_COL_CSV.encode("utf-8")
    body = _upload_csv(
        client,
        org_a.id,
        user_a.id,
        fac_a1.id,
        bom_bytes,
        filename="../../traversal_name.csv",
        category="combined",
        name="January Energy",
    )
    ds = body["dataset"]
    hist = body["upload_history"]

    assert ds["source_filename"] == "traversal_name.csv"
    assert ds["record_count"] == 2
    assert ds["column_mapping_json"]["energy"] == "energy_kwh"
    assert ds["column_mapping_json"]["backupEnergyKwh"] == "backup_energy_kwh"
    # Rows have not been ingested yet, so dataset MUST NOT claim analysisReady.
    assert ds["validation_summary_json"]["mappingComplete"] is True
    assert ds["validation_summary_json"]["rowsImported"] == 0
    assert ds["validation_summary_json"]["analysisReady"] is False
    assert ds["review_status"] == "pending_review"
    assert hist["upload_status"] == "validated"
    assert hist["rows_imported"] == 0
    assert hist["content_checksum"] and len(hist["content_checksum"]) == 64

    stored = upload_root / org_a.id / ds["id"] / f"{hist['id']}.csv"
    assert stored.exists()
    assert not (upload_root / "traversal_name.csv").exists()
    assert any(a.action == "dataset.uploaded" and a.entity_id == ds["id"] for a in db.audit_logs)


def test_upload_rejects_bad_type_encoding_oversize_binary_and_malformed_csv(seeded: dict[str, Any]) -> None:
    client, upload_root, org_a, fac_a1, user_a = (
        seeded["client"], seeded["upload_root"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    )
    url = f"/api/v1/organizations/{org_a.id}/datasets/upload"
    hdrs = _auth_header(user_a.id)
    form = {"facility_id": fac_a1.id, "category": "energy"}

    assert client.post(url, headers=hdrs, data=form, files={"file": ("bad.exe", b"a,b\n1,2\n", "text/csv")}).status_code == 400
    assert client.post(url, headers=hdrs, data=form, files={"file": ("bad.csv", b"a,b\n1,2\n", "application/json")}).status_code == 400
    assert client.post(url, headers=hdrs, data=form, files={"file": ("empty.csv", b"", "text/csv")}).status_code == 400
    big = b"timestamp,energy_kwh\n" + (b"2026-01-01,10\n" * 1000)
    assert client.post(url, headers=hdrs, data=form, files={"file": ("big.csv", big, "text/csv")}).status_code == 413
    assert client.post(url, headers=hdrs, data=form, files={"file": ("bin.csv", b"a,b\x00c\n1,2\n", "text/csv")}).status_code == 400
    assert client.post(url, headers=hdrs, data=form, files={"file": ("latin.csv", b"\xff\xfe\x00\x00", "text/csv")}).status_code == 400
    assert client.post(url, headers=hdrs, data=form, files={"file": ("badquote.csv", b'timestamp,energy_kwh\n"2026-01-01,10\n', "text/csv")}).status_code == 400

    staging = upload_root / "_staging"
    if staging.exists():
        assert list(staging.iterdir()) == []


def test_ingest_18_column_csv_maps_all_fields_provenance_and_cost_origins(seeded: dict[str, Any]) -> None:
    client, db, upload_root, org_a, fac_a1, user_a, refs_a = (
        seeded["client"], seeded["db"], seeded["upload_root"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"], seeded["refs_a"]
    )
    csv_text = (
        "timestamp,energy_kwh,demand_kw,production_output,energy_source,"
        "grid_disruption_status,disruption_duration_min,downtime_duration_min,"
        "lost_production_units,backup_energy_kwh,backup_energy_cost,"
        "production_order_id,production_deadline,equipment,shift,"
        "operational_category,tariff_rate,energy_cost\n"
        "2026-01-10T08:00:00Z,120.5,45.2,300,grid,normal,0,0,0,0,0,ORD-1,2026-01-15,CNC-1,Day,Machining,0.12,14.46\n"
        "2026-01-10T09:00:00Z,140.0,52.0,280,hybrid,outage,25,20,40,18.5,6.40,ORD-1,2026-01-15,CNC-1,Day,Machining,0.15,\n"
        "2026-01-10T10:00:00Z,100.0,40.0,250,grid,normal,0,0,0,0,0,ORD-1,2026-01-15,CNC-1,Day,Machining,,\n"
    )
    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, csv_text.encode("utf-8"), category="combined")
    ds_id = up["dataset"]["id"]
    up_hist_id = up["upload_history"]["id"]
    stored_path = upload_root / org_a.id / ds_id / f"{up_hist_id}.csv"
    assert stored_path.exists()

    r_ing = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest",
        headers=_auth_header(user_a.id),
        json={"source_energy_unit": "auto", **refs_a},
    )
    assert r_ing.status_code == 200, r_ing.text
    body = r_ing.json()
    assert body["rows_total"] == 3
    assert body["rows_imported"] == 3
    assert body["rows_rejected"] == 0
    assert body["duplicate_rows_skipped"] == 0
    assert body["total_imported_records"] == 3
    assert body["source_energy_unit_applied"] == "kWh"
    assert body["upload_history"]["upload_status"] == "imported"
    assert body["dataset"]["validation_summary_json"]["rowsImported"] == 3
    assert body["dataset"]["validation_summary_json"]["analysisReady"] is True

    # Original CSV file preserved on disk after ingestion
    assert stored_path.exists()

    recs = sorted((r for r in db.energy_records if r.dataset_id == ds_id), key=lambda r: r.row_index)
    assert len(recs) == 3
    assert [r.row_index for r in recs] == [0, 1, 2]

    first = recs[0]
    assert first.energy_kwh == Decimal("120.5000")
    assert first.demand_kw == Decimal("45.2000")
    assert first.production_output == Decimal("300.0000")
    assert first.energy_source_label == "grid"
    assert first.grid_disruption_status == "normal"
    assert first.is_disruption_event is False
    assert first.production_order_code == "ORD-1"
    assert first.equipment_label == "CNC-1"
    assert first.shift_label == "Day"
    assert first.operational_category == "Machining"
    assert first.tariff_rate == Decimal("0.120000")
    assert first.energy_cost == Decimal("14.4600")
    assert first.data_origin == "observed_upload"
    assert first.energy_cost_origin == "observed_upload"
    assert first.is_interpolated is False
    assert first.raw_row_json and first.raw_row_json["energy_kwh"] == "120.5"
    assert first.record_hash and len(first.record_hash) == 64
    assert first.equipment_id == refs_a["equipment_id"]
    assert first.tariff_id == refs_a["tariff_id"]

    # Row 2 computes energy_cost honestly from energy_kwh * tariff_rate
    second = recs[1]
    assert second.grid_disruption_status == "unplanned_outage"
    assert second.is_disruption_event is True
    assert second.backup_energy_kwh == Decimal("18.5000")
    assert second.backup_energy_cost == Decimal("6.4000")
    assert second.energy_cost == Decimal("21.0000")
    assert second.energy_cost_origin == "computed_from_tariff"

    # Row 3 leaves energy_cost as None with origin 'missing' (never fabricates 0)
    third = recs[2]
    assert third.energy_cost is None
    assert third.energy_cost_origin == "missing"

    # Quality endpoint reports accurate imported counts
    r_q = client.get(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/quality", headers=_auth_header(user_a.id))
    assert r_q.status_code == 200
    assert r_q.json()["imported_record_count"] == 3
    assert r_q.json()["validation_summary"]["rowsImported"] == 3

    # Audit log captures ingestion metadata without raw row payloads
    audit = next(a for a in db.audit_logs if a.action == "dataset.records_ingested" and a.entity_id == ds_id)
    assert audit.changes_json["rows_imported"] == 3
    assert "raw_row_json" not in audit.changes_json


def test_ingest_production_only_rows_never_fabricates_energy(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, PRODUCTION_ONLY_CSV.encode("utf-8"), category="production")
    ds_id = up["dataset"]["id"]

    r_ing = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest",
        headers=_auth_header(user_a.id),
        json={},
    )
    assert r_ing.status_code == 200, r_ing.text
    body = r_ing.json()
    assert body["rows_imported"] == 2
    assert body["source_energy_unit_applied"] == "not_applicable"

    recs = [r for r in db.energy_records if r.dataset_id == ds_id]
    assert len(recs) == 2
    assert all(r.energy_kwh is None for r in recs)
    assert all(r.energy_cost is None and r.energy_cost_origin == "missing" for r in recs)
    assert all(r.production_output is not None for r in recs)


def test_ingest_mwh_conversion_and_gj_rejection(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]

    # Auto-detect MWh from column header
    mwh_csv = "timestamp,energy_mwh\n2026-01-10T08:00:00Z,1.25\n"
    up_auto = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, mwh_csv.encode("utf-8"), category="energy")
    r_auto = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{up_auto['dataset']['id']}/ingest",
        headers=_auth_header(user_a.id),
        json={"source_energy_unit": "auto"},
    )
    assert r_auto.status_code == 200
    assert r_auto.json()["source_energy_unit_applied"] == "MWh"
    rec_auto = next(r for r in db.energy_records if r.dataset_id == up_auto["dataset"]["id"])
    assert rec_auto.energy_kwh == Decimal("1250.0000")

    # Explicit MWh override when header lacks unit
    plain_csv = "timestamp,energy\n2026-01-10T08:00:00Z,0.5\n"
    up_exp = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, plain_csv.encode("utf-8"), category="energy")
    r_exp = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{up_exp['dataset']['id']}/ingest",
        headers=_auth_header(user_a.id),
        json={"source_energy_unit": "MWh"},
    )
    assert r_exp.status_code == 200
    assert r_exp.json()["source_energy_unit_applied"] == "MWh"
    rec_exp = next(r for r in db.energy_records if r.dataset_id == up_exp["dataset"]["id"])
    assert rec_exp.energy_kwh == Decimal("500.0000")

    # Ambiguous GJ auto-conversion MUST be rejected
    gj_csv = "timestamp,energy\n2026-01-10T08:00:00Z,10\n"
    up_gj = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, gj_csv.encode("utf-8"), category="energy", energy_unit="GJ")
    r_gj = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{up_gj['dataset']['id']}/ingest",
        headers=_auth_header(user_a.id),
        json={"source_energy_unit": "auto"},
    )
    assert r_gj.status_code == 400
    assert r_gj.json()["error"]["code"] == "UNSUPPORTED_SOURCE_UNIT"


def test_ingest_normalizes_booleans_and_disruption_statuses(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    csv_text = (
        "timestamp,energy_kwh,grid_disruption_status,disruption_duration_min\n"
        "2026-01-10T01:00:00Z,10,Yes,15\n"
        "2026-01-10T02:00:00Z,10,No,0\n"
        "2026-01-10T03:00:00Z,10,1,5\n"
        "2026-01-10T04:00:00Z,10,0,0\n"
        "2026-01-10T05:00:00Z,10,planned outage,30\n"
        "2026-01-10T06:00:00Z,10,load shedding,45\n"
        "2026-01-10T07:00:00Z,10,backup generator,20\n"
        "2026-01-10T08:00:00Z,10,weird_vendor_note,0\n"
    )
    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, csv_text.encode("utf-8"), category="energy")
    r_ing = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{up['dataset']['id']}/ingest",
        headers=_auth_header(user_a.id),
        json={},
    )
    assert r_ing.status_code == 200
    recs = sorted((r for r in db.energy_records if r.dataset_id == up["dataset"]["id"]), key=lambda r: r.row_index)
    assert [(r.grid_disruption_status, r.is_disruption_event) for r in recs] == [
        ("disrupted", True),
        ("normal", False),
        ("disrupted", True),
        ("normal", False),
        ("planned_outage", True),
        ("load_shedding", True),
        ("backup_active", True),
        ("unknown", False),
    ]
    assert all(r.grid_disruption_status in DISRUPTION_STATUSES for r in recs)


def test_ingest_rejects_invalid_rows_and_all_invalid_csv_marks_rejected(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]

    # Partial invalid CSV: rejects bad timestamp, non-numeric, negative, and overflow without zero-fabrication
    mixed_csv = (
        "timestamp,energy_kwh,demand_kw\n"
        "2026-01-10T08:00:00Z,100.0,40.0\n"
        "not-a-date,50.0,20.0\n"
        "2026-01-10T09:00:00Z,abc,20.0\n"
        "2026-01-10T10:00:00Z,-5.0,20.0\n"
        "2026-01-10T11:00:00Z,99999999999999.0,20.0\n"
    )
    up_mix = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, mixed_csv.encode("utf-8"), category="energy")
    r_mix = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{up_mix['dataset']['id']}/ingest",
        headers=_auth_header(user_a.id),
        json={},
    )
    assert r_mix.status_code == 200
    body_mix = r_mix.json()
    assert body_mix["rows_total"] == 5
    assert body_mix["rows_imported"] == 1
    assert body_mix["rows_rejected"] == 4
    assert body_mix["total_imported_records"] == 1
    assert len(body_mix["row_errors_sample"]) == 4
    assert body_mix["upload_history"]["upload_status"] == "imported"
    assert len([r for r in db.energy_records if r.dataset_id == up_mix["dataset"]["id"]]) == 1

    # All-invalid CSV: marks upload_status='rejected' and keeps analysisReady=False
    bad_csv = (
        "timestamp,energy_kwh\n"
        "bad-ts,10\n"
        "2026-01-10T08:00:00Z,-1\n"
    )
    up_bad = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, bad_csv.encode("utf-8"), category="energy")
    r_bad = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{up_bad['dataset']['id']}/ingest",
        headers=_auth_header(user_a.id),
        json={},
    )
    assert r_bad.status_code == 200
    body_bad = r_bad.json()
    assert body_bad["rows_imported"] == 0
    assert body_bad["rows_rejected"] == 2
    assert body_bad["upload_history"]["upload_status"] == "rejected"
    assert body_bad["dataset"]["validation_summary_json"]["analysisReady"] is False
    assert body_bad["dataset"]["review_status"] == "pending_review"


def test_ingest_deduplicates_within_csv_and_on_repeat_calls_preserving_existing_rows(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    dup_csv = (
        "timestamp,energy_kwh\n"
        "2026-01-10T08:00:00Z,100.0\n"
        "2026-01-10T08:00:00Z,100.0\n"
        "2026-01-10T09:00:00Z,125.0\n"
    )
    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, dup_csv.encode("utf-8"), category="energy")
    ds_id = up["dataset"]["id"]

    r1 = client.post(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest", headers=_auth_header(user_a.id), json={})
    assert r1.status_code == 200
    assert r1.json()["rows_imported"] == 2
    assert r1.json()["duplicate_rows_skipped"] == 1
    assert r1.json()["total_imported_records"] == 2

    recs_after_first = sorted((r for r in db.energy_records if r.dataset_id == ds_id), key=lambda r: r.row_index)
    original_ids = [r.id for r in recs_after_first]
    assert [r.row_index for r in recs_after_first] == [0, 1]

    # Repeat ingest MUST skip all 3 rows, keep original EnergyRecord IDs untouched, and keep original CSV readable
    r2 = client.post(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest", headers=_auth_header(user_a.id), json={})
    assert r2.status_code == 200
    assert r2.json()["rows_imported"] == 0
    assert r2.json()["duplicate_rows_skipped"] == 3
    assert r2.json()["total_imported_records"] == 2
    assert r2.json()["upload_history"]["upload_status"] == "validated"

    recs_after_second = sorted((r for r in db.energy_records if r.dataset_id == ds_id), key=lambda r: r.row_index)
    assert [r.id for r in recs_after_second] == original_ids
    assert [r.row_index for r in recs_after_second] == [0, 1]


def test_ingest_bounded_batch_deduplication_across_batches_and_existing_rows(
    seeded: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    # Force small batch size so incoming CSV spans multiple flushed batches.
    monkeypatch.setattr(dataset_service, "INGEST_BATCH_SIZE", 2)

    csv_text = (
        "timestamp,energy_kwh\n"
        "2026-01-10T01:00:00Z,10.0000\n"  # matches pre-existing row_index=5 (batch 1)
        "2026-01-10T02:00:00Z,20.0000\n"  # new (batch 1) -> flushes batch 1
        "2026-01-10T03:00:00Z,30.0000\n"  # new (batch 2)
        "2026-01-10T03:00:00Z,30.0000\n"  # true intra-batch duplicate (batch 2)
        "2026-01-10T04:00:00Z,40.0000\n"  # new (batch 2) -> flushes batch 2
        "2026-01-10T02:00:00Z,20.0000\n"  # cross-batch duplicate (from batch 1)
        "2026-01-10T05:00:00Z,50.0000\n"  # new (batch 3) -> flushes batch 3
        "2026-01-10T01:00:00Z,10.0000\n"  # cross-batch duplicate matching pre-existing row (batch 4)
    )
    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, csv_text.encode("utf-8"), category="energy")
    ds_id = up["dataset"]["id"]

    # Seed a pre-existing historical EnergyRecord at row_index=5 matching row 1 of the CSV.
    existing_fields: dict[str, Any] = {
        "recorded_at": datetime(2026, 1, 10, 1, 0, 0, tzinfo=timezone.utc),
        "energy_kwh": Decimal("10.0000"),
        "demand_kw": None,
        "production_output": None,
        "energy_source_label": None,
        "grid_disruption_status": None,
        "is_disruption_event": False,
        "disruption_duration_min": None,
        "downtime_duration_min": None,
        "lost_production_units": None,
        "backup_energy_kwh": None,
        "backup_energy_cost": None,
        "production_order_code": None,
        "production_deadline": None,
        "equipment_label": None,
        "shift_label": None,
        "operational_category": None,
        "tariff_rate": None,
        "energy_cost": None,
    }
    existing_hash = compute_energy_record_hash(existing_fields)
    pre_existing = EnergyRecord(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_id,
        row_index=5,
        record_hash=existing_hash,
        **existing_fields,
    )
    db.add(pre_existing)
    db.commit()
    pre_existing_id = pre_existing.id

    db.max_row_index_queries = 0
    db.hash_lookup_queries = 0
    db.full_energy_record_loads = 0

    r1 = client.post(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest", headers=_auth_header(user_a.id), json={})
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["rows_total"] == 8
    assert b1["rows_imported"] == 4
    assert b1["duplicate_rows_skipped"] == 4
    assert b1["total_imported_records"] == 5

    # Must use MAX(row_index) aggregate + batched record_hash lookups; never load all EnergyRecord rows.
    assert db.full_energy_record_loads == 0
    assert db.max_row_index_queries == 1
    assert db.hash_lookup_queries == 4
    assert db.hash_lookup_queries < b1["rows_total"]

    recs = sorted((r for r in db.energy_records if r.dataset_id == ds_id), key=lambda r: r.row_index)
    assert [r.row_index for r in recs] == [5, 6, 7, 8, 9]
    assert recs[0].id == pre_existing_id

    # Repeat ingestion skips all 8 rows and preserves existing records and row_index values.
    db.max_row_index_queries = 0
    db.hash_lookup_queries = 0
    r2 = client.post(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest", headers=_auth_header(user_a.id), json={})
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["rows_imported"] == 0
    assert b2["duplicate_rows_skipped"] == 8
    assert b2["total_imported_records"] == 5
    assert db.full_energy_record_loads == 0
    assert db.max_row_index_queries == 1
    assert db.hash_lookup_queries > 0
    assert db.hash_lookup_queries < b2["rows_total"]
    recs_after = sorted((r for r in db.energy_records if r.dataset_id == ds_id), key=lambda r: r.row_index)
    assert [r.row_index for r in recs_after] == [5, 6, 7, 8, 9]
    assert recs_after[0].id == pre_existing_id


def test_cross_tenant_rbac_fk_validation_and_mapping_validation(seeded: dict[str, Any]) -> None:
    client, org_a, org_b, fac_a1, fac_b1, user_a, reader_a, user_b, refs_b = (
        seeded["client"],
        seeded["org_a"],
        seeded["org_b"],
        seeded["fac_a1"],
        seeded["fac_b1"],
        seeded["user_a"],
        seeded["reader_a"],
        seeded["user_b"],
        seeded["refs_b"],
    )
    # Cross-tenant facility upload rejected
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/upload",
        headers=_auth_header(user_a.id),
        data={"facility_id": fac_b1.id, "category": "energy"},
        files={"file": ("data.csv", VALID_18_COL_CSV.encode("utf-8"), "text/csv")},
    ).status_code == 404

    # Reader lacks datasets:manage
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/upload",
        headers=_auth_header(reader_a.id),
        data={"facility_id": fac_a1.id, "category": "energy"},
        files={"file": ("data.csv", VALID_18_COL_CSV.encode("utf-8"), "text/csv")},
    ).status_code == 403

    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, VALID_18_COL_CSV.encode("utf-8"), category="combined")
    ds_id = up["dataset"]["id"]

    # Reader cannot ingest
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest",
        headers=_auth_header(reader_a.id),
        json={},
    ).status_code == 403

    # Cross-tenant FK overrides MUST be rejected with 404
    for key, cross_id in refs_b.items():
        r_fk = client.post(
            f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest",
            headers=_auth_header(user_a.id),
            json={key: cross_id},
        )
        assert r_fk.status_code == 404, f"Expected 404 for cross-tenant {key}, got {r_fk.status_code}"

    # Org B cannot access Org A dataset endpoints
    hdrs_b = _auth_header(user_b.id)
    assert client.get(f"/api/v1/organizations/{org_b.id}/datasets/{ds_id}", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/datasets/{ds_id}/history", headers=hdrs_b).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_b.id}/datasets/{ds_id}/quality", headers=hdrs_b).status_code == 404
    assert client.post(f"/api/v1/organizations/{org_b.id}/datasets/{ds_id}/ingest", headers=hdrs_b, json={}).status_code == 404

    # Unknown header name rejected on remap
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/mapping",
        headers=_auth_header(user_a.id),
        json={"column_mapping": {"timestamp": "does_not_exist"}},
    ).status_code == 400

    # Reader can read quality & history
    assert client.get(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/quality", headers=_auth_header(reader_a.id)).status_code == 200
    assert client.get(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/history", headers=_auth_header(reader_a.id)).status_code == 200


def test_review_gate_readiness_lifecycle_and_soft_archive_preserves_records(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    hdrs = _auth_header(user_a.id)

    # Header-only CSV cannot be marked ready_for_analysis
    up_hdr = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, b"timestamp,energy_kwh\n", filename="empty_rows.csv", category="energy")
    hdr_id = up_hdr["dataset"]["id"]
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/datasets/{hdr_id}",
        headers=hdrs,
        json={"review_status": "ready_for_analysis"},
    ).status_code == 409

    # Valid CSV uploaded & validated, but NOT yet ingested -> MUST reject ready_for_analysis with 409
    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, VALID_18_COL_CSV.encode("utf-8"), filename="ops.csv", category="combined")
    ds_id = up["dataset"]["id"]
    r_premature = client.patch(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}",
        headers=hdrs,
        json={"review_status": "ready_for_analysis"},
    )
    assert r_premature.status_code == 409
    assert r_premature.json()["error"]["code"] == "DATASET_NOT_READY_FOR_ANALYSIS"

    # Ingest rows -> now ready_for_analysis is allowed
    r_ing = client.post(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest", headers=hdrs, json={})
    assert r_ing.status_code == 200
    assert r_ing.json()["rows_imported"] == 2
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}",
        headers=hdrs,
        json={"review_status": "ready_for_analysis"},
    ).status_code == 200

    # Remapping to an incomplete mapping resets review_status back to pending_review and analysisReady to False
    incomplete_mapping = dict(up["dataset"]["column_mapping_json"])
    incomplete_mapping["energy"] = None
    r_remap = client.patch(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/mapping",
        headers=hdrs,
        json={"column_mapping": incomplete_mapping},
    )
    assert r_remap.status_code == 200
    assert r_remap.json()["review_status"] == "pending_review"
    assert r_remap.json()["validation_summary_json"]["analysisReady"] is False

    # Restore mapping and re-verify soft-archive preserves historical EnergyRecord & upload history
    r_restore = client.patch(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/mapping",
        headers=hdrs,
        json={"column_mapping": up["dataset"]["column_mapping_json"]},
    )
    assert r_restore.status_code == 200
    assert r_restore.json()["validation_summary_json"]["analysisReady"] is True

    r_del = client.delete(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}", headers=hdrs)
    assert r_del.status_code == 200
    assert r_del.json()["archived_at"] is not None
    assert r_del.json()["is_active"] is False
    assert len([rec for rec in db.energy_records if rec.dataset_id == ds_id]) == 2
    assert len([h for h in db.upload_history if h.dataset_id == ds_id]) == 2

    # Repeat archive returns 409
    assert client.post(f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/archive", headers=hdrs).status_code == 409


def test_upload_and_ingest_commit_failures_roll_back_cleanly(seeded: dict[str, Any]) -> None:
    client, db, upload_root, org_a, fac_a1, user_a = (
        seeded["client"], seeded["db"], seeded["upload_root"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    )
    # 1. Upload commit failure rolls back DB and deletes staged/promoted CSV
    db.fail_on_commit = RuntimeError("Simulated DB failure on upload")
    r_up_fail = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/upload",
        headers=_auth_header(user_a.id),
        data={"facility_id": fac_a1.id, "category": "energy"},
        files={"file": ("rollback.csv", VALID_18_COL_CSV.encode("utf-8"), "text/csv")},
    )
    assert r_up_fail.status_code == 500
    assert db.rollbacks == 1
    assert db.datasets == []
    assert db.upload_history == []
    assert db.audit_logs == []
    remaining_csvs = list(upload_root.rglob("*.csv")) if upload_root.exists() else []
    assert remaining_csvs == []

    # 2. Ingest commit failure rolls back EnergyRecord, history, Dataset mutations, and AuditLog,
    #    while preserving the original uploaded CSV file on disk.
    up = _upload_csv(client, org_a.id, user_a.id, fac_a1.id, VALID_18_COL_CSV.encode("utf-8"), category="combined")
    ds_id = up["dataset"]["id"]
    hist_id = up["upload_history"]["id"]
    stored_path = upload_root / org_a.id / ds_id / f"{hist_id}.csv"
    audit_count_before = len(db.audit_logs)
    hist_count_before = len(db.upload_history)

    db.fail_on_commit = RuntimeError("Simulated DB failure on ingest")
    r_ing_fail = client.post(
        f"/api/v1/organizations/{org_a.id}/datasets/{ds_id}/ingest",
        headers=_auth_header(user_a.id),
        json={},
    )
    assert r_ing_fail.status_code == 500
    assert db.rollbacks == 2
    assert db.energy_records == []
    assert len(db.upload_history) == hist_count_before
    assert len(db.audit_logs) == audit_count_before
    ds_obj = next(d for d in db.datasets if d.id == ds_id)
    assert ds_obj.validation_summary_json["analysisReady"] is False
    assert ds_obj.validation_summary_json["rowsImported"] == 0
    assert stored_path.exists()
