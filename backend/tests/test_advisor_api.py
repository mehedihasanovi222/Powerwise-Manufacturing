"""Automated tests for the PowerWise AI Advisor API and service layer.

Uses in-memory fake sessions and a fake AdvisorLLMClient so tests exercise real
FastAPI routing, JWT auth, RBAC permission filtering, cross-tenant isolation,
prompt grounding, stateless history bounding, audit logging, and error handling
with zero PostgreSQL or live Gemini API calls.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
import json
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.dependencies import OrganizationContext
from app.core.errors import PowerWiseAPIError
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
from app.models.energy import (
    Dataset,
    DemandLimit,
    ElectricityTariff,
    EnergySource,
    Equipment,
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
from app.models.production import MaintenanceWindow, ProductionOrder
from app.models.reporting import AuditLog, FactorySettings
from app.models.scheduling import (
    BusinessImpactComparison,
    ScheduleAlternative,
    ScheduleRun,
)
from app.schemas.advisor import (
    AdvisorChatMessage,
    AdvisorChatRequest,
    AdvisorInsightRequest,
)
from app.services import advisor_service
from app.services.advisor_service import (
    GeminiInteractionsClient,
    StatelessConversationHistoryStore,
    _classify_gemini_error,
    _extract_interaction_text,
    _is_simple_greeting,
    _parse_json_object,
    _resolve_thinking_level,
    answer_advisor_chat,
    generate_proactive_insight,
    get_advisor_status,
)
from app.services.auth_service import OPERATIONS_MANAGER_PERMISSION_CATALOG

TEST_JWT_SECRET = "test_only_advisor_jwt_secret_0123456789abcdef0123456789abcdef"
TEST_GEMINI_KEY = "test_gemini_secret_never_leak_9876543210"


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        return list(self.rows)


class _FakeAdvisorLLMClient:
    """Test double recording prompts and returning controlled JSON or raising errors."""

    def __init__(self, response: dict[str, Any] | None = None, error: Exception | None = None) -> None:
        self.response = response or {}
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def generate_structured_json(
        self,
        *,
        model: str,
        system_instruction: str,
        prompt: str,
        response_schema: dict[str, Any],
        timeout_seconds: float,
        max_output_tokens: int,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "model": model,
                "system_instruction": system_instruction,
                "prompt": prompt,
                "response_schema": response_schema,
                "timeout_seconds": timeout_seconds,
                "max_output_tokens": max_output_tokens,
            }
        )
        if self.error is not None:
            raise self.error
        return self.response


class AdvisorFakeSession:
    """Minimal in-memory SQLAlchemy Session double for Advisor service & API tests."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.roles: list[Role] = []
        self.permissions: list[Permission] = []
        self.role_permissions: list[RolePermission] = []
        self.organizations: list[Organization] = []
        self.facilities: list[Facility] = []
        self.memberships: list[OrganizationMembership] = []
        self.datasets: list[Dataset] = []
        self.forecast_runs: list[ForecastRun] = []
        self.forecast_points: list[ForecastPoint] = []
        self.anomaly_runs: list[AnomalyRun] = []
        self.anomaly_events: list[AnomalyEvent] = []
        self.snapshots: list[EnergyAnalyticsSnapshot] = []
        self.tariffs: list[ElectricityTariff] = []
        self.demand_limits: list[DemandLimit] = []
        self.equipment: list[Equipment] = []
        self.energy_sources: list[EnergySource] = []
        self.disruptions: list[GridDisruptionEvent] = []
        self.backup_logs: list[BackupEnergyLog] = []
        self.orders: list[ProductionOrder] = []
        self.maintenance: list[MaintenanceWindow] = []
        self.schedule_runs: list[ScheduleRun] = []
        self.schedule_alternatives: list[ScheduleAlternative] = []
        self.impact_comparisons: list[BusinessImpactComparison] = []
        self.factory_settings: list[FactorySettings] = []
        self.audit_logs: list[AuditLog] = []
        self.commits = 0
        self.rollbacks = 0

    def _bucket(self, entity: Any) -> list[Any]:
        mapping: dict[Any, list[Any]] = {
            User: self.users,
            Role: self.roles,
            Permission: self.permissions,
            RolePermission: self.role_permissions,
            Organization: self.organizations,
            Facility: self.facilities,
            OrganizationMembership: self.memberships,
            Dataset: self.datasets,
            ForecastRun: self.forecast_runs,
            ForecastPoint: self.forecast_points,
            AnomalyRun: self.anomaly_runs,
            AnomalyEvent: self.anomaly_events,
            EnergyAnalyticsSnapshot: self.snapshots,
            ElectricityTariff: self.tariffs,
            DemandLimit: self.demand_limits,
            Equipment: self.equipment,
            EnergySource: self.energy_sources,
            GridDisruptionEvent: self.disruptions,
            BackupEnergyLog: self.backup_logs,
            ProductionOrder: self.orders,
            MaintenanceWindow: self.maintenance,
            ScheduleRun: self.schedule_runs,
            ScheduleAlternative: self.schedule_alternatives,
            BusinessImpactComparison: self.impact_comparisons,
            FactorySettings: self.factory_settings,
            AuditLog: self.audit_logs,
        }
        return mapping.get(entity, [])

    def _matches_clause(self, obj: Any, clause: Any) -> bool:
        try:
            left = clause.left
            right = clause.right
            col_name = getattr(left, "name", None)
            if col_name is None:
                return True
            actual = getattr(obj, col_name, None)
            op = getattr(clause.operator, "__name__", "")
            val = getattr(right, "value", right)
            if op == "eq":
                return actual == val
            if op == "is_":
                return actual is val
            if op == "is_not":
                return actual is not val
            if op == "not_in_op":
                return actual not in (val or ())
            if op == "in_op":
                return actual in (val or ())
        except Exception:
            return True
        return True

    def _filter_rows(self, entity: Any, stmt: Any) -> list[Any]:
        rows = list(self._bucket(entity))
        criteria = getattr(stmt, "_where_criteria", ())
        for criterion in criteria:
            rows = [r for r in rows if self._matches_clause(r, criterion)]
        limit_clause = getattr(stmt, "_limit_clause", None)
        if limit_clause is not None and getattr(limit_clause, "value", None) is not None:
            rows = rows[: int(limit_clause.value)]
        return rows

    def scalar(self, stmt: Any) -> Any:
        rows = self.scalars(stmt).all()
        return rows[0] if rows else None

    def scalars(self, stmt: Any) -> _FakeResult:
        descs = getattr(stmt, "column_descriptions", [])
        if not descs:
            return _FakeResult([])
        entity = descs[0].get("entity")
        if entity is Permission:
            # Handle role-permission join lookup used by get_role_permissions().
            role_id = None
            for criterion in getattr(stmt, "_where_criteria", ()):
                if getattr(getattr(criterion, "left", None), "name", None) == "role_id":
                    role_id = getattr(criterion.right, "value", None)
            if role_id is not None:
                perm_ids = {rp.permission_id for rp in self.role_permissions if rp.role_id == role_id}
                codes = [p.code for p in self.permissions if p.id in perm_ids]
                return _FakeResult(codes)
        return _FakeResult(self._filter_rows(entity, stmt))

    def execute(self, stmt: Any) -> _FakeResult:
        descs = getattr(stmt, "column_descriptions", [])
        if len(descs) == 3:
            # OrganizationMembership, Organization, Role join in require_organization_access
            org_id = None
            user_id = None
            for criterion in getattr(stmt, "_where_criteria", ()):
                name = getattr(getattr(criterion, "left", None), "name", None)
                if name == "organization_id":
                    org_id = getattr(criterion.right, "value", None)
                elif name == "user_id":
                    user_id = getattr(criterion.right, "value", None)
            matches = []
            for mem in self.memberships:
                if mem.organization_id == org_id and mem.user_id == user_id and mem.status == "active":
                    org = next((o for o in self.organizations if o.id == mem.organization_id and o.is_active and o.archived_at is None), None)
                    role = next((r for r in self.roles if r.id == mem.role_id and r.scope == "organization"), None)
                    if org and role:
                        matches.append((mem, org, role))
            return _FakeResult(matches)
        return _FakeResult([])

    def add(self, obj: Any) -> None:
        if isinstance(obj, AuditLog):
            if not getattr(obj, "id", None):
                obj.id = str(uuid.uuid4())
            self.audit_logs.append(obj)

    def flush(self) -> None:
        pass

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


def _seed_world(
    *,
    role_permissions: list[str] | None = None,
) -> tuple[AdvisorFakeSession, dict[str, Any]]:
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    db = AdvisorFakeSession()

    org_a = Organization(id=str(uuid.uuid4()), name="Alpha Steel", slug="alpha-steel", is_active=True, archived_at=None)
    org_b = Organization(id=str(uuid.uuid4()), name="Beta Foundry", slug="beta-foundry", is_active=True, archived_at=None)
    db.organizations.extend([org_a, org_b])

    fac_a1 = Facility(id=str(uuid.uuid4()), organization_id=org_a.id, name="Plant A1", code="A1", archived_at=None)
    fac_a2 = Facility(id=str(uuid.uuid4()), organization_id=org_a.id, name="Plant A2", code="A2", archived_at=None)
    fac_b1 = Facility(id=str(uuid.uuid4()), organization_id=org_b.id, name="Plant B1", code="B1", archived_at=None)
    db.facilities.extend([fac_a1, fac_a2, fac_b1])

    user_a = User(
        id=str(uuid.uuid4()),
        email="ops@alpha.test",
        full_name="Ops Manager",
        password_hash="hashed",
        is_active=True,
        is_verified=True,
    )
    db.users.append(user_a)

    role = Role(id=str(uuid.uuid4()), code="operations_manager", name="Operations Manager", scope="organization", is_system=True)
    db.roles.append(role)

    allowed_codes = (
        set(role_permissions)
        if role_permissions is not None
        else {entry[0] for entry in OPERATIONS_MANAGER_PERMISSION_CATALOG}
    )
    for code, domain, desc in OPERATIONS_MANAGER_PERMISSION_CATALOG:
        perm = Permission(id=str(uuid.uuid4()), code=code, domain=domain, description=desc)
        db.permissions.append(perm)
        if code in allowed_codes:
            db.role_permissions.append(RolePermission(role_id=role.id, permission_id=perm.id))

    mem_a = OrganizationMembership(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        user_id=user_a.id,
        role_id=role.id,
        default_facility_id=fac_a1.id,
        status="active",
        is_default=True,
    )
    db.memberships.append(mem_a)

    ds_a = Dataset(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="steel_hourly_2018.csv",
        energy_unit="kWh",
        record_count=8760,
        review_status="approved",
        period_start=now,
        period_end=now,
        archived_at=None,
    )
    ds_b = Dataset(
        id=str(uuid.uuid4()),
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        name="beta_private.csv",
        energy_unit="kWh",
        record_count=100,
        review_status="approved",
        archived_at=None,
    )
    db.datasets.extend([ds_a, ds_b])

    run_a = ForecastRun(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a.id,
        method_name="hist_gradient_boosting_1h_v1",
        result_origin="ml_model",
        status="completed",
        target_metric="energy_kwh",
        interval_granularity="hourly",
        horizon_steps=1,
        peak_risk_threshold_kw=Decimal("100.0000"),
        parameters_json={"model_key": "powerwise_energy_forecast_v1", "prediction_type": "one-step-ahead"},
        summary_metrics_json={"predicted_energy_kwh": 112.5, "is_peak_risk": True, "peak_risk_level": "elevated"},
        created_at=now,
    )
    run_b = ForecastRun(
        id=str(uuid.uuid4()),
        organization_id=org_b.id,
        facility_id=fac_b1.id,
        dataset_id=ds_b.id,
        method_name="hist_gradient_boosting_1h_v1",
        result_origin="ml_model",
        status="completed",
        target_metric="energy_kwh",
        interval_granularity="hourly",
        horizon_steps=1,
        created_at=now,
    )
    db.forecast_runs.extend([run_a, run_b])
    db.forecast_points.append(
        ForecastPoint(
            id=str(uuid.uuid4()),
            forecast_run_id=run_a.id,
            step_index=0,
            target_timestamp=now,
            predicted_value=Decimal("112.5000"),
            is_peak_risk=True,
            peak_risk_level="elevated",
        )
    )

    anom_a = AnomalyRun(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        dataset_id=ds_a.id,
        method_name="z_score",
        result_origin="statistical_engine",
        status="completed",
        sensitivity_threshold=Decimal("2.0000"),
        anomaly_count=1,
        created_at=now,
    )
    db.anomaly_runs.append(anom_a)
    db.anomaly_events.append(
        AnomalyEvent(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            anomaly_run_id=anom_a.id,
            detected_at=now,
            observed_value=Decimal("210.0000"),
            expected_value=Decimal("105.0000"),
            deviation_score=Decimal("3.4000"),
            deviation_pct=Decimal("100.0000"),
            severity="High",
            direction="high",
            classification="Unclassified",
        )
    )

    sched_a = ScheduleRun(
        id=str(uuid.uuid4()),
        organization_id=org_a.id,
        facility_id=fac_a1.id,
        name="Furnace Batch Plan",
        mode="single_order",
        status="completed",
        recommended_strategy_key="cost_min",
        created_at=now,
    )
    db.schedule_runs.append(sched_a)
    db.schedule_alternatives.append(
        ScheduleAlternative(
            id=str(uuid.uuid4()),
            schedule_run_id=sched_a.id,
            strategy_key="cost_min",
            label="Cost-Minimized",
            is_recommended=True,
            is_feasible=True,
            meets_deadline=True,
            deadline_risk_level="low",
            estimated_energy_kwh=Decimal("400.0000"),
            estimated_peak_kw=Decimal("80.0000"),
            estimated_total_cost=Decimal("64.0000"),
            currency_code="USD",
        )
    )
    db.impact_comparisons.append(
        BusinessImpactComparison(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            schedule_run_id=sched_a.id,
            baseline_label="Immediate",
            recommended_label="Cost-Minimized",
            currency_code="USD",
            estimated_cost_delta=Decimal("-12.0000"),
            estimated_cost_delta_pct=Decimal("-15.7900"),
            is_realized_actual=False,
        )
    )

    db.tariffs.append(
        ElectricityTariff(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            name="Industrial TOU",
            tariff_structure="tou",
            tariff_band="Peak",
            currency_code="USD",
            base_rate_per_kwh=Decimal("0.140000"),
            peak_rate_per_kwh=Decimal("0.220000"),
            off_peak_rate_per_kwh=Decimal("0.090000"),
            is_active=True,
        )
    )
    db.disruptions.append(
        GridDisruptionEvent(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            event_type="voltage_sag",
            severity="medium",
            title="Feeder dip",
            started_at=now,
            duration_minutes=Decimal("18.00"),
            archived_at=None,
        )
    )
    db.orders.append(
        ProductionOrder(
            id=str(uuid.uuid4()),
            organization_id=org_a.id,
            facility_id=fac_a1.id,
            order_code="ORD-101",
            name="Roll Batch 101",
            priority="high",
            status="queued",
            required_quantity=Decimal("250.0000"),
            production_duration_hours=Decimal("5.0000"),
            archived_at=None,
        )
    )

    ctx = OrganizationContext(
        user=user_a,
        organization=org_a,
        membership=mem_a,
        role=role,
        permissions=frozenset(allowed_codes),
    )

    return db, {
        "org_a": org_a,
        "org_b": org_b,
        "fac_a1": fac_a1,
        "fac_a2": fac_a2,
        "fac_b1": fac_b1,
        "user_a": user_a,
        "ds_a": ds_a,
        "ds_b": ds_b,
        "run_a": run_a,
        "run_b": run_b,
        "anom_a": anom_a,
        "sched_a": sched_a,
        "ctx": ctx,
    }


def _make_client(db: AdvisorFakeSession, monkeypatch: pytest.MonkeyPatch, *, gemini_key: str = TEST_GEMINI_KEY) -> TestClient:
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("GEMINI_API_KEY", gemini_key)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-helium")
    get_settings.cache_clear()
    app = create_app()

    def _override_db() -> Iterator[AdvisorFakeSession]:
        yield db

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_config_rejects_placeholder_gemini_keys() -> None:
    assert not Settings(gemini_api_key="").is_advisor_configured
    assert not Settings(gemini_api_key="MY_GEMINI_API_KEY").is_advisor_configured
    assert not Settings(gemini_api_key="placeholder_value").is_advisor_configured
    assert Settings(gemini_api_key=TEST_GEMINI_KEY).is_advisor_configured


def test_status_endpoint_never_leaks_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    db, data = _seed_world()
    client = _make_client(db, monkeypatch, gemini_key=TEST_GEMINI_KEY)
    token = create_access_token(data["user_a"].id)

    res = client.get(
        f"/api/v1/organizations/{data['org_a'].id}/advisor/status",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["configured"] is True
    assert body["model"] == "gemini-helium"
    assert body["history_storage_mode"] == "stateless"
    assert TEST_GEMINI_KEY not in res.text


def test_advisor_requires_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    db, data = _seed_world()
    client = _make_client(db, monkeypatch)

    for method, suffix, body in (
        ("GET", "status", None),
        ("POST", "insights", {"insight_type": "forecast"}),
        ("POST", "chat", {"message": "What is my next-hour forecast?"}),
    ):
        res = client.request(
            method,
            f"/api/v1/organizations/{data['org_a'].id}/advisor/{suffix}",
            json=body,
        )
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "AUTH_REQUIRED"


def test_advisor_denies_cross_tenant_organization(monkeypatch: pytest.MonkeyPatch) -> None:
    db, data = _seed_world()
    client = _make_client(db, monkeypatch)
    token = create_access_token(data["user_a"].id)

    res = client.post(
        f"/api/v1/organizations/{data['org_b'].id}/advisor/chat",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "Summarize plant data"},
    )
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "ORGANIZATION_ACCESS_DENIED"


def test_advisor_denies_missing_analytics_read_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    db, data = _seed_world(role_permissions=["energy:read"])
    client = _make_client(db, monkeypatch)
    token = create_access_token(data["user_a"].id)

    res = client.post(
        f"/api/v1/organizations/{data['org_a'].id}/advisor/insights",
        headers={"Authorization": f"Bearer {token}"},
        json={"insight_type": "forecast"},
    )
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "INSUFFICIENT_PERMISSION"


def test_service_blocks_cross_tenant_forecast_run_id() -> None:
    db, data = _seed_world()
    fake_llm = _FakeAdvisorLLMClient()
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    with pytest.raises(PowerWiseAPIError) as exc_info:
        generate_proactive_insight(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorInsightRequest(
                insight_type="forecast",
                context_refs={"forecast_run_id": data["run_b"].id},
            ),
            settings=settings,
            llm_client=fake_llm,
        )
    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "RESOURCE_NOT_FOUND"
    assert fake_llm.calls == []


def test_service_blocks_facility_mismatch() -> None:
    db, data = _seed_world()
    fake_llm = _FakeAdvisorLLMClient()
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    with pytest.raises(PowerWiseAPIError) as exc_info:
        generate_proactive_insight(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorInsightRequest(
                insight_type="forecast",
                context_refs={
                    "facility_id": data["fac_a2"].id,
                    "forecast_run_id": data["run_a"].id,
                },
            ),
            settings=settings,
            llm_client=fake_llm,
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "CONTEXT_FACILITY_MISMATCH"


def test_insight_respects_rbac_slice_filtering() -> None:
    # Caller has only analytics:read; tariffs, disruptions, production, scheduling must be excluded.
    db, data = _seed_world(role_permissions=["analytics:read"])
    fake_llm = _FakeAdvisorLLMClient(
        response={
            "title": "Next-Hour Forecast Overview",
            "plain_language_summary": "Predicted next-hour energy is 112.5 kWh (elevated peak risk).",
            "verified_facts": ["Predicted energy for next hour is 112.5 kWh."],
            "recommendations": [
                {
                    "action": "Monitor peak-load equipment closely next hour.",
                    "rationale": "Predicted 112.5 kWh exceeds the 100 kW threshold.",
                    "basis": "forecast_run",
                    "expected_impact": "Helps avoid unexpected peak demand charges.",
                    "priority": "high",
                }
            ],
            "implications": {
                "energy": "Elevated 1-hour energy demand relative to the 100 kW limit.",
                "cost": "Tariff data unavailable due to permission limits.",
                "production": "Production order data unavailable due to permission limits.",
            },
            "uncertainty_and_limitations": ["Model v1 is validated only for one-step-ahead (t+1) hourly forecasting."],
        }
    )
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    result = generate_proactive_insight(
        db,  # type: ignore[arg-type]
        data["ctx"],
        AdvisorInsightRequest(insight_type="forecast"),
        settings=settings,
        llm_client=fake_llm,
    )
    assert result.history_storage_mode == "stateless"
    assert "forecast_run" in result.data_sources_used
    assert "energy_assets_and_tariffs_restricted_by_permission" in result.unavailable_data
    assert "disruptions_restricted_by_permission" in result.unavailable_data
    assert "production_restricted_by_permission" in result.unavailable_data
    assert "scheduling_restricted_by_permission" in result.unavailable_data
    sent_prompt = fake_llm.calls[0]["prompt"]
    assert "Industrial TOU" not in sent_prompt
    assert "Feeder dip" not in sent_prompt
    assert "Roll Batch 101" not in sent_prompt
    assert "Furnace Batch Plan" not in sent_prompt
    assert db.audit_logs[-1].action == "advisor.insight_generated"


def test_insight_rejects_missing_target_analysis() -> None:
    db, data = _seed_world()
    db.forecast_runs.clear()
    fake_llm = _FakeAdvisorLLMClient()
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    with pytest.raises(PowerWiseAPIError) as exc_info:
        generate_proactive_insight(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorInsightRequest(insight_type="forecast"),
            settings=settings,
            llm_client=fake_llm,
        )
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "ADVISOR_DATA_UNAVAILABLE"
    assert fake_llm.calls == []


def test_insight_and_chat_fail_honestly_when_key_missing() -> None:
    db, data = _seed_world()
    settings = Settings(gemini_api_key="")

    assert get_advisor_status(settings).configured is False

    with pytest.raises(PowerWiseAPIError) as exc_info:
        generate_proactive_insight(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorInsightRequest(insight_type="forecast"),
            settings=settings,
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "ADVISOR_NOT_CONFIGURED"

    with pytest.raises(PowerWiseAPIError) as exc_info2:
        answer_advisor_chat(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorChatRequest(message="Explain the forecast"),
            settings=settings,
        )
    assert exc_info2.value.status_code == 503
    assert exc_info2.value.code == "ADVISOR_NOT_CONFIGURED"


def test_chat_bounds_stateless_history_and_preserves_conversation_id() -> None:
    db, data = _seed_world()
    fake_llm = _FakeAdvisorLLMClient(
        response={
            "answer": "Your latest next-hour ML forecast is 112.5 kWh.",
            "verified_facts": ["forecast_run predicted 112.5 kWh for t+1."],
            "suggestions": ["Review peak-load machines before the next hour."],
            "uncertainty_and_limitations": ["Model v1 is validated only for t+1."],
            "follow_up_prompts": ["Which active tariff applies during this hour?"],
        }
    )
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY, advisor_max_history_turns=2)
    conv_id = str(uuid.uuid4())
    history = [
        AdvisorChatMessage(role="user", content="turn 1"),
        AdvisorChatMessage(role="assistant", content="reply 1"),
        AdvisorChatMessage(role="user", content="turn 2"),
        AdvisorChatMessage(role="assistant", content="reply 2"),
    ]

    reply = answer_advisor_chat(
        db,  # type: ignore[arg-type]
        data["ctx"],
        AdvisorChatRequest(message="What about peak risk?", history=history, conversation_id=conv_id),
        settings=settings,
        llm_client=fake_llm,
        history_store=StatelessConversationHistoryStore(),
    )
    assert reply.conversation_id == conv_id
    assert reply.history_storage_mode == "stateless"
    prompt = fake_llm.calls[0]["prompt"]
    assert "turn 1" not in prompt
    assert "turn 2" in prompt
    assert "reply 2" in prompt
    assert "Industrial TOU" in prompt
    assert db.audit_logs[-1].action == "advisor.chat_responded"


def test_parse_json_object_rejects_malformed_output() -> None:
    parsed = _parse_json_object('```json\n{"answer": "ok"}\n```')
    assert parsed == {"answer": "ok"}

    with pytest.raises(PowerWiseAPIError) as exc_info:
        _parse_json_object("not json at all")
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "ADVISOR_UPSTREAM_ERROR"


def test_chat_api_passes_message_limit_and_validates_explicit_schedule_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    db, data = _seed_world(role_permissions=["analytics:read"])
    client = _make_client(db, monkeypatch)
    token = create_access_token(data["user_a"].id)

    res = client.post(
        f"/api/v1/organizations/{data['org_a'].id}/advisor/chat",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "message": "Review this schedule run",
            "context_refs": {"schedule_run_id": data["sched_a"].id},
        },
    )
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "INSUFFICIENT_PERMISSION"

    # Also verify message too long error
    monkeypatch.setattr(advisor_service, "get_settings", lambda: Settings(gemini_api_key=TEST_GEMINI_KEY, advisor_max_message_chars=100))
    res2 = client.post(
        f"/api/v1/organizations/{data['org_a'].id}/advisor/chat",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "x" * 150},
    )
    assert res2.status_code == 422
    assert res2.json()["error"]["code"] == "ADVISOR_MESSAGE_TOO_LONG"


def test_simple_greeting_uses_lightweight_context_without_analysis_data() -> None:
    db, data = _seed_world()
    db.datasets.clear()
    db.forecast_runs.clear()
    db.anomaly_runs.clear()
    db.schedule_runs.clear()
    db.tariffs.clear()
    db.disruptions.clear()
    db.orders.clear()

    fake_llm = _FakeAdvisorLLMClient(
        response={
            "answer": "Hi! I'm the PowerWise AI Advisor. Upload and analyze a CSV dataset to unlock plant-specific insights.",
            "verified_facts": [],
            "suggestions": ["Upload an energy CSV on Data Management and apply ingestion."],
            "uncertainty_and_limitations": [],
            "follow_up_prompts": ["What CSV columns does PowerWise support?"],
        }
    )
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    reply = answer_advisor_chat(
        db,  # type: ignore[arg-type]
        data["ctx"],
        AdvisorChatRequest(message="Hi"),
        settings=settings,
        llm_client=fake_llm,
    )
    assert reply.answer.startswith("Hi!")
    assert reply.history_storage_mode == "stateless"
    sent_prompt = fake_llm.calls[0]["prompt"]
    assert '"greeting_mode": true' in sent_prompt
    assert "Industrial TOU" not in sent_prompt
    assert "dataset_energy_summary" not in sent_prompt
    assert "unavailable_data" not in sent_prompt
    assert _is_simple_greeting("Hi") is True
    assert _is_simple_greeting("Hello!") is True
    assert _is_simple_greeting("What is my peak demand?") is False
    assert _resolve_thinking_level("gemini-helium", fast_greeting=True) == "minimal"
    assert _resolve_thinking_level("gemini-helium", fast_greeting=False) == "low"


def test_simple_greeting_still_enforces_tenant_isolation_and_rbac() -> None:
    db, data = _seed_world(role_permissions=["analytics:read"])
    fake_llm = _FakeAdvisorLLMClient()
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    with pytest.raises(PowerWiseAPIError) as exc_tenant:
        answer_advisor_chat(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorChatRequest(message="Hello", context_refs={"dataset_id": data["ds_b"].id}),
            settings=settings,
            llm_client=fake_llm,
        )
    assert exc_tenant.value.status_code == 404
    assert exc_tenant.value.code == "RESOURCE_NOT_FOUND"

    with pytest.raises(PowerWiseAPIError) as exc_rbac:
        answer_advisor_chat(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorChatRequest(message="Hi", context_refs={"schedule_run_id": data["sched_a"].id}),
            settings=settings,
            llm_client=fake_llm,
        )
    assert exc_rbac.value.status_code == 403
    assert exc_rbac.value.code == "INSUFFICIENT_PERMISSION"
    assert fake_llm.calls == []


def test_overview_insight_requires_persisted_analytical_data() -> None:
    db, data = _seed_world()
    # Dataset exists as metadata only (uploaded, not yet ingested, no runs).
    data["ds_a"].record_count = 0
    db.forecast_runs.clear()
    db.anomaly_runs.clear()
    db.snapshots.clear()

    fake_llm = _FakeAdvisorLLMClient()
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    with pytest.raises(PowerWiseAPIError) as exc_info:
        generate_proactive_insight(
            db,  # type: ignore[arg-type]
            data["ctx"],
            AdvisorInsightRequest(
                insight_type="overview",
                context_refs={"dataset_id": data["ds_a"].id},
            ),
            settings=settings,
            llm_client=fake_llm,
        )
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "ADVISOR_DATA_UNAVAILABLE"
    assert fake_llm.calls == []


def test_overview_insight_includes_validation_summary_and_energy_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    db, data = _seed_world()
    data["ds_a"].validation_summary_json = {
        "status": "valid_with_warnings",
        "mappingComplete": True,
        "analysisReady": True,
        "validRecordCount": 8750,
        "invalidRecordCount": 10,
        "duplicateRowsSkipped": 3,
        "missingRequiredColumns": [],
        "issues": ["10 rows had invalid numeric demand values."],
    }

    # Simulate persisted EnergyRecord aggregation returned by live SQL query.
    monkeypatch.setattr(advisor_service, "Session", AdvisorFakeSession)
    monkeypatch.setattr(
        advisor_service,
        "_compute_dataset_energy_summary",
        lambda _db, _org_id, *, facility_id, dataset_id: (
            {
                "record_count": 8750,
                "total_energy_kwh": 912500.0,
                "avg_energy_kwh": 104.29,
                "avg_demand_kw": 98.4,
                "peak_demand_kw": 210.0,
                "total_energy_cost": 127750.0,
                "avg_tariff_rate": 0.14,
            },
            [],
        ),
    )

    fake_llm = _FakeAdvisorLLMClient(
        response={
            "title": "Dataset Analysis Summary",
            "plain_language_summary": "steel_hourly_2018.csv contains 8760 rows with 10 invalid rows flagged.",
            "verified_facts": ["Total energy consumption is 912,500 kWh with peak demand of 210 kW."],
            "recommendations": [
                {
                    "action": "Inspect the 210 kW spike and clean the 10 invalid rows.",
                    "rationale": "High deviation score of 3.4 detected by z-score engine.",
                    "basis": "anomaly_run",
                    "priority": "high",
                }
            ],
            "implications": {
                "energy": "Peak observed demand reached 210 kW.",
                "cost": "Industrial TOU peak rate is $0.22/kWh.",
                "production": "Review Roll Batch 101 before next peak window.",
            },
            "uncertainty_and_limitations": ["Verify sensor calibration for flagged rows."],
        }
    )
    settings = Settings(gemini_api_key=TEST_GEMINI_KEY)

    res = generate_proactive_insight(
        db,  # type: ignore[arg-type]
        data["ctx"],
        AdvisorInsightRequest(
            insight_type="overview",
            context_refs={"dataset_id": data["ds_a"].id},
        ),
        settings=settings,
        llm_client=fake_llm,
    )
    assert res.insight_type == "overview"
    prompt = fake_llm.calls[0]["prompt"]
    assert "steel_hourly_2018.csv" in prompt
    assert '"invalid_record_count": 10' in prompt
    assert '"duplicate_rows_skipped": 3' in prompt
    assert "10 rows had invalid numeric demand values." in prompt
    assert '"total_energy_kwh": 912500.0' in prompt
    assert '"avg_demand_kw": 98.4' in prompt
    assert '"peak_demand_kw": 210.0' in prompt
    assert '"total_energy_cost": 127750.0' in prompt
    assert "energy_records_summary" in res.data_sources_used
    assert "anomaly_run" in res.data_sources_used


def test_extract_interaction_text_supports_output_text_steps_outputs_and_text() -> None:
    from types import SimpleNamespace

    # 1. google-genai 2.x output_text property
    assert _extract_interaction_text(SimpleNamespace(output_text='{"answer":"from output_text"}')) == '{"answer":"from output_text"}'

    # 2. google-genai 2.x steps list with model_output
    stepped = SimpleNamespace(
        output_text=None,
        steps=[
            {"type": "thought", "content": [{"type": "text", "text": "internal"}]},
            {"type": "model_output", "content": [{"type": "text", "text": '{"answer":'}, {"type": "text", "text": '"from steps"}'}]},
        ],
    )
    assert _extract_interaction_text(stepped) == '{"answer":"from steps"}'

    # 3. Legacy outputs list
    legacy = SimpleNamespace(output_text=None, steps=None, outputs=[SimpleNamespace(text='{"answer":"from outputs"}')])
    assert _extract_interaction_text(legacy) == '{"answer":"from outputs"}'

    # 4. Direct text fallback
    direct = SimpleNamespace(output_text=None, steps=None, outputs=None, text='{"answer":"from text"}')
    assert _extract_interaction_text(direct) == '{"answer":"from text"}'

    # 5. Empty response raises 502
    with pytest.raises(PowerWiseAPIError) as exc_info:
        _extract_interaction_text(SimpleNamespace(output_text="", steps=[], outputs=[], text=""))
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "ADVISOR_UPSTREAM_ERROR"


def test_gemini_interactions_client_payload_and_error_classification(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types as py_types

    captured: dict[str, Any] = {}

    class _FakeHttpOptions:
        def __init__(self, *, timeout: int) -> None:
            self.timeout = timeout
            captured["http_timeout_ms"] = timeout

    class _FakeInteractions:
        def create(self, **kwargs: Any) -> Any:
            captured["create_kwargs"] = kwargs
            return py_types.SimpleNamespace(output_text='{"answer": "ok"}')

    class _FakeGenAIClient:
        def __init__(self, *, api_key: str, http_options: Any) -> None:
            captured["api_key"] = api_key
            captured["http_options"] = http_options
            self.interactions = _FakeInteractions()

    fake_genai_types = py_types.ModuleType("google.genai.types")
    fake_genai_types.HttpOptions = _FakeHttpOptions  # type: ignore[attr-defined]
    fake_genai = py_types.ModuleType("google.genai")
    fake_genai.Client = _FakeGenAIClient  # type: ignore[attr-defined]
    fake_genai.types = fake_genai_types  # type: ignore[attr-defined]
    fake_google = py_types.ModuleType("google")
    fake_google.genai = fake_genai  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", fake_genai_types)

    client = GeminiInteractionsClient(api_key=TEST_GEMINI_KEY, default_thinking_level="minimal")
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    parsed = client.generate_structured_json(
        model="gemini-helium",
        system_instruction="sys",
        prompt="Hi",
        response_schema=schema,
        timeout_seconds=45.0,
        max_output_tokens=4096,
    )
    assert parsed == {"answer": "ok"}
    kwargs = captured["create_kwargs"]
    assert kwargs["store"] is False
    assert kwargs["response_format"] == {"type": "text", "mime_type": "application/json", "schema": schema}
    assert kwargs["generation_config"] == {"thinking_level": "minimal", "max_output_tokens": 4096}
    assert captured["http_timeout_ms"] == 45000

    # Verify error classification never leaks secrets
    class _StatusErr(Exception):
        def __init__(self, code: int, msg: str) -> None:
            super().__init__(msg)
            self.code = code

    assert _classify_gemini_error(TimeoutError("deadline"), model="gemini-helium").code == "ADVISOR_TIMEOUT"
    auth_err = _classify_gemini_error(_StatusErr(401, f"API_KEY_INVALID {TEST_GEMINI_KEY}"), model="gemini-helium")
    assert auth_err.code == "ADVISOR_AUTH_ERROR"
    assert TEST_GEMINI_KEY not in auth_err.message
    assert _classify_gemini_error(_StatusErr(404, "NOT_FOUND"), model="gemini-helium").code == "ADVISOR_MODEL_NOT_FOUND"
    rate_err = _classify_gemini_error(_StatusErr(429, "RESOURCE_EXHAUSTED"), model="gemini-helium")
    assert rate_err.status_code == 429
    assert rate_err.code == "ADVISOR_RATE_LIMITED"
    assert _classify_gemini_error(_StatusErr(400, "INVALID_ARGUMENT"), model="gemini-helium").code == "ADVISOR_UPSTREAM_ERROR"

