"""Automated mocked-session tests for Phase 4.3.4 Energy Analytics, Disruption & Backup APIs.

Uses dependency-overridden in-memory fake sessions (zero database connections and zero
external services).
"""

from __future__ import annotations

from collections.abc import Iterator
import copy
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import create_app
from app.models.analytics import EnergyAnalyticsSnapshot
from app.models.disruption import BackupEnergyLog, DisruptionInvestigation, GridDisruptionEvent
from app.models.energy import (
    Dataset,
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
from app.models.production import DowntimeRecord, ProductionOrder
from app.models.reporting import AuditLog
from app.services.auth_service import OPERATIONS_MANAGER_PERMISSION_CATALOG

TEST_JWT_SECRET = "test_only_energy_disruption_key_0123456789abcdef0123456789abcdef"


@dataclass
class _FakeMappingsResult:
    rows: list[dict[str, Any]] = field(default_factory=list)

    def one(self) -> dict[str, Any]:
        if len(self.rows) != 1:
            raise AssertionError(f"Expected exactly 1 mapping row, got {len(self.rows)}")
        return dict(self.rows[0])

    def first(self) -> dict[str, Any] | None:
        return dict(self.rows[0]) if self.rows else None

    def all(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows]


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)

    def mappings(self) -> _FakeMappingsResult:
        return _FakeMappingsResult(list(self.rows))


class Phase434FakeSession:
    """In-memory SQLAlchemy Session double supporting Phase 4.3.4 domain models and filters."""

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
        self.energy_records: list[EnergyRecord] = []
        self.snapshots: list[EnergyAnalyticsSnapshot] = []
        self.disruption_events: list[GridDisruptionEvent] = []
        self.investigations: list[DisruptionInvestigation] = []
        self.backup_logs: list[BackupEnergyLog] = []
        self.downtime_records: list[DowntimeRecord] = []
        self.audit_logs: list[AuditLog] = []
        self._pending_adds: list[tuple[list[Any], Any]] = []
        self._snapshots_by_id: dict[int, dict[str, Any]] = {}
        self.commits: int = 0
        self.rollbacks: int = 0
        self.fail_on_commit: Exception | None = None
        self.analytics_full_row_loads: int = 0
        self.execute_aggregate_queries: int = 0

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
            (EnergyRecord, self.energy_records),
            (EnergyAnalyticsSnapshot, self.snapshots),
            (GridDisruptionEvent, self.disruption_events),
            (DisruptionInvestigation, self.investigations),
            (BackupEnergyLog, self.backup_logs),
            (DowntimeRecord, self.downtime_records),
            (AuditLog, self.audit_logs),
        )
        for cls, bucket in mapping:
            if isinstance(obj, cls):
                return bucket
        return None

    def _all_mutable_objects(self) -> list[Any]:
        return (
            self.energy_records
            + self.disruption_events
            + self.investigations
            + self.backup_logs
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

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            err = self.fail_on_commit
            self.fail_on_commit = None
            raise err
        self._pending_adds.clear()
        self._take_snapshots()
        self.commits += 1

    def rollback(self) -> None:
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

    def _extract_filters(self, stmt: Any) -> list[tuple[str, str, str, Any]]:
        filters: list[tuple[str, str, str, Any]] = []
        for criterion in getattr(stmt, "_where_criteria", ()):
            left = getattr(criterion, "left", None)
            right = getattr(criterion, "right", None)
            key = getattr(left, "key", None)
            table_name = getattr(getattr(left, "table", None), "name", None)
            op_name = getattr(getattr(criterion, "operator", None), "__name__", "")
            right_cls = right.__class__.__name__ if right is not None else ""
            if right_cls == "True_":
                val: Any = True
            elif right_cls == "False_":
                val = False
            elif right_cls == "Null":
                val = None
            else:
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
        if op == "is_not":
            return attr is not val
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
            "energy_records": self.energy_records,
            "energy_analytics_snapshots": self.snapshots,
            "grid_disruption_events": self.disruption_events,
            "disruption_investigations": self.investigations,
            "backup_energy_logs": self.backup_logs,
            "downtime_records": self.downtime_records,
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
            rows = self._filter_rows(table, filters)
            return max((r.row_index for r in rows), default=None)
        rows = self._filter_rows(table, filters)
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
        if table in ("energy_records", "grid_disruption_events", "backup_energy_logs", "downtime_records"):
            self.analytics_full_row_loads += 1
        rows = self._filter_rows(table, filters)
        if table == "energy_records":
            rows.sort(key=lambda r: (r.recorded_at, r.row_index), reverse=True)
        elif table == "grid_disruption_events":
            rows.sort(key=lambda e: (e.started_at, e.id), reverse=True)
        elif table == "disruption_investigations":
            rows.sort(key=lambda i: (i.created_at, i.id), reverse=True)
        elif table == "backup_energy_logs":
            rows.sort(key=lambda b: (b.started_at, b.id), reverse=True)
        elif table == "energy_analytics_snapshots":
            rows.sort(key=lambda s: (s.computed_at, s.id), reverse=True)
        return _FakeResult(self._apply_offset_limit(stmt, rows))

    @staticmethod
    def _sql_sum(values: list[Any]) -> Decimal | None:
        non_null = [v if isinstance(v, Decimal) else Decimal(str(v)) for v in values if v is not None]
        if not non_null:
            return None
        total = Decimal("0")
        for v in non_null:
            total += v
        return total

    @staticmethod
    def _sql_avg(values: list[Any]) -> Decimal | None:
        non_null = [v if isinstance(v, Decimal) else Decimal(str(v)) for v in values if v is not None]
        if not non_null:
            return None
        total = Decimal("0")
        for v in non_null:
            total += v
        return total / Decimal(len(non_null))

    @staticmethod
    def _sql_min(values: list[Any]) -> Any:
        non_null = [v for v in values if v is not None]
        return min(non_null) if non_null else None

    @staticmethod
    def _sql_max(values: list[Any]) -> Any:
        non_null = [v for v in values if v is not None]
        return max(non_null) if non_null else None

    @staticmethod
    def _sql_count(values: list[Any]) -> int:
        return sum(1 for v in values if v is not None)

    @staticmethod
    def _is_paired(r: EnergyRecord) -> bool:
        return r.energy_kwh is not None and r.production_output is not None and r.production_output > 0

    @staticmethod
    def _utc_bucket(dt: datetime, interval: str) -> str:
        utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        if interval == "hourly":
            return utc_dt.strftime("%Y-%m-%dT%H:00Z")
        if interval == "daily":
            return utc_dt.strftime("%Y-%m-%d")
        if interval == "weekly":
            iso_year, iso_week, _ = utc_dt.isocalendar()
            return f"{iso_year}-W{iso_week:02d}"
        return utc_dt.strftime("%Y-%m")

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

        table = self._primary_table(stmt)
        rows = self._filter_rows(table, filters)
        self.execute_aggregate_queries += 1

        if table == "energy_records":
            if "paired_intensity_count" in text:
                paired_rows = [r for r in rows if self._is_paired(r)]
                disruption_present = sum(
                    1
                    for r in rows
                    if r.grid_disruption_status is not None
                    or r.disruption_duration_min is not None
                    or bool(r.is_disruption_event)
                )
                return _FakeResult(
                    [
                        {
                            "record_count": len(rows),
                            "valid_energy_count": self._sql_count([r.energy_kwh for r in rows]),
                            "valid_demand_count": self._sql_count([r.demand_kw for r in rows]),
                            "valid_production_count": self._sql_count([r.production_output for r in rows]),
                            "valid_cost_count": self._sql_count([r.energy_cost for r in rows]),
                            "valid_tariff_count": self._sql_count([r.tariff_rate for r in rows]),
                            "total_energy_kwh": self._sql_sum([r.energy_kwh for r in rows]),
                            "avg_energy_kwh": self._sql_avg([r.energy_kwh for r in rows]),
                            "min_energy_kwh": self._sql_min([r.energy_kwh for r in rows]),
                            "max_energy_kwh": self._sql_max([r.energy_kwh for r in rows]),
                            "total_production_output": self._sql_sum([r.production_output for r in rows]),
                            "total_energy_cost": self._sql_sum([r.energy_cost for r in rows]),
                            "avg_tariff_rate": self._sql_avg([r.tariff_rate for r in rows]),
                            "peak_demand_kw": self._sql_max([r.demand_kw for r in rows]),
                            "paired_intensity_count": len(paired_rows) if rows else None,
                            "paired_energy_sum": self._sql_sum([r.energy_kwh for r in paired_rows]),
                            "paired_prod_sum": self._sql_sum([r.production_output for r in paired_rows]),
                            "disruption_present_count": disruption_present if rows else None,
                            "disruption_event_count": sum(1 for r in rows if bool(r.is_disruption_event)) if rows else None,
                            "energy_record_disruption_minutes": self._sql_sum([r.disruption_duration_min for r in rows]),
                            "energy_record_backup_kwh": self._sql_sum([r.backup_energy_kwh for r in rows]),
                            "energy_record_backup_cost": self._sql_sum([r.backup_energy_cost for r in rows]),
                            "energy_record_downtime_minutes": self._sql_sum([r.downtime_duration_min for r in rows]),
                            "energy_record_lost_units": self._sql_sum([r.lost_production_units for r in rows]),
                        }
                    ]
                )

            if "group by" in text and "energy_records.data_origin" in text:
                counts: dict[str, int] = {}
                for r in rows:
                    counts[r.data_origin] = counts.get(r.data_origin, 0) + 1
                return _FakeResult(list(counts.items()))

            if "norm_label" in text:
                is_eq = "energy_records.equipment_id" in text
                id_attr = "equipment_id" if is_eq else "energy_source_id"
                label_attr = "equipment_label" if is_eq else "energy_source_label"
                groups: dict[tuple[str | None, str | None], list[EnergyRecord]] = {}
                for r in rows:
                    ref_id = getattr(r, id_attr)
                    lbl = getattr(r, label_attr)
                    norm_lbl = lbl.lower() if lbl is not None else None
                    groups.setdefault((ref_id, norm_lbl), []).append(r)
                out: list[dict[str, Any]] = []
                for (ref_id, norm_lbl), g_rows in groups.items():
                    paired_rows = [r for r in g_rows if self._is_paired(r)]
                    out.append(
                        {
                            "ref_id": ref_id,
                            "norm_label": norm_lbl,
                            "display_label": self._sql_min([getattr(r, label_attr) for r in g_rows]),
                            "record_count": len(g_rows),
                            "total_energy_kwh": self._sql_sum([r.energy_kwh for r in g_rows]),
                            "total_energy_cost": self._sql_sum([r.energy_cost for r in g_rows]),
                            "valid_cost_count": self._sql_count([r.energy_cost for r in g_rows]),
                            "total_production_output": self._sql_sum([r.production_output for r in g_rows]),
                            "peak_demand_kw": self._sql_max([r.demand_kw for r in g_rows]),
                            "paired_count": len(paired_rows),
                            "paired_energy_sum": self._sql_sum([r.energy_kwh for r in paired_rows]),
                            "paired_prod_sum": self._sql_sum([r.production_output for r in paired_rows]),
                        }
                    )
                return _FakeResult(out)

            if "group by" in text and "energy_records.energy_cost_origin" in text:
                if "energy_records.equipment_id" in text or "energy_records.energy_source_id" in text:
                    is_eq = "energy_records.equipment_id" in text
                    id_attr = "equipment_id" if is_eq else "energy_source_id"
                    label_attr = "equipment_label" if is_eq else "energy_source_label"
                    dim_counts: dict[tuple[str | None, str | None, str], int] = {}
                    for r in rows:
                        ref_id = getattr(r, id_attr)
                        lbl = getattr(r, label_attr)
                        norm_lbl = lbl.lower() if lbl is not None else None
                        key = (ref_id, norm_lbl, r.energy_cost_origin)
                        dim_counts[key] = dim_counts.get(key, 0) + 1
                    return _FakeResult([(k[0], k[1], k[2], v) for k, v in dim_counts.items()])
                cost_counts: dict[str, int] = {}
                for r in rows:
                    cost_counts[r.energy_cost_origin] = cost_counts.get(r.energy_cost_origin, 0) + 1
                return _FakeResult(list(cost_counts.items()))

            if "as bucket" in text and "group by" in text:
                param_text = ""
                try:
                    param_text = " ".join(str(v) for v in stmt.compile().params.values()).lower()
                except Exception:
                    param_text = ""
                probe = f"{text} {param_text}"
                if "hh24" in probe or "%h" in probe:
                    interval = "hourly"
                elif "iyyy" in probe or "%w" in probe:
                    interval = "weekly"
                elif "yyyy-mm-dd" in probe or "%y-%m-%d" in probe:
                    interval = "daily"
                else:
                    interval = "monthly"
                buckets: dict[str, list[EnergyRecord]] = {}
                for r in rows:
                    b = self._utc_bucket(r.recorded_at, interval)
                    buckets.setdefault(b, []).append(r)
                out = []
                for b in sorted(buckets.keys()):
                    b_rows = buckets[b]
                    paired_rows = [r for r in b_rows if self._is_paired(r)]
                    out.append(
                        {
                            "bucket": b,
                            "record_count": len(b_rows),
                            "total_energy_kwh": self._sql_sum([r.energy_kwh for r in b_rows]),
                            "avg_energy_kwh": self._sql_avg([r.energy_kwh for r in b_rows]),
                            "peak_demand_kw": self._sql_max([r.demand_kw for r in b_rows]),
                            "total_energy_cost": self._sql_sum([r.energy_cost for r in b_rows]),
                            "total_production_output": self._sql_sum([r.production_output for r in b_rows]),
                            "paired_count": len(paired_rows),
                            "paired_energy_sum": self._sql_sum([r.energy_kwh for r in paired_rows]),
                            "paired_prod_sum": self._sql_sum([r.production_output for r in paired_rows]),
                        }
                    )
                return _FakeResult(self._apply_offset_limit(stmt, out))

        if table == "grid_disruption_events" and "events_with_duration_count" in text:
            return _FakeResult(
                [
                    {
                        "event_count": len(rows),
                        "events_with_duration_count": self._sql_count([e.duration_minutes for e in rows]),
                        "total_duration_minutes": self._sql_sum([e.duration_minutes for e in rows]),
                    }
                ]
            )

        if table == "backup_energy_logs":
            if "group by" in text and "backup_energy_logs.currency_code" in text:
                bk_groups: dict[tuple[str, str], list[BackupEnergyLog]] = {}
                for b in rows:
                    bk_groups.setdefault((b.currency_code, b.cost_origin), []).append(b)
                return _FakeResult(
                    [
                        (
                            cur,
                            origin,
                            len(g_rows),
                            self._sql_count([b.total_cost for b in g_rows]),
                            self._sql_sum([b.total_cost for b in g_rows]),
                        )
                        for (cur, origin), g_rows in bk_groups.items()
                    ]
                )
            if "logs_with_cost_count" in text:
                return _FakeResult(
                    [
                        {
                            "log_count": len(rows),
                            "total_energy_kwh": self._sql_sum([b.energy_kwh for b in rows]),
                            "logs_with_cost_count": self._sql_count([b.total_cost for b in rows]),
                        }
                    ]
                )

        if table == "downtime_records":
            if "group by" in text and "downtime_records.currency_code" in text:
                dt_groups: dict[str, list[DowntimeRecord]] = {}
                for d in rows:
                    dt_groups.setdefault(d.currency_code, []).append(d)
                return _FakeResult(
                    [
                        (
                            cur,
                            len(g_rows),
                            self._sql_count([d.estimated_financial_loss for d in g_rows]),
                            self._sql_sum([d.estimated_financial_loss for d in g_rows]),
                        )
                        for cur, g_rows in dt_groups.items()
                    ]
                )
            if "records_with_lost_units_count" in text:
                return _FakeResult(
                    [
                        {
                            "record_count": len(rows),
                            "total_duration_minutes": self._sql_sum([d.duration_minutes for d in rows]),
                            "records_with_lost_units_count": self._sql_count([d.lost_production_units for d in rows]),
                            "total_lost_production_units": self._sql_sum([d.lost_production_units for d in rows]),
                            "records_with_financial_loss_count": self._sql_count([d.estimated_financial_loss for d in rows]),
                        }
                    ]
                )

        return _FakeResult([])


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


def _seed_role(db: Phase434FakeSession, code: str, perm_codes: list[str]) -> Role:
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

    db = Phase434FakeSession()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    mgr_role = _seed_role(db, "operations_manager", [p[0] for p in OPERATIONS_MANAGER_PERMISSION_CATALOG])
    reader_role = _seed_role(db, "energy_viewer", ["energy:read", "analytics:read"])

    org_a = Organization(name="Apex", slug="apex", is_active=True)
    org_b = Organization(name="Boreal", slug="boreal", is_active=True)
    db.add(org_a)
    db.add(org_b)

    fac_a1 = Facility(organization_id=org_a.id, name="Plant A1", code="A1", is_active=True)
    fac_a2 = Facility(organization_id=org_a.id, name="Plant A2", code="A2", is_active=True)
    fac_b1 = Facility(organization_id=org_b.id, name="Plant B1", code="B1", is_active=True)
    for f in (fac_a1, fac_a2, fac_b1):
        db.add(f)

    src_a_grid = EnergySource(organization_id=org_a.id, facility_id=fac_a1.id, code="GRID", name="Main Grid", source_type="grid")
    src_a_gen = EnergySource(organization_id=org_a.id, facility_id=fac_a1.id, code="GEN1", name="Diesel Gen", source_type="diesel_generator", is_backup=True)
    src_b_grid = EnergySource(organization_id=org_b.id, facility_id=fac_b1.id, code="GRID", name="Boreal Grid", source_type="grid")
    eq_a1 = Equipment(organization_id=org_a.id, facility_id=fac_a1.id, name="CNC-1")
    eq_b1 = Equipment(organization_id=org_b.id, facility_id=fac_b1.id, name="CNC-B")
    shift_a = ProductionShift(organization_id=org_a.id, facility_id=fac_a1.id, name="Day", start_time=time(8, 0), end_time=time(16, 0))
    tariff_a = ElectricityTariff(organization_id=org_a.id, facility_id=fac_a1.id, name="Flat A", base_rate_per_kwh=Decimal("0.120000"), effective_from=date(2026, 1, 1))
    ds_a1 = Dataset(organization_id=org_a.id, facility_id=fac_a1.id, name="Jan A1", source_filename="jan.csv", category="combined", review_status="ready_for_analysis")
    ds_b1 = Dataset(organization_id=org_b.id, facility_id=fac_b1.id, name="Jan B1", source_filename="jan_b.csv", category="combined", review_status="ready_for_analysis")
    for obj in (src_a_grid, src_a_gen, src_b_grid, eq_a1, eq_b1, shift_a, tariff_a, ds_a1, ds_b1):
        db.add(obj)

    alice = User(email="alice@apex.example", full_name="Alice", is_active=True, is_verified=True)
    viewer = User(email="bob@apex.example", full_name="Bob", is_active=True, is_verified=True)
    carol = User(email="carol@boreal.example", full_name="Carol", is_active=True, is_verified=True)
    for u in (alice, viewer, carol):
        db.add(u)

    db.add(OrganizationMembership(organization_id=org_a.id, user_id=alice.id, role_id=mgr_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=viewer.id, role_id=reader_role.id, status="active"))
    db.add(OrganizationMembership(organization_id=org_b.id, user_id=carol.id, role_id=mgr_role.id, status="active"))

    # Seed 2 imported CSV records in Org A (1 with cost/demand/production, 1 missing cost/demand/production)
    rec1 = EnergyRecord(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        equipment_id=eq_a1.id,
        energy_source_id=src_a_grid.id,
        shift_id=shift_a.id,
        row_index=0,
        recorded_at=datetime(2026, 1, 10, 8, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("100.0000"),
        demand_kw=Decimal("40.0000"),
        production_output=Decimal("200.0000"),
        energy_cost=Decimal("12.0000"),
        tariff_rate=Decimal("0.120000"),
        data_origin="observed_upload",
        energy_cost_origin="observed_upload",
        is_disruption_event=False,
    )
    rec2 = EnergyRecord(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        equipment_label="Kiln-2",
        energy_source_label="Backup Diesel",
        row_index=1,
        recorded_at=datetime(2026, 1, 11, 9, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("50.0000"),
        demand_kw=None,
        production_output=None,
        energy_cost=None,
        data_origin="observed_upload",
        energy_cost_origin="missing",
        grid_disruption_status="unplanned_outage",
        is_disruption_event=True,
        disruption_duration_min=Decimal("30.00"),
        backup_energy_kwh=Decimal("20.0000"),
        backup_energy_cost=Decimal("8.0000"),
    )
    rec_b = EnergyRecord(
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        dataset_id=ds_b1.id,
        row_index=0,
        recorded_at=datetime(2026, 1, 10, 8, 0, tzinfo=timezone.utc),
        energy_kwh=Decimal("999.0000"),
        data_origin="observed_upload",
        energy_cost_origin="missing",
        is_disruption_event=False,
    )
    dt_row = DowntimeRecord(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        source_dataset_id=ds_a1.id,
        interruption_type="grid_outage",
        started_at=datetime(2026, 1, 11, 9, 0, tzinfo=timezone.utc),
        duration_minutes=Decimal("30.00"),
        lost_production_units=Decimal("15.0000"),
        currency_code="USD",
        estimated_financial_loss=None,
    )
    snap_a = EnergyAnalyticsSnapshot(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a1.id,
        snapshot_key="jan-summary",
        total_energy_kwh=Decimal("150.0000"),
        computed_at=datetime(2026, 1, 12, 0, 0, tzinfo=timezone.utc),
    )
    for obj in (rec1, rec2, rec_b, dt_row, snap_a):
        db.add(obj)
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
            "src_a_grid": src_a_grid,
            "src_a_gen": src_a_gen,
            "src_b_grid": src_b_grid,
            "eq_a1": eq_a1,
            "eq_b1": eq_b1,
            "shift_a": shift_a,
            "tariff_a": tariff_a,
            "ds_a1": ds_a1,
            "ds_b1": ds_b1,
            "alice": alice,
            "viewer": viewer,
            "carol": carol,
            "rec1": rec1,
            "rec2": rec2,
            "rec_b": rec_b,
        }
    get_settings.cache_clear()


def test_energy_records_pagination_filtering_and_date_validation(seeded: dict[str, Any]) -> None:
    client, org_a, fac_a1, eq_a1, ds_a1, viewer = (
        seeded["client"], seeded["org_a"], seeded["fac_a1"], seeded["eq_a1"], seeded["ds_a1"], seeded["viewer"]
    )
    base = f"/api/v1/organizations/{org_a.id}/energy/records"
    hdrs = _auth(viewer.id)

    # Paginated list returns only Org A records (2, never Org B's 999 kWh row)
    r_all = client.get(f"{base}?page=1&page_size=1", headers=hdrs)
    assert r_all.status_code == 200
    assert r_all.json()["meta"]["total"] == 2
    assert r_all.json()["meta"]["total_pages"] == 2
    assert len(r_all.json()["items"]) == 1

    # Filter by equipment_id
    r_eq = client.get(f"{base}?equipment_id={eq_a1.id}", headers=hdrs)
    assert r_eq.status_code == 200
    assert len(r_eq.json()["items"]) == 1

    # Filter by disruption_only
    r_dis = client.get(f"{base}?disruption_only=true", headers=hdrs)
    assert r_dis.status_code == 200
    assert len(r_dis.json()["items"]) == 1
    assert r_dis.json()["items"][0]["grid_disruption_status"] == "unplanned_outage"

    # Invalid date range rejected with 400
    r_bad_range = client.get(
        f"{base}?start_at=2026-01-20T00:00:00Z&end_at=2026-01-10T00:00:00Z",
        headers=hdrs,
    )
    assert r_bad_range.status_code == 400
    assert r_bad_range.json()["error"]["code"] == "INVALID_DATE_RANGE"

    # Cross-tenant filter reference rejected with 404
    assert client.get(f"{base}?equipment_id={seeded['eq_b1'].id}", headers=hdrs).status_code == 404
    assert client.get(f"{base}?facility_id={seeded['fac_b1'].id}", headers=hdrs).status_code == 404
    assert client.get(f"{base}?dataset_id={seeded['ds_b1'].id}", headers=hdrs).status_code == 404
    assert client.get(f"{base}?energy_source_id={seeded['src_b_grid'].id}", headers=hdrs).status_code == 404

    # Detail cross-tenant access returns 404
    assert client.get(f"{base}/{seeded['rec_b'].id}", headers=hdrs).status_code == 404
    assert client.get(f"{base}/{seeded['rec1'].id}", headers=hdrs).status_code == 200

    # Valid facility & dataset filters pass
    r_fd = client.get(f"{base}?facility_id={fac_a1.id}&dataset_id={ds_a1.id}", headers=hdrs)
    assert r_fd.status_code == 200
    assert r_fd.json()["meta"]["total"] == 2


def test_energy_record_manual_create_update_and_imported_immutability(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, fac_a2, ds_a1, alice, viewer, rec1 = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["fac_a2"],
        seeded["ds_a1"], seeded["alice"], seeded["viewer"], seeded["rec1"],
    )
    base = f"/api/v1/organizations/{org_a.id}/energy/records"

    # Viewer lacks energy:manage
    assert client.post(
        base,
        headers=_auth(viewer.id),
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "recorded_at": "2026-01-12T08:00:00Z"},
    ).status_code == 403

    # Facility/dataset mismatch rejected
    r_mismatch = client.post(
        base,
        headers=_auth(alice.id),
        json={"facility_id": fac_a2.id, "dataset_id": ds_a1.id, "recorded_at": "2026-01-12T08:00:00Z"},
    )
    assert r_mismatch.status_code == 400
    assert r_mismatch.json()["error"]["code"] == "FACILITY_DATASET_MISMATCH"

    # Imported CSV observation cannot be mutated directly
    r_imp = client.patch(
        f"{base}/{rec1.id}",
        headers=_auth(alice.id),
        json={"energy_kwh": "150.0000"},
    )
    assert r_imp.status_code == 409
    assert r_imp.json()["error"]["code"] == "IMMUTABLE_IMPORTED_RECORD"

    # Create manual record computing cost honestly from tariff_rate
    r_create = client.post(
        base,
        headers=_auth(alice.id),
        json={
            "facility_id": fac_a1.id,
            "dataset_id": ds_a1.id,
            "recorded_at": "2026-01-12T08:00:00Z",
            "energy_kwh": "100.0000",
            "tariff_rate": "0.200000",
            "equipment_id": seeded["eq_a1"].id,
        },
    )
    assert r_create.status_code == 201, r_create.text
    created = r_create.json()
    assert created["row_index"] == 2
    assert created["data_origin"] == "manual_entry"
    assert created["energy_cost_origin"] == "computed_from_tariff"
    assert Decimal(created["energy_cost"]) == Decimal("20.0000")
    assert created["record_hash"] and len(created["record_hash"]) == 64

    # Update manual record with explicit cost overrides origin to manual_entry
    r_upd = client.patch(
        f"{base}/{created['id']}",
        headers=_auth(alice.id),
        json={"energy_cost": "22.5000"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["energy_cost_origin"] == "manual_entry"
    assert Decimal(r_upd.json()["energy_cost"]) == Decimal("22.5000")

    assert any(a.action == "energy_record.created" and a.entity_id == created["id"] for a in db.audit_logs)
    assert any(a.action == "energy_record.updated" and a.entity_id == created["id"] for a in db.audit_logs)


def test_analytics_summary_time_series_breakdowns_and_missing_values(seeded: dict[str, Any]) -> None:
    client, db, org_a, viewer = seeded["client"], seeded["db"], seeded["org_a"], seeded["viewer"]
    hdrs = _auth(viewer.id)
    base = f"/api/v1/organizations/{org_a.id}/energy/analytics"

    db.analytics_full_row_loads = 0
    db.execute_aggregate_queries = 0

    r_sum = client.get(f"{base}/summary", headers=hdrs)
    assert r_sum.status_code == 200, r_sum.text
    s = r_sum.json()
    assert s["record_count"] == 2
    assert Decimal(s["total_energy_kwh"]) == Decimal("150.0000")
    assert Decimal(s["avg_energy_kwh"]) == Decimal("75.0000")
    # Cost only counts observed row (12.0000), never fabricating 0 for missing row
    assert s["valid_cost_count"] == 1
    assert Decimal(s["total_energy_cost"]) == Decimal("12.0000")
    assert s["cost_origin_counts"] == {"observed_upload": 1, "missing": 1}
    # Intensity computed STRICTLY from paired row (100 / 200 = 0.5000), NOT 150 / 200
    assert s["paired_intensity_count"] == 1
    assert Decimal(s["energy_intensity_kwh_per_unit"]) == Decimal("0.5000")
    assert Decimal(s["peak_demand_kw"]) == Decimal("40.0000")
    assert s["peak_demand_source"] == "measured"
    assert s["energy_record_disruption_count"] == 1
    assert Decimal(s["energy_record_backup_kwh"]) == Decimal("20.0000")
    # Backup summary uses currency-safe costs_by_currency (no mixed total_cost field)
    bk_s = s["backup_energy_logs_summary"]
    assert "total_cost" not in bk_s
    assert bk_s["log_count"] == 0
    assert bk_s["total_energy_kwh"] is None
    assert bk_s["missing_cost_count"] == 0
    assert bk_s["costs_by_currency"] == []
    # Separate operational downtime summary preserves None for missing financial loss grouped by currency
    dt_s = s["downtime_records_summary"]
    assert "total_estimated_financial_loss" not in dt_s
    assert dt_s["record_count"] == 1
    assert Decimal(dt_s["total_duration_minutes"]) == Decimal("30.00")
    assert dt_s["missing_financial_loss_count"] == 1
    assert dt_s["financial_loss_by_currency"] == [
        {
            "currency_code": "USD",
            "total_estimated_financial_loss": None,
            "record_count": 1,
            "records_with_financial_loss_count": 0,
            "missing_financial_loss_count": 1,
        }
    ]

    # Time series preserves None on day 2 where cost/demand/production are absent
    r_ts = client.get(f"{base}/time-series?interval=daily", headers=hdrs)
    assert r_ts.status_code == 200
    assert r_ts.json()["truncated"] is False
    pts = r_ts.json()["points"]
    assert [p["bucket"] for p in pts] == ["2026-01-10", "2026-01-11"]
    assert pts[1]["peak_demand_kw"] is None
    assert pts[1]["total_energy_cost"] is None
    assert pts[1]["total_production_output"] is None
    assert pts[1]["energy_intensity_kwh_per_unit"] is None

    # Breakdowns resolve linked Equipment/EnergySource names and CSV fallback labels
    r_bd = client.get(f"{base}/breakdowns", headers=hdrs)
    assert r_bd.status_code == 200
    eq_labels = [item["label"] for item in r_bd.json()["by_equipment"]]
    src_labels = [item["label"] for item in r_bd.json()["by_energy_source"]]
    assert eq_labels == ["CNC-1", "Kiln-2"]
    assert src_labels == ["Main Grid", "Backup Diesel"]

    # Confirm analytics used DB-side aggregate queries with zero full-row ORM loads
    assert db.analytics_full_row_loads == 0
    assert db.execute_aggregate_queries > 0

    # Snapshots read-only listing
    r_sn = client.get(f"{base}/snapshots", headers=hdrs)
    assert r_sn.status_code == 200
    assert r_sn.json()["meta"]["total"] == 1


def test_analytics_currency_integrity_for_backup_and_downtime(seeded: dict[str, Any]) -> None:
    client, db, org_a, org_b, fac_a1, fac_b1, ds_a1, ds_b1, viewer, carol = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["org_b"],
        seeded["fac_a1"], seeded["fac_b1"], seeded["ds_a1"], seeded["ds_b1"],
        seeded["viewer"], seeded["carol"],
    )
    # Org A backup energy logs across USD, EUR, and GBP (missing cost)
    db.add(
        BackupEnergyLog(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            started_at=datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc),
            energy_kwh=Decimal("40.0000"),
            currency_code="USD",
            total_cost=Decimal("100.2500"),
            cost_origin="manual_entry",
        )
    )
    db.add(
        BackupEnergyLog(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            started_at=datetime(2026, 1, 11, 12, 0, tzinfo=timezone.utc),
            energy_kwh=Decimal("15.0000"),
            currency_code="USD",
            total_cost=None,
            cost_origin="missing",
        )
    )
    db.add(
        BackupEnergyLog(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            started_at=datetime(2026, 1, 11, 15, 0, tzinfo=timezone.utc),
            energy_kwh=Decimal("30.0000"),
            currency_code="EUR",
            total_cost=Decimal("55.5000"),
            cost_origin="observed_upload",
        )
    )
    db.add(
        BackupEnergyLog(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            started_at=datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc),
            energy_kwh=Decimal("15.0000"),
            currency_code="GBP",
            total_cost=None,
            cost_origin="missing",
        )
    )
    # Cross-tenant Org B backup log must never leak into Org A
    db.add(
        BackupEnergyLog(
            organization_id=org_b.id,
            facility_id=fac_b1.id,
            source_dataset_id=ds_b1.id,
            started_at=datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc),
            energy_kwh=Decimal("500.0000"),
            currency_code="USD",
            total_cost=Decimal("9999.0000"),
            cost_origin="manual_entry",
        )
    )

    # Org A downtime records across USD (added to existing None row), EUR, and JPY (None only)
    db.add(
        DowntimeRecord(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            interruption_type="grid_outage",
            started_at=datetime(2026, 1, 10, 13, 0, tzinfo=timezone.utc),
            duration_minutes=Decimal("45.00"),
            lost_production_units=Decimal("10.0000"),
            currency_code="USD",
            estimated_financial_loss=Decimal("250.0000"),
        )
    )
    db.add(
        DowntimeRecord(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            interruption_type="voltage_sag",
            started_at=datetime(2026, 1, 11, 13, 0, tzinfo=timezone.utc),
            duration_minutes=Decimal("20.00"),
            lost_production_units=Decimal("5.0000"),
            currency_code="EUR",
            estimated_financial_loss=Decimal("120.7500"),
        )
    )
    db.add(
        DowntimeRecord(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            source_dataset_id=ds_a1.id,
            interruption_type="brownout",
            started_at=datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc),
            duration_minutes=Decimal("15.00"),
            lost_production_units=None,
            currency_code="JPY",
            estimated_financial_loss=None,
        )
    )
    db.add(
        DowntimeRecord(
            organization_id=org_b.id,
            facility_id=fac_b1.id,
            source_dataset_id=ds_b1.id,
            interruption_type="grid_outage",
            started_at=datetime(2026, 1, 10, 13, 0, tzinfo=timezone.utc),
            duration_minutes=Decimal("600.00"),
            lost_production_units=Decimal("300.0000"),
            currency_code="USD",
            estimated_financial_loss=Decimal("8888.0000"),
        )
    )
    db.commit()

    db.analytics_full_row_loads = 0
    r = client.get(f"/api/v1/organizations/{org_a.id}/energy/analytics/summary", headers=_auth(viewer.id))
    assert r.status_code == 200, r.text
    s = r.json()
    assert db.analytics_full_row_loads == 0

    bk = s["backup_energy_logs_summary"]
    assert "total_cost" not in bk
    assert bk["log_count"] == 4
    # Physical kWh is summed independently of currency
    assert Decimal(bk["total_energy_kwh"]) == Decimal("100.0000")
    assert bk["logs_with_cost_count"] == 2
    assert bk["missing_cost_count"] == 2
    by_cur_bk = {c["currency_code"]: c for c in bk["costs_by_currency"]}
    assert list(by_cur_bk.keys()) == ["EUR", "GBP", "USD"]
    assert Decimal(by_cur_bk["USD"]["total_cost"]) == Decimal("100.2500")
    assert by_cur_bk["USD"]["record_count"] == 2
    assert by_cur_bk["USD"]["records_with_cost_count"] == 1
    assert by_cur_bk["USD"]["missing_cost_count"] == 1
    assert Decimal(by_cur_bk["EUR"]["total_cost"]) == Decimal("55.5000")
    assert by_cur_bk["EUR"]["record_count"] == 1
    assert by_cur_bk["GBP"]["total_cost"] is None
    assert by_cur_bk["GBP"]["missing_cost_count"] == 1

    dt = s["downtime_records_summary"]
    assert "total_estimated_financial_loss" not in dt
    assert dt["record_count"] == 4
    assert Decimal(dt["total_duration_minutes"]) == Decimal("110.00")
    assert Decimal(dt["total_lost_production_units"]) == Decimal("30.0000")
    assert dt["records_with_lost_units_count"] == 3
    assert dt["records_with_financial_loss_count"] == 2
    assert dt["missing_financial_loss_count"] == 2
    by_cur_dt = {c["currency_code"]: c for c in dt["financial_loss_by_currency"]}
    assert list(by_cur_dt.keys()) == ["EUR", "JPY", "USD"]
    assert Decimal(by_cur_dt["USD"]["total_estimated_financial_loss"]) == Decimal("250.0000")
    assert by_cur_dt["USD"]["missing_financial_loss_count"] == 1
    assert Decimal(by_cur_dt["EUR"]["total_estimated_financial_loss"]) == Decimal("120.7500")
    assert by_cur_dt["JPY"]["total_estimated_financial_loss"] is None
    assert by_cur_dt["JPY"]["missing_financial_loss_count"] == 1

    # Date filter excludes 2026-01-15 GBP backup and JPY downtime rows
    r_win = client.get(
        f"/api/v1/organizations/{org_a.id}/energy/analytics/summary"
        "?start_at=2026-01-10T00:00:00Z&end_at=2026-01-12T00:00:00Z",
        headers=_auth(viewer.id),
    )
    assert r_win.status_code == 200
    assert sorted(c["currency_code"] for c in r_win.json()["backup_energy_logs_summary"]["costs_by_currency"]) == ["EUR", "USD"]
    assert sorted(c["currency_code"] for c in r_win.json()["downtime_records_summary"]["financial_loss_by_currency"]) == ["EUR", "USD"]

    # Org B summary remains strictly isolated
    r_b = client.get(f"/api/v1/organizations/{org_b.id}/energy/analytics/summary", headers=_auth(carol.id))
    assert r_b.status_code == 200
    assert Decimal(r_b.json()["backup_energy_logs_summary"]["costs_by_currency"][0]["total_cost"]) == Decimal("9999.0000")
    assert Decimal(r_b.json()["downtime_records_summary"]["financial_loss_by_currency"][0]["total_estimated_financial_loss"]) == Decimal("8888.0000")


def test_analytics_null_vs_zero_and_time_series_intervals_and_truncation(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, ds_a1, viewer = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["ds_a1"], seeded["viewer"]
    )
    # Explicit zero observation in week 3 (2026-01-18)
    db.add(
        EnergyRecord(
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            dataset_id=ds_a1.id,
            row_index=2,
            recorded_at=datetime(2026, 1, 18, 14, 30, tzinfo=timezone.utc),
            energy_kwh=Decimal("0.0000"),
            demand_kw=Decimal("0.0000"),
            production_output=Decimal("10.0000"),
            energy_cost=Decimal("0.0000"),
            data_origin="manual_entry",
            energy_cost_origin="manual_entry",
            is_disruption_event=False,
        )
    )
    db.commit()

    hdrs = _auth(viewer.id)
    base = f"/api/v1/organizations/{org_a.id}/energy/analytics"
    db.analytics_full_row_loads = 0

    # Explicit zero day preserves Decimal('0.0000') rather than collapsing to None
    r_zero = client.get(
        f"{base}/summary?start_at=2026-01-18T00:00:00Z&end_at=2026-01-18T23:59:59Z",
        headers=hdrs,
    )
    assert r_zero.status_code == 200
    sz = r_zero.json()
    assert sz["record_count"] == 1
    assert Decimal(sz["total_energy_kwh"]) == Decimal("0.0000")
    assert Decimal(sz["total_energy_cost"]) == Decimal("0.0000")
    assert Decimal(sz["peak_demand_kw"]) == Decimal("0.0000")
    assert sz["peak_demand_source"] == "measured"
    assert Decimal(sz["energy_intensity_kwh_per_unit"]) == Decimal("0.0000")

    # Missing-only day preserves None rather than fabricating 0
    r_null = client.get(
        f"{base}/summary?start_at=2026-01-11T00:00:00Z&end_at=2026-01-11T23:59:59Z",
        headers=hdrs,
    )
    assert r_null.status_code == 200
    sn = r_null.json()
    assert sn["record_count"] == 1
    assert sn["total_energy_cost"] is None
    assert sn["peak_demand_kw"] is None
    assert sn["peak_demand_source"] is None
    assert sn["total_production_output"] is None
    assert sn["energy_intensity_kwh_per_unit"] is None

    # Empty date window returns zero count and None metrics
    r_empty = client.get(
        f"{base}/summary?start_at=2026-02-01T00:00:00Z&end_at=2026-02-02T00:00:00Z",
        headers=hdrs,
    )
    assert r_empty.status_code == 200
    se = r_empty.json()
    assert se["record_count"] == 0
    assert se["total_energy_kwh"] is None
    assert se["total_energy_cost"] is None
    assert se["energy_intensity_kwh_per_unit"] is None

    # Time-series intervals: hourly, weekly, monthly
    r_hr = client.get(f"{base}/time-series?interval=hourly", headers=hdrs)
    assert r_hr.status_code == 200
    assert [p["bucket"] for p in r_hr.json()["points"]] == [
        "2026-01-10T08:00Z",
        "2026-01-11T09:00Z",
        "2026-01-18T14:00Z",
    ]
    r_wk = client.get(f"{base}/time-series?interval=weekly", headers=hdrs)
    assert r_wk.status_code == 200
    assert [p["bucket"] for p in r_wk.json()["points"]] == ["2026-W02", "2026-W03"]
    r_mo = client.get(f"{base}/time-series?interval=monthly", headers=hdrs)
    assert r_mo.status_code == 200
    assert [p["bucket"] for p in r_mo.json()["points"]] == ["2026-01"]

    # Truncation limit behavior
    r_lim1 = client.get(f"{base}/time-series?interval=daily&limit=1", headers=hdrs)
    assert r_lim1.status_code == 200
    assert r_lim1.json()["truncated"] is True
    assert [p["bucket"] for p in r_lim1.json()["points"]] == ["2026-01-10"]

    r_lim3 = client.get(f"{base}/time-series?interval=daily&limit=3", headers=hdrs)
    assert r_lim3.status_code == 200
    assert r_lim3.json()["truncated"] is False
    assert len(r_lim3.json()["points"]) == 3

    assert db.analytics_full_row_loads == 0


def test_disruption_investigation_and_backup_workflows_and_tenant_security(seeded: dict[str, Any]) -> None:
    client, db, org_a, org_b, fac_a1, src_a_gen, alice, viewer, carol = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["org_b"],
        seeded["fac_a1"], seeded["src_a_gen"], seeded["alice"], seeded["viewer"], seeded["carol"],
    )
    hdrs_a = _auth(alice.id)
    hdrs_b = _auth(carol.id)

    # Viewer lacks disruptions:read and disruptions:manage
    assert client.get(f"/api/v1/organizations/{org_a.id}/disruptions", headers=_auth(viewer.id)).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/backup-energy", headers=_auth(viewer.id)).status_code == 403

    # Create GridDisruptionEvent
    r_ev = client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions",
        headers=hdrs_a,
        json={
            "facility_id": fac_a1.id,
            "event_type": "unplanned_outage",
            "severity": "high",
            "title": "Substation trip",
            "started_at": "2026-01-12T10:00:00Z",
            "ended_at": "2026-01-12T11:30:00Z",
            "duration_minutes": "90.00",
        },
    )
    assert r_ev.status_code == 201, r_ev.text
    ev_id = r_ev.json()["id"]

    # Org B cannot access Org A event or attach an investigation to it
    assert client.get(f"/api/v1/organizations/{org_b.id}/disruptions/{ev_id}", headers=hdrs_b).status_code == 404
    assert client.post(
        f"/api/v1/organizations/{org_b.id}/disruptions/{ev_id}/investigations",
        headers=hdrs_b,
        json={"status": "open"},
    ).status_code == 404

    # Cannot assign cross-tenant user to investigation
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions/{ev_id}/investigations",
        headers=hdrs_a,
        json={"assigned_to_user_id": carol.id},
    ).status_code == 404

    # Cannot resolve investigation without root_cause or findings_summary
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions/{ev_id}/investigations",
        headers=hdrs_a,
        json={"status": "resolved"},
    ).status_code == 400

    # Create open investigation (derives facility_id from event)
    r_inv = client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions/{ev_id}/investigations",
        headers=hdrs_a,
        json={"assigned_to_user_id": alice.id, "status": "open"},
    )
    assert r_inv.status_code == 201
    inv = r_inv.json()
    assert inv["facility_id"] == fac_a1.id
    assert inv["disruption_event_id"] == ev_id

    # Update with findings + resolved status auto-sets resolved_at
    r_inv_res = client.patch(
        f"/api/v1/organizations/{org_a.id}/disruption-investigations/{inv['id']}",
        headers=hdrs_a,
        json={"status": "resolved", "root_cause": "Transformer relay fault"},
    )
    assert r_inv_res.status_code == 200
    assert r_inv_res.json()["resolved_at"] is not None

    # Create backup energy log computing total_cost honestly from unit_cost
    r_bk = client.post(
        f"/api/v1/organizations/{org_a.id}/backup-energy",
        headers=hdrs_a,
        json={
            "facility_id": fac_a1.id,
            "energy_source_id": src_a_gen.id,
            "disruption_event_id": ev_id,
            "started_at": "2026-01-12T10:05:00Z",
            "energy_kwh": "75.0000",
            "unit_cost": "0.400000",
        },
    )
    assert r_bk.status_code == 201
    bk = r_bk.json()
    assert bk["cost_origin"] == "computed_from_tariff"
    assert Decimal(bk["total_cost"]) == Decimal("30.0000")

    # Cross-tenant backup FK rejected
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/backup-energy",
        headers=hdrs_a,
        json={
            "facility_id": fac_a1.id,
            "energy_source_id": seeded["src_b_grid"].id,
            "started_at": "2026-01-12T10:05:00Z",
            "energy_kwh": "10.0000",
        },
    ).status_code == 404

    # Backup log with no cost leaves total_cost None and cost_origin='missing'
    r_bk_miss = client.post(
        f"/api/v1/organizations/{org_a.id}/backup-energy",
        headers=hdrs_a,
        json={
            "facility_id": fac_a1.id,
            "started_at": "2026-01-12T11:00:00Z",
            "energy_kwh": "25.0000",
        },
    )
    assert r_bk_miss.status_code == 201
    assert r_bk_miss.json()["total_cost"] is None
    assert r_bk_miss.json()["cost_origin"] == "missing"

    # Soft-archive disruption event preserves linked investigation and backup log
    r_arch = client.post(f"/api/v1/organizations/{org_a.id}/disruptions/{ev_id}/archive", headers=hdrs_a)
    assert r_arch.status_code == 200
    assert r_arch.json()["archived_at"] is not None
    assert client.post(f"/api/v1/organizations/{org_a.id}/disruptions/{ev_id}/archive", headers=hdrs_a).status_code == 409
    assert client.get(f"/api/v1/organizations/{org_a.id}/backup-energy?disruption_event_id={ev_id}", headers=hdrs_a).status_code == 200
    assert any(i.id == inv["id"] for i in db.investigations)
    assert any(b.id == bk["id"] for b in db.backup_logs)

    # Audit entries recorded for all mutations
    actions = {a.action for a in db.audit_logs}
    assert {
        "disruption_event.created",
        "disruption_event.archived",
        "disruption_investigation.created",
        "disruption_investigation.updated",
        "backup_energy_log.created",
    }.issubset(actions)


def test_mutation_commit_failure_rolls_back_state_and_audit(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, alice = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["alice"]
    hdrs = _auth(alice.id)
    audit_before = len(db.audit_logs)
    events_before = len(db.disruption_events)

    db.fail_on_commit = RuntimeError("Simulated DB error")
    r = client.post(
        f"/api/v1/organizations/{org_a.id}/disruptions",
        headers=hdrs,
        json={
            "facility_id": fac_a1.id,
            "event_type": "planned_outage",
            "title": "Should roll back",
            "started_at": "2026-01-13T08:00:00Z",
        },
    )
    assert r.status_code == 500
    assert db.rollbacks == 1
    assert len(db.disruption_events) == events_before
    assert len(db.audit_logs) == audit_before
