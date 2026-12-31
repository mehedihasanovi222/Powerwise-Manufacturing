"""Automated tests for Phase 4.3.1 auth, RBAC, and tenant isolation.

Uses dependency-overridden in-memory fake sessions (no database connection required).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from fastapi.testclient import TestClient
import jwt
import pytest

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import (
    OrganizationContext,
    assert_role_assignment_allowed,
    assert_same_organization_refs,
    get_org_scoped_resource,
    require_permissions,
    require_roles,
)
from app.core.errors import PowerWiseAPIError
from app.core.security import create_access_token, hash_password, verify_password
from app.main import create_app
from app.models.energy import Dataset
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
from app.models.reporting import AuditLog
from app.services.auth_service import (
    OPERATIONS_MANAGER_PERMISSION_CATALOG,
    ensure_operations_manager_role_and_permissions,
    register_user,
)
from app.schemas.auth import RegisterRequest
from sqlalchemy.exc import IntegrityError

TEST_JWT_SECRET = "test_only_random_signing_key_9f8e7d6c5b4a3210fedcba9876543210"


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


class FakeSession:
    """Minimal SQLAlchemy Session double backed by plain Python lists (zero DB I/O)."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.preferences: list[UserPreference] = []
        self.roles: list[Role] = []
        self.permissions: list[Permission] = []
        self.role_permissions: list[RolePermission] = []
        self.organizations: list[Organization] = []
        self.facilities: list[Facility] = []
        self.memberships: list[OrganizationMembership] = []
        self.datasets: list[Dataset] = []
        self.audit_logs: list[AuditLog] = []
        self._pending: list[tuple[list[Any], Any]] = []
        self.commits: int = 0
        self.rollbacks: int = 0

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
            (Dataset, self.datasets),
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
            self._pending.append((bucket, obj))

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        self._pending.clear()
        self.commits += 1

    def rollback(self) -> None:
        while self._pending:
            bucket, obj = self._pending.pop()
            if obj in bucket:
                bucket.remove(obj)
        self.rollbacks += 1

    def _extract_equalities(self, stmt: Any) -> dict[str, Any]:
        eq: dict[str, Any] = {}
        for criterion in getattr(stmt, "_where_criteria", ()):
            left = getattr(criterion, "left", None)
            right = getattr(criterion, "right", None)
            key = getattr(left, "key", None)
            table_name = getattr(getattr(left, "table", None), "name", None)
            op = getattr(criterion, "operator", None)
            op_name = getattr(op, "__name__", "")
            val = getattr(right, "value", None)
            if key and table_name:
                if op_name == "eq":
                    eq[f"{table_name}.{key}"] = val
                elif op_name == "is_":
                    eq[f"{table_name}.{key}__is"] = val
                elif op_name == "in_op":
                    eq[f"{table_name}.{key}__in"] = list(val) if val is not None else []
        return eq

    def _match_table(self, stmt: Any) -> str:
        froms = stmt.get_final_froms()
        if not froms:
            return ""
        return getattr(froms[0], "name", "")

    def scalar(self, stmt: Any) -> Any:
        eq = self._extract_equalities(stmt)
        table = self._match_table(stmt)
        if table == "users":
            if "users.email" in eq:
                return next((u for u in self.users if u.email == eq["users.email"]), None)
            if "users.id" in eq:
                return next((u for u in self.users if u.id == eq["users.id"]), None)
        if table == "roles":
            if "roles.code" in eq:
                return next((r for r in self.roles if r.code == eq["roles.code"]), None)
        if table == "facilities":
            return next(
                (
                    f
                    for f in self.facilities
                    if f.id == eq.get("facilities.id")
                    and f.organization_id == eq.get("facilities.organization_id")
                    and (f.archived_at is None if eq.get("facilities.archived_at__is", "unset") is None else True)
                ),
                None,
            )
        if table == "datasets":
            return next(
                (
                    d
                    for d in self.datasets
                    if d.id == eq.get("datasets.id")
                    and d.organization_id == eq.get("datasets.organization_id")
                    and (d.archived_at is None if eq.get("datasets.archived_at__is", "unset") is None else True)
                ),
                None,
            )
        return None

    def scalars(self, stmt: Any) -> _FakeResult:
        eq = self._extract_equalities(stmt)
        table = self._match_table(stmt)
        if table == "permissions" and "permissions.code__in" in eq:
            wanted = set(eq["permissions.code__in"])
            return _FakeResult([p for p in self.permissions if p.code in wanted])
        if table == "role_permissions" and "role_permissions.role_id" in eq:
            role_id = eq["role_permissions.role_id"]
            perm_ids = {rp.permission_id for rp in self.role_permissions if rp.role_id == role_id}
            # Distinguish select(RolePermission.permission_id) vs select(Permission.code)
            selected_cols = list(getattr(stmt, "selected_columns", ()))
            if selected_cols and getattr(selected_cols[0], "name", "") == "permission_id":
                return _FakeResult(list(perm_ids))
            codes = [p.code for p in self.permissions if p.id in perm_ids]
            return _FakeResult(codes)
        role_id = eq.get("role_permissions.role_id")
        perm_ids = {rp.permission_id for rp in self.role_permissions if rp.role_id == role_id}
        codes = [p.code for p in self.permissions if p.id in perm_ids]
        return _FakeResult(codes)

    def execute(self, stmt: Any) -> _FakeResult:
        eq = self._extract_equalities(stmt)
        user_id = eq.get("organization_memberships.user_id")
        org_filter = eq.get("organization_memberships.organization_id")
        role_scope_filter = eq.get("roles.scope")
        rows = []
        for m in self.memberships:
            if m.user_id != user_id or m.status != "active":
                continue
            if org_filter is not None and m.organization_id != org_filter:
                continue
            org = next(
                (
                    o
                    for o in self.organizations
                    if o.id == m.organization_id and o.is_active and o.archived_at is None
                ),
                None,
            )
            role = next(
                (
                    r
                    for r in self.roles
                    if r.id == m.role_id
                    and (role_scope_filter is None or r.scope == role_scope_filter)
                ),
                None,
            )
            if org is not None and role is not None:
                rows.append((m, org, role))
        return _FakeResult(rows)


@pytest.fixture()
def fake_db() -> FakeSession:
    return FakeSession()


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, fake_db: FakeSession) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_ENV", "testing")
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_EXPIRE_MINUTES", "30")
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: fake_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def _seed_tenant_data(fake_db: FakeSession) -> dict[str, Any]:
    ops_role = Role(
        id=str(uuid.uuid4()),
        code="operations_manager",
        name="Operations Manager",
        scope="organization",
        is_system=True,
    )
    viewer_role = Role(
        id=str(uuid.uuid4()),
        code="plant_analyst",
        name="Plant Analyst",
        scope="organization",
        is_system=False,
    )
    sys_role = Role(
        id=str(uuid.uuid4()),
        code="platform_superadmin",
        name="Platform Superadmin",
        scope="system",
        is_system=True,
    )
    perm_read = Permission(id=str(uuid.uuid4()), code="datasets:read", domain="datasets")
    perm_manage = Permission(id=str(uuid.uuid4()), code="memberships:manage", domain="identity")
    fake_db.roles.extend([ops_role, viewer_role, sys_role])
    fake_db.permissions.extend([perm_read, perm_manage])
    fake_db.role_permissions.extend(
        [
            RolePermission(id=str(uuid.uuid4()), role_id=ops_role.id, permission_id=perm_read.id),
            RolePermission(id=str(uuid.uuid4()), role_id=ops_role.id, permission_id=perm_manage.id),
            RolePermission(id=str(uuid.uuid4()), role_id=viewer_role.id, permission_id=perm_read.id),
        ]
    )

    org_a = Organization(id=str(uuid.uuid4()), name="Acme Plant A", slug="acme-a", is_active=True, archived_at=None)
    org_b = Organization(id=str(uuid.uuid4()), name="Beta Plant B", slug="beta-b", is_active=True, archived_at=None)
    fac_a = Facility(id=str(uuid.uuid4()), organization_id=org_a.id, name="A1", code="A1", archived_at=None)
    fac_b = Facility(id=str(uuid.uuid4()), organization_id=org_b.id, name="B1", code="B1", archived_at=None)
    ds_a = Dataset(id=str(uuid.uuid4()), organization_id=org_a.id, facility_id=fac_a.id, name="DS A", archived_at=None)
    ds_b = Dataset(id=str(uuid.uuid4()), organization_id=org_b.id, facility_id=fac_b.id, name="DS B", archived_at=None)
    fake_db.organizations.extend([org_a, org_b])
    fake_db.facilities.extend([fac_a, fac_b])
    fake_db.datasets.extend([ds_a, ds_b])

    user_a = User(
        id=str(uuid.uuid4()),
        email="ops@acme.example",
        full_name="Alex Manager",
        password_hash=hash_password("StrongPass123!"),
        is_active=True,
        is_verified=True,
        created_at=datetime.now(timezone.utc),
    )
    user_b = User(
        id=str(uuid.uuid4()),
        email="analyst@beta.example",
        full_name="Jordan Analyst",
        password_hash=hash_password("StrongPass123!"),
        is_active=True,
        is_verified=True,
        created_at=datetime.now(timezone.utc),
    )
    inactive_user = User(
        id=str(uuid.uuid4()),
        email="inactive@acme.example",
        full_name="Disabled User",
        password_hash=hash_password("StrongPass123!"),
        is_active=False,
        is_verified=True,
        created_at=datetime.now(timezone.utc),
    )
    fake_db.users.extend([user_a, user_b, inactive_user])

    membership_a = OrganizationMembership(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        user_id=user_a.id,
        role_id=ops_role.id,
        default_facility_id=fac_a.id,
        status="active",
        is_default=True,
    )
    membership_b = OrganizationMembership(
        id=str(uuid.uuid4()),
        organization_id=org_b.id,
        user_id=user_b.id,
        role_id=viewer_role.id,
        default_facility_id=fac_b.id,
        status="active",
        is_default=True,
    )
    fake_db.memberships.extend([membership_a, membership_b])

    return {
        "org_a": org_a,
        "org_b": org_b,
        "fac_a": fac_a,
        "fac_b": fac_b,
        "ds_a": ds_a,
        "ds_b": ds_b,
        "user_a": user_a,
        "user_b": user_b,
        "inactive_user": inactive_user,
        "ops_role": ops_role,
        "viewer_role": viewer_role,
        "sys_role": sys_role,
        "membership_a": membership_a,
        "membership_b": membership_b,
    }


def test_password_hashing_and_byte_limit() -> None:
    h1 = hash_password("SecurePlant#2026")
    h2 = hash_password("SecurePlant#2026")
    assert h1 != h2
    assert verify_password("SecurePlant#2026", h1) is True
    assert verify_password("WrongPassword", h1) is False
    with pytest.raises(ValueError):
        hash_password("a" * 73)


def test_register_and_duplicate_registration(client: TestClient, fake_db: FakeSession) -> None:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "New.User@Factory.Example",
            "password": "StrongPassword!1",
            "full_name": "New Manager",
            "organization_name": "Factory North",
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == "new.user@factory.example"
    assert "password_hash" not in body["user"]
    assert body["user"]["is_verified"] is False
    assert body["memberships"][0]["role_code"] == "operations_manager"
    assert set(body["memberships"][0]["permissions"]) == {
        entry[0] for entry in OPERATIONS_MANAGER_PERMISSION_CATALOG
    }
    assert any(log.action == "auth.register" for log in fake_db.audit_logs)

    dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "new.user@factory.example",
            "password": "StrongPassword!1",
            "full_name": "Duplicate Manager",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "EMAIL_ALREADY_EXISTS"


def test_register_rejects_privilege_escalation_fields(client: TestClient) -> None:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "attacker@example.com",
            "password": "StrongPassword!1",
            "full_name": "Sneaky User",
            "role_code": "platform_superadmin",
        },
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_login_success_and_invalid_credentials(client: TestClient, fake_db: FakeSession) -> None:
    _seed_tenant_data(fake_db)

    ok = client.post(
        "/api/v1/auth/login",
        json={"email": "OPS@ACME.EXAMPLE", "password": "StrongPass123!"},
    )
    assert ok.status_code == 200
    assert ok.json()["user"]["email"] == "ops@acme.example"

    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "ops@acme.example", "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401
    assert bad_pw.json()["error"]["code"] == "INVALID_CREDENTIALS"

    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "missing@acme.example", "password": "WrongPassword!"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_inactive_user_blocked_on_login_and_me(client: TestClient, fake_db: FakeSession) -> None:
    seeded = _seed_tenant_data(fake_db)
    inactive: User = seeded["inactive_user"]

    res = client.post(
        "/api/v1/auth/login",
        json={"email": inactive.email, "password": "StrongPass123!"},
    )
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "ACCOUNT_INACTIVE"

    token = create_access_token(inactive.id)
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 403
    assert me.json()["error"]["code"] == "ACCOUNT_INACTIVE"


def test_missing_malformed_expired_and_wrong_type_tokens(client: TestClient, fake_db: FakeSession) -> None:
    seeded = _seed_tenant_data(fake_db)
    user_a: User = seeded["user_a"]

    assert client.get("/api/v1/auth/me").status_code == 401

    malformed = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert malformed.status_code == 401
    assert malformed.json()["error"]["code"] == "INVALID_TOKEN"

    expired = create_access_token(user_a.id, expires_delta=timedelta(seconds=-10))
    exp_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert exp_res.status_code == 401
    assert exp_res.json()["error"]["code"] == "TOKEN_EXPIRED"

    wrong_type = jwt.encode(
        {
            "sub": user_a.id,
            "typ": "refresh",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    wt_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {wrong_type}"})
    assert wt_res.status_code == 401
    assert wt_res.json()["error"]["code"] == "INVALID_TOKEN"


def test_organization_isolation_and_cross_tenant_fk_validation(
    client: TestClient, fake_db: FakeSession
) -> None:
    seeded = _seed_tenant_data(fake_db)
    user_a: User = seeded["user_a"]
    org_a: Organization = seeded["org_a"]
    org_b: Organization = seeded["org_b"]
    fac_b: Facility = seeded["fac_b"]
    ds_b: Dataset = seeded["ds_b"]

    token_a = create_access_token(user_a.id)
    headers = {"Authorization": f"Bearer {token_a}"}

    allowed = client.get(f"/api/v1/auth/organizations/{org_a.id}/access", headers=headers)
    assert allowed.status_code == 200
    assert allowed.json()["role_code"] == "operations_manager"

    denied = client.get(f"/api/v1/auth/organizations/{org_b.id}/access", headers=headers)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "ORGANIZATION_ACCESS_DENIED"

    missing_org = client.get(
        f"/api/v1/auth/organizations/{uuid.uuid4()}/access",
        headers=headers,
    )
    assert missing_org.status_code == 403

    with pytest.raises(PowerWiseAPIError) as exc_info:
        get_org_scoped_resource(fake_db, Dataset, ds_b.id, org_a.id, resource_name="Dataset")
    assert exc_info.value.status_code == 404

    with pytest.raises(PowerWiseAPIError) as fk_exc:
        assert_same_organization_refs(fake_db, org_a.id, facility_id=fac_b.id)
    assert fk_exc.value.status_code == 404


def test_role_and_permission_guards_and_escalation_block(fake_db: FakeSession) -> None:
    seeded = _seed_tenant_data(fake_db)
    ctx_b = OrganizationContext(
        user=seeded["user_b"],
        organization=seeded["org_b"],
        membership=seeded["membership_b"],
        role=seeded["viewer_role"],
        permissions=frozenset({"datasets:read"}),
    )

    with pytest.raises(PowerWiseAPIError) as role_exc:
        require_roles("operations_manager")(ctx_b)
    assert role_exc.value.status_code == 403
    assert role_exc.value.code == "INSUFFICIENT_ROLE"

    with pytest.raises(PowerWiseAPIError) as perm_exc:
        require_permissions("memberships:manage")(ctx_b)
    assert perm_exc.value.status_code == 403
    assert perm_exc.value.code == "INSUFFICIENT_PERMISSION"

    ctx_a = OrganizationContext(
        user=seeded["user_a"],
        organization=seeded["org_a"],
        membership=seeded["membership_a"],
        role=seeded["ops_role"],
        permissions=frozenset({"datasets:read", "memberships:manage"}),
    )
    with pytest.raises(PowerWiseAPIError) as esc_exc:
        assert_role_assignment_allowed(
            fake_db,
            ctx_a,
            target_organization_id=seeded["org_a"].id,
            target_role_code="platform_superadmin",
        )
    assert esc_exc.value.status_code == 403
    assert esc_exc.value.code == "PRIVILEGE_ESCALATION_DENIED"

    allowed_role = assert_role_assignment_allowed(
        fake_db,
        ctx_a,
        target_organization_id=seeded["org_a"].id,
        target_role_code="plant_analyst",
    )
    assert allowed_role.code == "plant_analyst"


def test_stateless_logout_and_password_reset_501(client: TestClient, fake_db: FakeSession) -> None:
    seeded = _seed_tenant_data(fake_db)
    token_a = create_access_token(seeded["user_a"].id)

    logout_res = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert logout_res.status_code == 200
    assert logout_res.json()["token_invalidated"] is False
    assert any(log.action == "auth.logout" for log in fake_db.audit_logs)

    reset_res = client.post(
        "/api/v1/auth/password-reset",
        json={"email": "ops@acme.example"},
    )
    assert reset_res.status_code == 501
    assert reset_res.json()["error"]["code"] == "PASSWORD_RESET_NOT_IMPLEMENTED"


def test_operations_manager_permission_seeding_is_idempotent_and_scope_safe(
    fake_db: FakeSession,
) -> None:
    role_first = ensure_operations_manager_role_and_permissions(fake_db)
    perm_count_first = len(fake_db.permissions)
    link_count_first = len(fake_db.role_permissions)

    assert role_first.scope == "organization"
    assert perm_count_first == len(OPERATIONS_MANAGER_PERMISSION_CATALOG)
    assert link_count_first == len(OPERATIONS_MANAGER_PERMISSION_CATALOG)

    # Calling a second time must not create duplicate roles, permissions, or links
    role_second = ensure_operations_manager_role_and_permissions(fake_db)
    assert role_second.id == role_first.id
    assert len(fake_db.permissions) == perm_count_first
    assert len(fake_db.role_permissions) == link_count_first

    # Misconfigured system-scoped role with same code must be rejected
    bad_db = FakeSession()
    bad_db.roles.append(
        Role(
            id=str(uuid.uuid4()),
            code="operations_manager",
            name="Bad System Role",
            scope="system",
            is_system=True,
        )
    )
    with pytest.raises(PowerWiseAPIError) as exc_info:
        ensure_operations_manager_role_and_permissions(bad_db)
    assert exc_info.value.code == "RBAC_CONFIGURATION_ERROR"


def test_permission_subset_escalation_blocked(fake_db: FakeSession) -> None:
    seeded = _seed_tenant_data(fake_db)
    extra_perm = Permission(id=str(uuid.uuid4()), code="billing:manage", domain="billing")
    elevated_role = Role(
        id=str(uuid.uuid4()),
        code="org_billing_lead",
        name="Billing Lead",
        scope="organization",
        is_system=False,
    )
    fake_db.permissions.append(extra_perm)
    fake_db.roles.append(elevated_role)
    fake_db.role_permissions.append(
        RolePermission(id=str(uuid.uuid4()), role_id=elevated_role.id, permission_id=extra_perm.id)
    )

    actor_ctx = OrganizationContext(
        user=seeded["user_a"],
        organization=seeded["org_a"],
        membership=seeded["membership_a"],
        role=seeded["ops_role"],
        permissions=frozenset({"datasets:read", "memberships:manage"}),
    )
    with pytest.raises(PowerWiseAPIError) as exc_info:
        assert_role_assignment_allowed(
            fake_db,
            actor_ctx,
            target_organization_id=seeded["org_a"].id,
            target_role_code="org_billing_lead",
        )
    assert exc_info.value.code == "PRIVILEGE_ESCALATION_DENIED"


def test_register_non_email_integrity_error_rolls_back_cleanly(
    monkeypatch: pytest.MonkeyPatch, fake_db: FakeSession
) -> None:
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    get_settings.cache_clear()

    def _boom_commit() -> None:
        raise IntegrityError("INSERT", {}, Exception("slug conflict"))

    fake_db.commit = _boom_commit  # type: ignore[method-assign]
    with pytest.raises(PowerWiseAPIError) as exc_info:
        register_user(
            fake_db,
            RegisterRequest(
                email="race@acme.example",
                password="StrongPassword!1",
                full_name="Race User",
                organization_name="Race Org",
            ),
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "REGISTRATION_CONFLICT"
    assert fake_db.rollbacks == 1
    assert fake_db.users == []
    assert fake_db.organizations == []


def test_logout_succeeds_without_db_and_during_db_failure(
    monkeypatch: pytest.MonkeyPatch, fake_db: FakeSession
) -> None:
    monkeypatch.setenv("APP_ENV", "testing")
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()

    app = create_app()
    token = create_access_token(str(uuid.uuid4()))

    # Case 1: No DB configured and no dependency override -> still 200 OK
    with TestClient(app) as no_db_client:
        res = no_db_client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 200
        assert res.json()["token_invalidated"] is False
        assert res.json()["audit_recorded"] is False

    # Case 2: DB commit throws -> rollback safely, still 200 OK
    def _fail_commit() -> None:
        raise RuntimeError("DB outage")

    fake_db.commit = _fail_commit  # type: ignore[method-assign]
    app.dependency_overrides[get_db] = lambda: fake_db
    with TestClient(app) as failing_db_client:
        res2 = failing_db_client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res2.status_code == 200
        assert res2.json()["token_invalidated"] is False
        assert res2.json()["audit_recorded"] is False
        assert fake_db.rollbacks == 1
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def test_missing_jti_and_archived_org_and_inactive_membership_rejected(
    client: TestClient, fake_db: FakeSession
) -> None:
    seeded = _seed_tenant_data(fake_db)
    user_a: User = seeded["user_a"]
    org_a: Organization = seeded["org_a"]
    membership_a: OrganizationMembership = seeded["membership_a"]

    # Missing jti rejected
    no_jti = jwt.encode(
        {
            "sub": user_a.id,
            "typ": "access",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {no_jti}"}).status_code == 401

    headers = {"Authorization": f"Bearer {create_access_token(user_a.id)}"}

    # Archived org denied
    org_a.archived_at = datetime.now(timezone.utc)
    assert client.get(f"/api/v1/auth/organizations/{org_a.id}/access", headers=headers).status_code == 403
    org_a.archived_at = None

    # Inactive membership denied
    membership_a.status = "suspended"
    assert client.get(f"/api/v1/auth/organizations/{org_a.id}/access", headers=headers).status_code == 403

