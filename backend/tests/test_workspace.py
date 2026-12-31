"""Automated tests for Phase 4.3.2 organization, facility, preferences, and notifications APIs.

Uses dependency-overridden in-memory fake sessions (zero database connections).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import create_app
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
from app.core.dependencies import OrganizationContext
from app.core.errors import PowerWiseAPIError
from app.models.reporting import AuditLog, FactorySettings, Notification
from app.services.auth_service import (
    OPERATIONS_MANAGER_PERMISSION_CATALOG,
    ensure_operations_manager_role_and_permissions,
)
from app.services.organization_service import archive_organization

TEST_JWT_SECRET = "test_only_workspace_key_0123456789abcdef0123456789abcdef012345"


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


class WorkspaceFakeSession:
    """In-memory SQLAlchemy Session double supporting Phase 4.3.2 queries and rollback."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.preferences: list[UserPreference] = []
        self.roles: list[Role] = []
        self.permissions: list[Permission] = []
        self.role_permissions: list[RolePermission] = []
        self.organizations: list[Organization] = []
        self.facilities: list[Facility] = []
        self.memberships: list[OrganizationMembership] = []
        self.factory_settings: list[FactorySettings] = []
        self.notifications: list[Notification] = []
        self.audit_logs: list[AuditLog] = []
        self._pending_adds: list[tuple[list[Any], Any]] = []
        self._pending_deletes: list[tuple[list[Any], Any]] = []
        self.commits: int = 0
        self.rollbacks: int = 0
        self.fail_on_commit: Exception | None = None

    def _bucket_for(self, obj: Any) -> list[Any] | None:
        mapping = (
            (User, self.users),
            (UserPreference, self.preferences),
            (Role, self.roles),
            (Permission, self.permissions),
            (RolePermission, self.role_permissions),
            (Organization, self.organizations),
            (Facility, self.facilities),
            (OrganizationMembership, self.memberships),
            (FactorySettings, self.factory_settings),
            (Notification, self.notifications),
            (AuditLog, self.audit_logs),
        )
        for cls, bucket in mapping:
            if isinstance(obj, cls):
                return bucket
        return None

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

    def delete(self, obj: Any) -> None:
        bucket = self._bucket_for(obj)
        if bucket is not None and obj in bucket:
            bucket.remove(obj)
            self._pending_deletes.append((bucket, obj))

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        if self.fail_on_commit is not None:
            err = self.fail_on_commit
            self.fail_on_commit = None
            raise err
        self._pending_adds.clear()
        self._pending_deletes.clear()
        self.commits += 1

    def rollback(self) -> None:
        while self._pending_adds:
            bucket, obj = self._pending_adds.pop()
            if obj in bucket:
                bucket.remove(obj)
        while self._pending_deletes:
            bucket, obj = self._pending_deletes.pop()
            if obj not in bucket:
                bucket.append(obj)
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
    def _matches_filter(obj: Any, key: str, op_name: str, val: Any) -> bool:
        attr = getattr(obj, key, None)
        if op_name == "eq":
            return attr == val
        if op_name == "ne":
            return attr != val
        if op_name == "is_":
            return attr is val
        if op_name == "in_op":
            return attr in (val or [])
        return True

    def _active_org_ids_for_user(self, user_id: str) -> list[str]:
        org_map = {o.id: o for o in self.organizations}
        role_map = {r.id: r for r in self.roles}
        result: list[str] = []
        for m in self.memberships:
            org = org_map.get(m.organization_id)
            role = role_map.get(m.role_id)
            if (
                m.user_id == user_id
                and m.status == "active"
                and org is not None
                and org.is_active
                and org.archived_at is None
                and role is not None
                and role.scope == "organization"
            ):
                result.append(org.id)
        return sorted(set(result))

    def _filter_rows(self, table: str, filters: list[tuple[str, str, str, Any]]) -> list[Any]:
        buckets = {
            "users": self.users,
            "user_preferences": self.preferences,
            "roles": self.roles,
            "permissions": self.permissions,
            "role_permissions": self.role_permissions,
            "organizations": self.organizations,
            "facilities": self.facilities,
            "organization_memberships": self.memberships,
            "factory_settings": self.factory_settings,
            "notifications": self.notifications,
            "audit_logs": self.audit_logs,
        }
        rows = list(buckets.get(table, []))
        for t, k, op, val in filters:
            if t == table:
                rows = [r for r in rows if self._matches_filter(r, k, op, val)]
        return rows

    def _primary_table(self, stmt: Any) -> str:
        froms = stmt.get_final_froms()
        if not froms:
            return ""
        return getattr(froms[0], "name", "")

    def _is_count_query(self, stmt: Any) -> bool:
        return "count(" in str(stmt).lower()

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

        if self._is_count_query(stmt):
            return len(self._filter_rows(table, filters))

        if "permission" in text and "role_permissions" in text:
            rows = self.scalars(stmt).all()
            return rows[0] if rows else None

        if table == "organization_memberships" and "organizations" in text:
            eq = {f"{t}.{k}": v for t, k, op, v in filters if op == "eq"}
            user_id = eq.get("organization_memberships.user_id")
            org_id = eq.get("organization_memberships.organization_id")
            if user_id and org_id:
                return org_id if org_id in self._active_org_ids_for_user(user_id) else None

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
            codes = [
                perm_map[rp.permission_id]
                for rp in self.role_permissions
                if rp.role_id == role_id and rp.permission_id in perm_map
            ]
            return _FakeResult(codes)

        if text.startswith("select role_permissions.permission_id"):
            rows = self._filter_rows("role_permissions", filters)
            return _FakeResult([rp.permission_id for rp in rows])

        if "organization_memberships.organization_id" in text and "organizations" in text:
            eq = {f"{t}.{k}": v for t, k, op, v in filters if op == "eq"}
            user_id = eq.get("organization_memberships.user_id")
            return _FakeResult(self._active_org_ids_for_user(user_id) if user_id else [])

        if table == "organizations" and "organization_memberships" in text:
            eq = {f"{t}.{k}": v for t, k, op, v in filters if op == "eq"}
            user_id = eq.get("organization_memberships.user_id")
            active_ids = set(self._active_org_ids_for_user(user_id)) if user_id else set()
            orgs = sorted(
                [o for o in self.organizations if o.id in active_ids],
                key=lambda o: (o.name, o.id),
            )
            return _FakeResult(orgs)

        rows = self._filter_rows(table, filters)
        if table == "facilities":
            rows.sort(key=lambda f: (f.name, f.id))
        elif table == "notifications":
            rows.sort(key=lambda n: (n.created_at, n.id), reverse=True)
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

        if "organization_memberships" in text and "users" in text and "roles" in text:
            org_id = eq.get("organization_memberships.organization_id")
            status_filter = eq.get("organization_memberships.status")
            user_map = {u.id: u for u in self.users}
            role_map = {r.id: r for r in self.roles}
            rows = [
                (m, user_map[m.user_id], role_map[m.role_id])
                for m in self.memberships
                if m.organization_id == org_id
                and (status_filter is None or m.status == status_filter)
                and m.user_id in user_map
                and m.role_id in role_map
            ]
            rows.sort(key=lambda tup: (tup[0].created_at, tup[0].id))
            return _FakeResult(self._apply_offset_limit(stmt, rows))

        return _FakeResult([])


def _seed_role(db: WorkspaceFakeSession, code: str, perm_codes: list[str], *, scope: str = "organization") -> Role:
    role = Role(code=code, name=code.replace("_", " ").title(), scope=scope, is_system=False)
    db.add(role)
    existing_perms = {p.code: p for p in db.permissions}
    for perm_code in perm_codes:
        perm = existing_perms.get(perm_code)
        if perm is None:
            perm = Permission(code=perm_code, domain=perm_code.split(":")[0])
            db.add(perm)
            existing_perms[perm_code] = perm
        db.add(RolePermission(role_id=role.id, permission_id=perm.id))
    return role


def _make_user(db: WorkspaceFakeSession, email: str, name: str) -> User:
    user = User(
        email=email,
        full_name=name,
        password_hash="hashed-not-exposed",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    return user


def _make_org(db: WorkspaceFakeSession, name: str, slug: str) -> Organization:
    org = Organization(
        name=name,
        slug=slug,
        default_currency="USD",
        default_timezone="UTC",
        is_active=True,
    )
    db.add(org)
    return org


def _make_facility(db: WorkspaceFakeSession, org_id: str, name: str, code: str) -> Facility:
    fac = Facility(
        organization_id=org_id,
        name=name,
        code=code,
        timezone="UTC",
        is_active=True,
    )
    db.add(fac)
    return fac


def _auth_header(user_id: str) -> dict[str, str]:
    token = create_access_token(user_id)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, WorkspaceFakeSession]]:
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    get_settings.cache_clear()
    db = WorkspaceFakeSession()
    app = create_app()

    def _override_db() -> Iterator[WorkspaceFakeSession]:
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield client, db
    get_settings.cache_clear()


@pytest.fixture()
def seeded(env: tuple[TestClient, WorkspaceFakeSession]) -> dict[str, Any]:
    client, db = env
    all_mgr_perms = [p[0] for p in OPERATIONS_MANAGER_PERMISSION_CATALOG]
    mgr_role = _seed_role(db, "operations_manager", all_mgr_perms)
    viewer_role = _seed_role(db, "viewer", ["organization:read", "facilities:read", "settings:read"])

    org_a = _make_org(db, "Apex Precision", "apex-precision")
    org_b = _make_org(db, "Boreal Metals", "boreal-metals")
    fac_a1 = _make_facility(db, org_a.id, "Plant Alpha", "PLT-A1")
    fac_b1 = _make_facility(db, org_b.id, "Plant Beta", "PLT-B1")

    user_a = _make_user(db, "alice@apex.example", "Alice Manager")
    viewer_a = _make_user(db, "bob@apex.example", "Bob Viewer")
    user_b = _make_user(db, "carol@boreal.example", "Carol Manager")

    db.add(OrganizationMembership(organization_id=org_a.id, user_id=user_a.id, role_id=mgr_role.id, status="active", is_default=True))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=viewer_a.id, role_id=viewer_role.id, status="active", is_default=True))
    db.add(OrganizationMembership(organization_id=org_b.id, user_id=user_b.id, role_id=mgr_role.id, status="active", is_default=True))
    db.commit()

    return {
        "client": client,
        "db": db,
        "org_a": org_a,
        "org_b": org_b,
        "fac_a1": fac_a1,
        "fac_b1": fac_b1,
        "user_a": user_a,
        "viewer_a": viewer_a,
        "user_b": user_b,
    }


def test_organization_access_and_cross_tenant_isolation(seeded: dict[str, Any]) -> None:
    client, db, org_a, org_b, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["org_b"], seeded["user_a"]

    # Lists only caller's active organizations
    r = client.get("/api/v1/organizations", headers=_auth_header(user_a.id))
    assert r.status_code == 200
    assert [o["id"] for o in r.json()] == [org_a.id]

    # Rejects unauthorized organization access
    denied = client.get(f"/api/v1/organizations/{org_b.id}", headers=_auth_header(user_a.id))
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "ORGANIZATION_ACCESS_DENIED"

    # Rejects privileged field smuggling
    smuggle = client.patch(
        f"/api/v1/organizations/{org_a.id}",
        headers=_auth_header(user_a.id),
        json={"name": "Apex Updated", "is_active": False},
    )
    assert smuggle.status_code == 422

    # Valid update writes audit log
    upd = client.patch(
        f"/api/v1/organizations/{org_a.id}",
        headers=_auth_header(user_a.id),
        json={"name": "Apex Manufacturing", "country_code": "us", "default_currency": "eur"},
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "Apex Manufacturing"
    assert upd.json()["country_code"] == "US"
    assert upd.json()["default_currency"] == "EUR"
    assert any(a.action == "organization.updated" and a.organization_id == org_a.id for a in db.audit_logs)


def test_organization_memberships_exclude_password_hash(seeded: dict[str, Any]) -> None:
    client, org_a, user_a, viewer_a = seeded["client"], seeded["org_a"], seeded["user_a"], seeded["viewer_a"]

    # Viewer lacks memberships:read
    forbidden = client.get(f"/api/v1/organizations/{org_a.id}/memberships", headers=_auth_header(viewer_a.id))
    assert forbidden.status_code == 403

    r = client.get(f"/api/v1/organizations/{org_a.id}/memberships", headers=_auth_header(user_a.id))
    assert r.status_code == 200
    data = r.json()
    assert data["meta"]["total"] == 2
    for item in data["items"]:
        assert "password_hash" not in item["user"]


def test_facility_crud_cross_tenant_and_soft_archive(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_b1, user_a, viewer_a = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_b1"], seeded["user_a"], seeded["viewer_a"]
    )

    # Viewer cannot create facilities
    r_forbid = client.post(
        f"/api/v1/organizations/{org_a.id}/facilities",
        headers=_auth_header(viewer_a.id),
        json={"name": "Denied Plant", "code": "PLT-DENY"},
    )
    assert r_forbid.status_code == 403

    # Create facility
    r_create = client.post(
        f"/api/v1/organizations/{org_a.id}/facilities",
        headers=_auth_header(user_a.id),
        json={"name": "Plant Gamma", "code": "PLT-A2", "city": "Detroit", "country_code": "us"},
    )
    assert r_create.status_code == 201
    fac_id = r_create.json()["id"]

    # Duplicate code rejected
    r_dup = client.post(
        f"/api/v1/organizations/{org_a.id}/facilities",
        headers=_auth_header(user_a.id),
        json={"name": "Dup Plant", "code": "PLT-A2"},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "FACILITY_CODE_EXISTS"

    # Cross-tenant facility ID returns 404
    assert client.get(f"/api/v1/organizations/{org_a.id}/facilities/{fac_b1.id}", headers=_auth_header(user_a.id)).status_code == 404
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_b1.id}",
        headers=_auth_header(user_a.id),
        json={"name": "Hijack"},
    ).status_code == 404

    # Cannot reassign organization_id
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_id}",
        headers=_auth_header(user_a.id),
        json={"organization_id": fac_b1.organization_id},
    ).status_code == 422

    # Soft-archive preserves row and hides from default list
    r_arch = client.post(f"/api/v1/organizations/{org_a.id}/facilities/{fac_id}/archive", headers=_auth_header(user_a.id))
    assert r_arch.status_code == 200
    assert r_arch.json()["is_active"] is False
    assert r_arch.json()["archived_at"] is not None

    r_list = client.get(f"/api/v1/organizations/{org_a.id}/facilities", headers=_auth_header(user_a.id))
    assert all(f["id"] != fac_id for f in r_list.json()["items"])
    r_list_all = client.get(f"/api/v1/organizations/{org_a.id}/facilities?include_archived=true", headers=_auth_header(user_a.id))
    assert any(f["id"] == fac_id for f in r_list_all.json()["items"])

    # Double archive rejected
    r_arch2 = client.post(f"/api/v1/organizations/{org_a.id}/facilities/{fac_id}/archive", headers=_auth_header(user_a.id))
    assert r_arch2.status_code == 409

    actions = [a.action for a in db.audit_logs]
    assert "facility.created" in actions and "facility.archived" in actions


def test_user_preferences_isolation_and_validation(seeded: dict[str, Any]) -> None:
    client, org_a, org_b, fac_a1, fac_b1, user_a, user_b = (
        seeded["client"], seeded["org_a"], seeded["org_b"], seeded["fac_a1"], seeded["fac_b1"], seeded["user_a"], seeded["user_b"]
    )

    # Personal preference creation on GET
    r_a = client.get("/api/v1/preferences", headers=_auth_header(user_a.id))
    assert r_a.status_code == 200
    assert r_a.json()["display_energy_unit"] == "kWh"

    # Rejects setting another tenant's org as default
    r_cross_org = client.patch(
        "/api/v1/preferences",
        headers=_auth_header(user_a.id),
        json={"default_organization_id": org_b.id},
    )
    assert r_cross_org.status_code == 403

    # Rejects setting another tenant's facility as default
    r_cross_fac = client.patch(
        "/api/v1/preferences",
        headers=_auth_header(user_a.id),
        json={"default_organization_id": org_a.id, "default_facility_id": fac_b1.id},
    )
    assert r_cross_fac.status_code == 404

    # Valid update affects only caller
    r_upd = client.patch(
        "/api/v1/preferences",
        headers=_auth_header(user_a.id),
        json={
            "default_organization_id": org_a.id,
            "default_facility_id": fac_a1.id,
            "display_energy_unit": "MWh",
            "notify_anomaly_alerts": False,
        },
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["display_energy_unit"] == "MWh"

    # User B remains completely isolated
    r_b = client.get("/api/v1/preferences", headers=_auth_header(user_b.id))
    assert r_b.json()["display_energy_unit"] == "kWh"
    assert r_b.json()["notify_anomaly_alerts"] is True

    # Reset restores documented defaults
    r_reset = client.post("/api/v1/preferences/reset", headers=_auth_header(user_a.id))
    assert r_reset.status_code == 200
    assert r_reset.json()["display_energy_unit"] == "kWh"
    assert r_reset.json()["default_organization_id"] is None
    assert r_reset.json()["default_facility_id"] is None


def test_factory_settings_validation_isolation_and_audit(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, fac_b1, user_a, viewer_a = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["fac_b1"], seeded["user_a"], seeded["viewer_a"]
    )

    # GET returns defaults without writing DB row
    r_get = client.get(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=_auth_header(viewer_a.id),
    )
    assert r_get.status_code == 200
    assert r_get.json()["is_initialized"] is False
    assert len(db.factory_settings) == 0

    # Viewer cannot update factory settings
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=_auth_header(viewer_a.id),
        json={"operating_hours_per_day": "16.00"},
    ).status_code == 403

    # Validation rejects out-of-range numeric constraints
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=_auth_header(user_a.id),
        json={"operating_hours_per_day": "25"},
    ).status_code == 422
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=_auth_header(user_a.id),
        json={"default_demand_limit_kw": "0"},
    ).status_code == 422
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=_auth_header(user_a.id),
        json={"default_tariff_rate": "-0.05"},
    ).status_code == 422

    # Cross-tenant facility settings blocked
    assert client.get(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_b1.id}/settings",
        headers=_auth_header(user_a.id),
    ).status_code == 404

    # Valid update creates row and writes audit entry
    r_patch = client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=_auth_header(user_a.id),
        json={
            "operating_hours_per_day": "16.50",
            "default_demand_limit_kw": "1250.0000",
            "default_tariff_rate": "0.145000",
            "anomaly_z_threshold": "2.750",
        },
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["is_initialized"] is True
    assert Decimal(str(r_patch.json()["default_demand_limit_kw"])) == Decimal("1250.0000")
    assert any(a.action == "factory_settings.updated" and a.facility_id == fac_a1.id for a in db.audit_logs)


def test_notifications_ownership_filtering_and_read_state(seeded: dict[str, Any]) -> None:
    client, db, org_a, org_b, fac_a1, user_a, user_b = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["org_b"], seeded["fac_a1"], seeded["user_a"], seeded["user_b"]
    )

    n1 = Notification(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        recipient_user_id=user_a.id,
        notification_type="anomaly_alert",
        severity="warning",
        title="Spike detected",
        message="Peak load rose 18% above baseline.",
        is_read=False,
    )
    n2 = Notification(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        recipient_user_id=user_a.id,
        notification_type="system",
        severity="info",
        title="Report ready",
        message="Monthly summary saved.",
        is_read=True,
        read_at=datetime.now(timezone.utc),
    )
    n_other = Notification(
        organization_id=org_b.id,
        recipient_user_id=user_b.id,
        notification_type="grid_disruption",
        severity="critical",
        title="Outage",
        message="Tenant B outage.",
        is_read=False,
    )
    db.add(n1)
    db.add(n2)
    db.add(n_other)
    db.commit()

    # Caller sees only their own notifications
    r_list = client.get("/api/v1/notifications", headers=_auth_header(user_a.id))
    assert r_list.status_code == 200
    assert r_list.json()["unread_count"] == 1
    assert {n["id"] for n in r_list.json()["items"]} == {n1.id, n2.id}

    # Filter by unread and severity
    r_filt = client.get("/api/v1/notifications?is_read=false&severity=warning", headers=_auth_header(user_a.id))
    assert [n["id"] for n in r_filt.json()["items"]] == [n1.id]

    # Unauthorized org filter rejected
    assert client.get(f"/api/v1/notifications?organization_id={org_b.id}", headers=_auth_header(user_a.id)).status_code == 403

    # Cannot mark or delete another user's notification
    assert client.post(f"/api/v1/notifications/{n_other.id}/read", headers=_auth_header(user_a.id)).status_code == 404
    assert client.delete(f"/api/v1/notifications/{n_other.id}", headers=_auth_header(user_a.id)).status_code == 404

    # Mark single read
    r_read = client.post(f"/api/v1/notifications/{n1.id}/read", headers=_auth_header(user_a.id))
    assert r_read.status_code == 200
    assert r_read.json()["is_read"] is True

    # Mark all read returns 0 when already read
    r_all = client.post("/api/v1/notifications/read-all", headers=_auth_header(user_a.id), json={"organization_id": org_a.id})
    assert r_all.status_code == 200
    assert r_all.json()["updated_count"] == 0

    # Delete caller-owned notification
    r_del = client.delete(f"/api/v1/notifications/{n2.id}", headers=_auth_header(user_a.id))
    assert r_del.status_code == 204
    assert all(n.id != n2.id for n in db.notifications)


def test_archive_organization_blocks_subsequent_access(seeded: dict[str, Any]) -> None:
    client, db, org_a, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["user_a"]

    r = client.post(f"/api/v1/organizations/{org_a.id}/archive", headers=_auth_header(user_a.id))
    assert r.status_code == 200
    assert r.json()["is_active"] is False
    assert r.json()["archived_at"] is not None
    assert any(a.action == "organization.archived" and a.organization_id == org_a.id for a in db.audit_logs)

    # Archived organization is no longer accessible
    assert client.get(f"/api/v1/organizations/{org_a.id}", headers=_auth_header(user_a.id)).status_code == 403


def test_transaction_rollback_on_commit_failure(seeded: dict[str, Any]) -> None:
    client, db, org_a, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["user_a"]
    initial_fac_count = len(db.facilities)
    initial_audit_count = len(db.audit_logs)
    db.fail_on_commit = RuntimeError("Simulated commit failure")

    r = client.post(
        f"/api/v1/organizations/{org_a.id}/facilities",
        headers=_auth_header(user_a.id),
        json={"name": "Rolled Back Plant", "code": "PLT-RB"},
    )

    assert r.status_code == 500
    assert r.json()["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert db.rollbacks == 1
    assert len(db.facilities) == initial_fac_count
    assert len(db.audit_logs) == initial_audit_count


def test_operations_manager_permission_catalog_covers_phase_432_endpoints() -> None:
    db = WorkspaceFakeSession()
    role = ensure_operations_manager_role_and_permissions(db)
    perm_count_first = len(db.permissions)
    link_count_first = len(db.role_permissions)

    # Idempotent repeat execution
    role_again = ensure_operations_manager_role_and_permissions(db)
    assert role_again.id == role.id
    assert role.scope == "organization"
    assert len(db.permissions) == perm_count_first
    assert len(db.role_permissions) == link_count_first

    catalog_codes = {entry[0] for entry in OPERATIONS_MANAGER_PERMISSION_CATALOG}
    required_phase_432 = {
        "organization:read",
        "organization:manage",
        "memberships:read",
        "facilities:read",
        "facilities:manage",
        "settings:read",
        "settings:manage",
    }
    assert required_phase_432.issubset(catalog_codes)
    assigned_codes = {
        p.code
        for p in db.permissions
        if any(rp.role_id == role.id and rp.permission_id == p.id for rp in db.role_permissions)
    }
    assert required_phase_432.issubset(assigned_codes)


def test_missing_permissions_rejected_across_phase_432_endpoints(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1 = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"]
    empty_role = _seed_role(db, "unprivileged_member", [])
    limited_user = _make_user(db, "limited@apex.example", "Limited Member")
    db.add(
        OrganizationMembership(
            organization_id=org_a.id,
            user_id=limited_user.id,
            role_id=empty_role.id,
            status="active",
        )
    )
    db.commit()
    hdrs = _auth_header(limited_user.id)

    assert client.get(f"/api/v1/organizations/{org_a.id}", headers=hdrs).status_code == 403
    assert client.patch(f"/api/v1/organizations/{org_a.id}", headers=hdrs, json={"name": "Nope"}).status_code == 403
    assert client.post(f"/api/v1/organizations/{org_a.id}/archive", headers=hdrs).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/memberships", headers=hdrs).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/facilities", headers=hdrs).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/facilities",
        headers=hdrs,
        json={"name": "Nope", "code": "NO-1"},
    ).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings", headers=hdrs).status_code == 403
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=hdrs,
        json={"operating_hours_per_day": "12.00"},
    ).status_code == 403


def test_archived_org_and_facility_lifecycle_guards(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    hdrs = _auth_header(user_a.id)

    # Archive facility first: blocks PATCH and settings GET/PATCH, preserves DB record
    r_fac_arch = client.post(f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/archive", headers=hdrs)
    assert r_fac_arch.status_code == 200
    assert any(f.id == fac_a1.id and f.archived_at is not None for f in db.facilities)
    assert client.patch(f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}", headers=hdrs, json={"name": "X"}).status_code == 404
    assert client.get(f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings", headers=hdrs).status_code == 404
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=hdrs,
        json={"operating_hours_per_day": "10.00"},
    ).status_code == 404

    # Archive org: blocks org updates, facility creation, and repeated HTTP archive
    r_org_arch = client.post(f"/api/v1/organizations/{org_a.id}/archive", headers=hdrs)
    assert r_org_arch.status_code == 200
    assert client.patch(f"/api/v1/organizations/{org_a.id}", headers=hdrs, json={"name": "X"}).status_code == 403
    assert client.post(
        f"/api/v1/organizations/{org_a.id}/facilities",
        headers=hdrs,
        json={"name": "New", "code": "NEW-1"},
    ).status_code == 403
    assert client.post(f"/api/v1/organizations/{org_a.id}/archive", headers=hdrs).status_code == 403

    # Direct service repeat archive raises 409 ORGANIZATION_ALREADY_ARCHIVED
    role = db.roles[0]
    membership = db.memberships[0]
    ctx = OrganizationContext(user=user_a, organization=org_a, membership=membership, role=role, permissions=frozenset({"organization:manage"}))
    with pytest.raises(PowerWiseAPIError) as exc_info:
        archive_organization(db, ctx)
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "ORGANIZATION_ALREADY_ARCHIVED"


def test_preferences_invalid_ref_creates_no_orphan_and_org_switch_clears_facility(seeded: dict[str, Any]) -> None:
    client, db, org_a, org_b, fac_a1, user_a = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["org_b"], seeded["fac_a1"], seeded["user_a"]
    )
    new_user = _make_user(db, "fresh@apex.example", "Fresh User")
    mgr_role = next(r for r in db.roles if r.code == "operations_manager")
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=new_user.id, role_id=mgr_role.id, status="active"))
    db.commit()

    # Invalid org ref on first PATCH creates no orphan UserPreference row
    r_bad = client.patch(
        "/api/v1/preferences",
        headers=_auth_header(new_user.id),
        json={"default_organization_id": org_b.id},
    )
    assert r_bad.status_code == 403
    assert all(p.user_id != new_user.id for p in db.preferences)

    # Grant user_a membership in org_b, set org_a + fac_a1, then switch to org_b without facility
    db.add(OrganizationMembership(organization_id=org_b.id, user_id=user_a.id, role_id=mgr_role.id, status="active"))
    db.commit()
    hdrs_a = _auth_header(user_a.id)
    assert client.patch(
        "/api/v1/preferences",
        headers=hdrs_a,
        json={"default_organization_id": org_a.id, "default_facility_id": fac_a1.id},
    ).status_code == 200
    r_switch = client.patch(
        "/api/v1/preferences",
        headers=hdrs_a,
        json={"default_organization_id": org_b.id},
    )
    assert r_switch.status_code == 200
    assert r_switch.json()["default_organization_id"] == org_b.id
    assert r_switch.json()["default_facility_id"] is None


def test_factory_settings_numeric_precision_and_no_sensitive_audit_values(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, user_a = seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["user_a"]
    hdrs = _auth_header(user_a.id)

    # Exceeding Numeric(4, 2) precision rejected with 422
    assert client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=hdrs,
        json={"operating_hours_per_day": "12.345"},
    ).status_code == 422

    # Valid update records changed field names without embedding raw payload values
    r = client.patch(
        f"/api/v1/organizations/{org_a.id}/facilities/{fac_a1.id}/settings",
        headers=hdrs,
        json={"default_tariff_rate": "0.180000", "backup_tariff_rate": "0.350000"},
    )
    assert r.status_code == 200
    entry = next(a for a in reversed(db.audit_logs) if a.action == "factory_settings.updated")
    assert set(entry.changes_json["updated_fields"]) == {"backup_tariff_rate", "default_tariff_rate"}
    assert "0.180000" not in str(entry.changes_json)


def test_notification_same_org_cross_user_isolation_facility_check_and_pagination(seeded: dict[str, Any]) -> None:
    client, db, org_a, fac_a1, fac_b1, user_a, viewer_a = (
        seeded["client"], seeded["db"], seeded["org_a"], seeded["fac_a1"], seeded["fac_b1"], seeded["user_a"], seeded["viewer_a"]
    )
    hdrs_a = _auth_header(user_a.id)

    # Cross-org facility_id WITHOUT organization_id must return 404 (consistent with org+facility filter)
    assert client.get(f"/api/v1/notifications?facility_id={fac_b1.id}", headers=hdrs_a).status_code == 404

    n_a1 = Notification(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        recipient_user_id=user_a.id,
        notification_type="anomaly_alert",
        severity="warning",
        title="A1",
        message="Unread 1",
        is_read=False,
    )
    n_a2 = Notification(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        recipient_user_id=user_a.id,
        notification_type="demand_limit_warning",
        severity="critical",
        title="A2",
        message="Unread 2",
        is_read=False,
    )
    n_viewer_same_org = Notification(
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        recipient_user_id=viewer_a.id,
        notification_type="system",
        severity="info",
        title="Viewer Only",
        message="Private to viewer_a",
        is_read=False,
    )
    db.add(n_a1)
    db.add(n_a2)
    db.add(n_viewer_same_org)
    db.commit()

    # Pagination preserves exact unread_count and total scoped only to user_a
    p1 = client.get("/api/v1/notifications?page=1&page_size=1", headers=hdrs_a)
    assert p1.status_code == 200
    assert len(p1.json()["items"]) == 1
    assert p1.json()["unread_count"] == 2
    assert p1.json()["meta"]["total"] == 2
    assert p1.json()["meta"]["total_pages"] == 2

    # Same-org cross-user notification cannot be read or deleted by user_a
    assert client.post(f"/api/v1/notifications/{n_viewer_same_org.id}/read", headers=hdrs_a).status_code == 404
    assert client.delete(f"/api/v1/notifications/{n_viewer_same_org.id}", headers=hdrs_a).status_code == 404
    assert viewer_a.id == n_viewer_same_org.recipient_user_id
    assert n_viewer_same_org.is_read is False

