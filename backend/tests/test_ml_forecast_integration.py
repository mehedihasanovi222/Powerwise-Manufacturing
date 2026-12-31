"""Isolated unit and mocked-API tests for Stage 5 Phase 1 Energy Forecasting ML integration.

Tests feature ordering/math, strict history validation, checksum/path confinement,
RBAC, tenant isolation, cross-facility guards, one-step-ahead schema enforcement, and
atomic ForecastRun/ForecastPoint/AuditLog persistence without any live DB or fabricated
model artifacts.
"""

from __future__ import annotations

from collections.abc import Iterator
import copy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import pickletools
from typing import Any
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.ml.features import (
    FEATURE_COLUMNS,
    MIN_HISTORY_HOURS,
    FeatureValidationError,
    build_forecast_feature_dict,
    validate_and_normalize_history,
)
from app.ml.model_loader import (
    EnergyForecastModel,
    ModelArtifactError,
    ModelArtifactMissingError,
    ModelChecksumMismatchError,
    ModelLoadError,
    ModelSchemaMismatchError,
    _validate_loaded_estimator,
    resolve_confined_package_dir,
)
from app.ml.predictor import NextHourPrediction
from app.models.analytics import ForecastPoint, ForecastRun, MlModelRegistry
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
from app.services import forecast_inference_service

TEST_JWT_SECRET = "test_only_stage5_ml_forecast_key_0123456789abcdef0123456789abcd"
ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "app" / "ml" / "artifacts" / "energy_forecast_v1"


def _make_hourly_history(
    hours: int = 168,
    *,
    start: datetime | None = None,
    base_value: float = 50.0,
) -> list[dict[str, Any]]:
    origin = start or datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    return [
        {
            "timestamp": origin + timedelta(hours=i),
            "Usage_kWh": round(base_value + i * 0.5, 4),
        }
        for i in range(hours)
    ]


class _FakeForecaster:
    """Deterministic stub used ONLY to test service/API orchestration without model.joblib."""

    def __init__(self, predicted_kwh: float = 123.4567, *, error: Exception | None = None) -> None:
        self.predicted_kwh = predicted_kwh
        self.error = error
        self.received_rows: list[dict[str, Any]] | None = None

    def predict_next_hour(self, history: Any) -> NextHourPrediction:
        self.received_rows = list(history)
        if self.error is not None:
            raise self.error
        _, pred_ts, hist_start, hist_end, count = build_forecast_feature_dict(history)
        return NextHourPrediction(
            prediction_timestamp=pred_ts,
            predicted_energy_kwh=self.predicted_kwh,
            unit="kWh",
            frequency="1 hour",
            horizon_steps=1,
            prediction_type="one-step-ahead",
            feature_count=len(FEATURE_COLUMNS),
            model_name="Energy Consumption Forecasting Model",
            model_version="1.0.0",
            algorithm_name="HistGradientBoostingRegressor",
            model_sha256="bd51cdc20632bb52bd0d9f73595a7826a4480bcdc6a3d4ba3fb4892e2aecc60c",
            history_start_at=hist_start,
            history_end_at=hist_end,
            history_record_count=count,
            training_metrics={"test_mae_kwh": 21.75081875107878},
            runtime_versions={"scikit_learn_version": "1.6.1", "joblib_version": "1.6.0"},
        )


@dataclass
class _FakeResult:
    rows: list[Any] = field(default_factory=list)

    def all(self) -> list[Any]:
        return list(self.rows)

    def first(self) -> Any:
        return self.rows[0] if self.rows else None


class Stage5FakeSession:
    """In-memory Session double tailored to forecast inference endpoint tests."""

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
        self.audit_logs: list[AuditLog] = []
        self._pending: list[tuple[list[Any], Any]] = []
        self.commits: int = 0
        self.rollbacks: int = 0
        self.fail_on_commit: Exception | None = None

    def _table_map(self) -> dict[str, list[Any]]:
        return {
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
            "audit_logs": self.audit_logs,
        }

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        bucket = self._table_map().get(getattr(obj, "__tablename__", ""))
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
        self.commits += 1

    def rollback(self) -> None:
        while self._pending:
            bucket, obj = self._pending.pop()
            if obj in bucket:
                bucket.remove(obj)
        self.rollbacks += 1

    def _matches_clause(self, obj: Any, criterion: Any) -> bool:
        if criterion.__class__.__name__ == "BooleanClauseList":
            op_name = getattr(getattr(criterion, "operator", None), "__name__", "")
            clauses = list(getattr(criterion, "clauses", ()))
            if op_name == "or_":
                return any(self._matches_clause(obj, c) for c in clauses)
            return all(self._matches_clause(obj, c) for c in clauses)

        left = getattr(criterion, "left", None)
        right = getattr(criterion, "right", None)
        col_name = getattr(left, "key", None)
        crit_table = getattr(getattr(left, "table", None), "name", None)
        if not col_name or (crit_table and crit_table != getattr(obj, "__tablename__", None)):
            return True
        actual = getattr(obj, col_name, None)
        op_name = getattr(getattr(criterion, "operator", None), "__name__", "")
        if op_name == "is_":
            expected = getattr(right, "value", None)
            if right.__class__.__name__ == "Null":
                expected = None
            elif right.__class__.__name__ == "True_":
                expected = True
            elif right.__class__.__name__ == "False_":
                expected = False
            return actual is expected
        expected = getattr(right, "value", None)
        if op_name == "eq":
            return actual == expected
        if op_name == "ne":
            return actual != expected
        if op_name == "le":
            return actual is not None and expected is not None and actual <= expected
        if op_name == "ge":
            return actual is not None and expected is not None and actual >= expected
        return True

    def _run_select(self, stmt: Any) -> list[Any]:
        col_descs = getattr(stmt, "column_descriptions", [])
        raw_cols = list(getattr(stmt, "selected_columns", ()))
        criteria = tuple(getattr(stmt, "_where_criteria", ()))
        froms = [f.name for f in stmt.get_final_froms()]

        if len(col_descs) == 3 and "organization_memberships" in str(froms):
            matched: list[tuple[OrganizationMembership, Organization, Role]] = []
            for m in self.memberships:
                org = next((o for o in self.organizations if o.id == m.organization_id), None)
                role = next((r for r in self.roles if r.id == m.role_id), None)
                if org is None or role is None:
                    continue
                if (
                    all(self._matches_clause(m, c) for c in criteria)
                    and all(self._matches_clause(org, c) for c in criteria)
                    and all(self._matches_clause(role, c) for c in criteria)
                ):
                    matched.append((m, org, role))
            return matched

        if raw_cols and raw_cols[0].table.name == "permissions" and "role_permissions" in str(froms):
            rp_rows = [rp for rp in self.role_permissions if all(self._matches_clause(rp, c) for c in criteria)]
            perm_ids = {rp.permission_id for rp in rp_rows}
            return [p.code for p in self.permissions if p.id in perm_ids]

        if col_descs and col_descs[0].get("entity") is not None:
            table_name = col_descs[0]["entity"].__tablename__
            rows = [r for r in self._table_map().get(table_name, []) if all(self._matches_clause(r, c) for c in criteria)]
            limit = getattr(stmt, "_limit", None)
            if table_name == "energy_records":
                rows = sorted(rows, key=lambda r: (r.recorded_at, r.row_index), reverse=True)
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


def _seed_hourly_records(
    db: Stage5FakeSession,
    *,
    organization_id: str,
    facility_id: str,
    dataset_id: str,
    equipment_id: str | None = None,
    count: int = 168,
    start: datetime | None = None,
) -> None:
    origin = start or datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    for i in range(count):
        db.add(
            EnergyRecord(
                organization_id=organization_id,
                facility_id=facility_id,
                dataset_id=dataset_id,
                equipment_id=equipment_id,
                row_index=i,
                recorded_at=origin + timedelta(hours=i),
                energy_kwh=Decimal(f"{(50.0 + i * 0.5):.4f}"),
                data_origin="observed_upload",
                energy_cost_origin="missing",
            )
        )


def test_feature_order_matches_packaged_metadata() -> None:
    metadata = json.loads((ARTIFACT_DIR / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["features"] == FEATURE_COLUMNS
    assert metadata["feature_count"] == 25
    assert metadata["prediction_type"] == "one-step-ahead"
    assert metadata["forecast_horizon_steps"] == 1
    assert metadata["prediction_frequency"] == "1 hour"
    checksum_hash = (ARTIFACT_DIR / "SHA256.txt").read_text(encoding="utf-8").strip().split()[0]
    assert checksum_hash == metadata["artifact"]["sha256"]


def test_feature_math_exact_values() -> None:
    # Unsorted input must be sorted chronologically before computing lags/rolling stats.
    rows = list(reversed(_make_hourly_history(168)))
    features, pred_ts, hist_start, hist_end, count = build_forecast_feature_dict(rows)

    assert list(features.keys()) == FEATURE_COLUMNS
    assert count == 168
    assert hist_start == datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    assert hist_end == datetime(2026, 1, 11, 23, 0, tzinfo=timezone.utc)
    assert pred_ts == datetime(2026, 1, 12, 0, 0, tzinfo=timezone.utc)  # Monday
    assert features["is_weekend"] == 0
    assert features["lag_1"] == pytest.approx(50.0 + 167 * 0.5)
    assert features["lag_168"] == pytest.approx(50.0)
    assert features["rolling_mean_3"] == pytest.approx((50 + 165 * 0.5 + 50 + 166 * 0.5 + 50 + 167 * 0.5) / 3)
    assert features["rolling_std_3"] == pytest.approx(0.5)
    assert features["hour_sin"] == pytest.approx(0.0)
    assert features["hour_cos"] == pytest.approx(1.0)
    assert features["weekday_sin"] == pytest.approx(0.0)
    assert features["weekday_cos"] == pytest.approx(1.0)
    assert features["month_sin"] == pytest.approx(0.0)
    assert features["month_cos"] == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("mutator", "expected_code"),
    [
        (lambda rows: rows[:-1], "INSUFFICIENT_HISTORY"),
        (lambda rows: [{**rows[0], "Usage_kWh": None}, *rows[1:]], "MISSING_HISTORY_VALUE"),
        (lambda rows: [{**rows[0], "Usage_kWh": math.inf}, *rows[1:]], "MISSING_HISTORY_VALUE"),
        (lambda rows: [{**rows[0], "Usage_kWh": -1.0}, *rows[1:]], "NEGATIVE_ENERGY_READING"),
        (lambda rows: [*rows[:-1], rows[-2]], "DUPLICATE_TIMESTAMPS"),
        (lambda rows: [*rows[:-1], {**rows[-1], "timestamp": rows[-1]["timestamp"] + timedelta(hours=1)}], "NON_CONTINUOUS_HOURLY_HISTORY"),
        (lambda rows: [{**rows[0], "Usage_kWh": float("nan")}, *rows[1:]], "MISSING_HISTORY_VALUE"),
        (lambda rows: [{**rows[0], "Usage_kWh": -math.inf}, *rows[1:]], "MISSING_HISTORY_VALUE"),
        (lambda rows: [{**rows[0], "Usage_kWh": True}, *rows[1:]], "MISSING_HISTORY_VALUE"),
        (lambda rows: [{**rows[0], "Usage_kWh": 10**400}, *rows[1:]], "MISSING_HISTORY_VALUE"),
        (lambda rows: [{**rows[0], "timestamp": None}, *rows[1:]], "MISSING_HISTORY_VALUE"),
    ],
)
def test_history_validation_rejects_bad_inputs(mutator: Any, expected_code: str) -> None:
    rows = mutator(_make_hourly_history(MIN_HISTORY_HOURS))
    with pytest.raises(FeatureValidationError) as exc_info:
        validate_and_normalize_history(rows)
    assert exc_info.value.code == expected_code


def test_feature_math_timezone_normalization_and_year_rollover() -> None:
    # 2026-12-25 02:00+02:00 == 2026-12-25 00:00Z; +167h = 2026-12-31 23:00Z -> pred = 2027-01-01 00:00Z (Fri)
    tz_plus2 = timezone(timedelta(hours=2))
    rows = [
        {
            "timestamp": datetime(2026, 12, 25, 2, 0, tzinfo=tz_plus2) + timedelta(hours=i),
            "Usage_kWh": float(100 + i),
        }
        for i in range(168)
    ]
    features, pred_ts, hist_start, hist_end, count = build_forecast_feature_dict(rows)
    assert count == 168
    assert hist_start == datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)
    assert hist_end == datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)
    assert pred_ts == datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)
    assert features["is_weekend"] == 0  # Friday
    assert features["weekday_sin"] == pytest.approx(math.sin(2.0 * math.pi * 4 / 7.0))
    assert features["weekday_cos"] == pytest.approx(math.cos(2.0 * math.pi * 4 / 7.0))
    assert features["month_sin"] == pytest.approx(0.0)
    assert features["month_cos"] == pytest.approx(1.0)
    assert features["hour_sin"] == pytest.approx(0.0)
    assert features["hour_cos"] == pytest.approx(1.0)
    # Check ddof=1 sample std for arithmetic sequence 0..n-1: sqrt(n*(n+1)/12)
    assert features["rolling_std_168"] == pytest.approx(math.sqrt(168 * 169 / 12))
    assert features["rolling_std_24"] == pytest.approx(math.sqrt(24 * 25 / 12))


def test_real_model_artifact_binary_contract_via_pickletools() -> None:
    model_path = ARTIFACT_DIR / "model.joblib"
    metadata = json.loads((ARTIFACT_DIR / "metadata.json").read_text(encoding="utf-8"))
    checksum_hash = (ARTIFACT_DIR / "SHA256.txt").read_text(encoding="utf-8").strip().split()[0]

    assert model_path.is_file()
    raw = model_path.read_bytes()
    assert len(raw) == 589216
    assert hashlib.sha256(raw).hexdigest() == metadata["artifact"]["sha256"] == checksum_hash

    ops = list(pickletools.genops(raw))
    start_idx = next(i for i, (op, arg, _) in enumerate(ops) if op.name == "SHORT_BINUNICODE" and arg == "is_weekend")
    extracted_features: list[str] = []
    for op, arg, _ in ops[start_idx:]:
        if op.name == "SHORT_BINUNICODE":
            extracted_features.append(arg)
        elif op.name == "STOP":
            break

    assert extracted_features == FEATURE_COLUMNS == metadata["features"]
    assert b"n_features_in_\x94K\x19" in raw  # 0x19 == 25
    assert b"_sklearn_version\x94\x8c\x051.6.1\x94" in raw
    assert b"numpy._core" in raw


def test_loader_rejects_missing_artifact_checksum_mismatch_and_path_escape(tmp_path: Path) -> None:
    metadata = json.loads((ARTIFACT_DIR / "metadata.json").read_text(encoding="utf-8"))
    base = tmp_path / "models"
    outside = tmp_path / "outside"
    base.mkdir()
    outside.mkdir()

    # Missing model.joblib inside an isolated temp directory raises ModelArtifactMissingError
    missing_pkg = base / "missing_model"
    missing_pkg.mkdir()
    (missing_pkg / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (missing_pkg / "SHA256.txt").write_text(f"{metadata['artifact']['sha256']}  model.joblib\n", encoding="utf-8")
    with pytest.raises(ModelArtifactMissingError):
        EnergyForecastModel(missing_pkg, allowed_base_dir=base).load()

    # Path escape outside allowed_base_dir is blocked
    with pytest.raises(ModelArtifactError):
        resolve_confined_package_dir(outside, allowed_base_dir=base)

    # Symlink artifact file is rejected
    symlink_pkg = base / "symlink_pkg"
    symlink_pkg.mkdir()
    (symlink_pkg / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (symlink_pkg / "SHA256.txt").write_text(f"{metadata['artifact']['sha256']}  model.joblib\n", encoding="utf-8")
    target = outside / "model.joblib"
    target.write_bytes(b"outside")
    try:
        (symlink_pkg / "model.joblib").symlink_to(target)
        with pytest.raises(ModelArtifactError) as exc_info:
            EnergyForecastModel(symlink_pkg, allowed_base_dir=base).load()
        assert exc_info.value.code == "MODEL_PATH_INVALID"
    except OSError:
        pass  # Windows without symlink privilege

    # Checksum mismatch raises ModelChecksumMismatchError before joblib.load runs
    pkg = base / "bad_checksum"
    pkg.mkdir()
    (pkg / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (pkg / "SHA256.txt").write_text(f"{metadata['artifact']['sha256']}  model.joblib\n", encoding="utf-8")
    (pkg / "model.joblib").write_bytes(b"corrupted-bytes-not-matching-sha256")
    with pytest.raises(ModelChecksumMismatchError):
        EnergyForecastModel(pkg, allowed_base_dir=base).load()

    # SHA256.txt pointing at a wrong filename or multiple lines is rejected
    wrong_name_pkg = base / "wrong_sha_name"
    wrong_name_pkg.mkdir()
    (wrong_name_pkg / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (wrong_name_pkg / "SHA256.txt").write_text(f"{metadata['artifact']['sha256']}  other.joblib\n", encoding="utf-8")
    (wrong_name_pkg / "model.joblib").write_bytes(b"placeholder")
    with pytest.raises(ModelChecksumMismatchError):
        EnergyForecastModel(wrong_name_pkg, allowed_base_dir=base).load()

    multi_line_pkg = base / "multi_sha_line"
    multi_line_pkg.mkdir()
    (multi_line_pkg / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (multi_line_pkg / "SHA256.txt").write_text(
        f"{metadata['artifact']['sha256']}  model.joblib\n{metadata['artifact']['sha256']}  model.joblib\n",
        encoding="utf-8",
    )
    (multi_line_pkg / "model.joblib").write_bytes(b"placeholder")
    with pytest.raises(ModelChecksumMismatchError):
        EnergyForecastModel(multi_line_pkg, allowed_base_dir=base).load()

    # Oversized model artifact is rejected before hashing/loading
    oversized_pkg = base / "oversized"
    oversized_pkg.mkdir()
    (oversized_pkg / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (oversized_pkg / "SHA256.txt").write_text(f"{metadata['artifact']['sha256']}  model.joblib\n", encoding="utf-8")
    (oversized_pkg / "model.joblib").write_bytes(b"x" * 128)
    with pytest.raises(ModelArtifactError) as size_exc:
        EnergyForecastModel(oversized_pkg, allowed_base_dir=base, max_artifact_size_bytes=64).load()
    assert size_exc.value.code == "MODEL_ARTIFACT_INVALID"

    # Schema mismatch in metadata.json raises ModelSchemaMismatchError
    bad_meta_pkg = base / "bad_meta"
    bad_meta_pkg.mkdir()
    bad_metadata = copy.deepcopy(metadata)
    bad_metadata["features"] = list(reversed(metadata["features"]))
    (bad_meta_pkg / "metadata.json").write_text(json.dumps(bad_metadata), encoding="utf-8")
    (bad_meta_pkg / "SHA256.txt").write_text(f"{metadata['artifact']['sha256']}  model.joblib\n", encoding="utf-8")
    (bad_meta_pkg / "model.joblib").write_bytes(b"placeholder")
    with pytest.raises(ModelSchemaMismatchError):
        EnergyForecastModel(bad_meta_pkg, allowed_base_dir=base).load()

    # Wrong task/target in metadata.json raises ModelSchemaMismatchError
    bad_target_pkg = base / "bad_target"
    bad_target_pkg.mkdir()
    bad_target = copy.deepcopy(metadata)
    bad_target["target"] = "Other_kWh"
    (bad_target_pkg / "metadata.json").write_text(json.dumps(bad_target), encoding="utf-8")
    (bad_target_pkg / "SHA256.txt").write_text(f"{metadata['artifact']['sha256']}  model.joblib\n", encoding="utf-8")
    (bad_target_pkg / "model.joblib").write_bytes(b"placeholder")
    with pytest.raises(ModelSchemaMismatchError):
        EnergyForecastModel(bad_target_pkg, allowed_base_dir=base).load()


def test_estimator_validator_and_predict_guards(tmp_path: Path) -> None:
    class _GoodEst:
        n_features_in_ = 25
        feature_names_in_ = list(FEATURE_COLUMNS)

        def predict(self, _x: Any) -> list[float]:
            return [-3.5]

    class _BadOrderEst:
        n_features_in_ = 25
        feature_names_in_ = list(reversed(FEATURE_COLUMNS))

        def predict(self, _x: Any) -> list[float]:
            return [1.0]

    class _NaNEst:
        n_features_in_ = 25
        feature_names_in_ = list(FEATURE_COLUMNS)

        def predict(self, _x: Any) -> list[float]:
            return [float("nan")]

    _validate_loaded_estimator(_GoodEst())
    with pytest.raises(ModelSchemaMismatchError):
        _validate_loaded_estimator(_BadOrderEst())

    class _MiniSeries:
        def __init__(self, values: list[Any]) -> None:
            self._values = values

        def tolist(self) -> list[Any]:
            return list(self._values)

    class _MiniDF:
        def __init__(self, cols: list[str], rows: list[list[Any]]) -> None:
            self.columns = cols
            self._rows = rows

        def __len__(self) -> int:
            return len(self._rows)

        @property
        def iloc(self) -> list[_MiniSeries]:
            return [_MiniSeries(r) for r in self._rows]

    valid_row = [1.0] * len(FEATURE_COLUMNS)
    loader = EnergyForecastModel(tmp_path)
    loader.model = _GoodEst()
    assert loader.predict(_MiniDF(FEATURE_COLUMNS, [valid_row])) == 0.0  # clamped to non-negative

    loader.model = _NaNEst()
    with pytest.raises(ModelLoadError):
        loader.predict(_MiniDF(FEATURE_COLUMNS, [valid_row]))

    loader.model = _GoodEst()
    with pytest.raises(ModelSchemaMismatchError):
        loader.predict(_MiniDF(list(reversed(FEATURE_COLUMNS)), [valid_row]))
    with pytest.raises(ModelSchemaMismatchError):
        loader.predict(_MiniDF(FEATURE_COLUMNS, [valid_row, valid_row]))
    with pytest.raises(ModelSchemaMismatchError):
        loader.predict(_MiniDF(FEATURE_COLUMNS, [[float("nan"), *valid_row[1:]]]))


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv("APP_ENV", "testing")
    monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
    get_settings.cache_clear()

    db = Stage5FakeSession()
    mgr_role = Role(code="operations_manager", name="Operations Manager", scope="organization", is_system=True)
    viewer_role = Role(code="readonly_viewer", name="Readonly Viewer", scope="organization", is_system=False)
    db.add(mgr_role)
    db.add(viewer_role)
    for code, domain, desc in OPERATIONS_MANAGER_PERMISSION_CATALOG:
        perm = Permission(code=code, domain=domain, description=desc)
        db.add(perm)
        db.add(RolePermission(role_id=mgr_role.id, permission_id=perm.id))
        if code.endswith(":read"):
            db.add(RolePermission(role_id=viewer_role.id, permission_id=perm.id))

    org_a = Organization(name="Apex Mfg", slug="apex-mfg", is_active=True)
    org_b = Organization(name="Boreal Steel", slug="boreal-steel", is_active=True)
    db.add(org_a)
    db.add(org_b)

    fac_a1 = Facility(organization_id=org_a.id, name="Plant A1", code="A1", is_active=True)
    fac_a2 = Facility(organization_id=org_a.id, name="Plant A2", code="A2", is_active=True)
    fac_b1 = Facility(organization_id=org_b.id, name="Plant B1", code="B1", is_active=True)
    for fac in (fac_a1, fac_a2, fac_b1):
        db.add(fac)

    eq_a1 = Equipment(organization_id=org_a.id, facility_id=fac_a1.id, name="Press A1")
    eq_a2 = Equipment(organization_id=org_a.id, facility_id=fac_a2.id, name="Press A2")
    db.add(eq_a1)
    db.add(eq_a2)

    ds_a1 = Dataset(organization_id=org_a.id, facility_id=fac_a1.id, name="Hourly A1", source_filename="a1.csv", category="energy", review_status="ready_for_analysis")
    ds_a2 = Dataset(organization_id=org_a.id, facility_id=fac_a2.id, name="Hourly A2", source_filename="a2.csv", category="energy", review_status="ready_for_analysis")
    ds_b1 = Dataset(organization_id=org_b.id, facility_id=fac_b1.id, name="Hourly B1", source_filename="b1.csv", category="energy", review_status="ready_for_analysis")
    for ds in (ds_a1, ds_a2, ds_b1):
        db.add(ds)

    _seed_hourly_records(db, organization_id=org_a.id, facility_id=fac_a1.id, dataset_id=ds_a1.id, count=168)

    model_entry = MlModelRegistry(
        organization_id=None,
        model_key="powerwise_energy_forecast_v1",
        version="1.0.0",
        task_type="demand_forecast",
        algorithm_name="HistGradientBoostingRegressor",
        status="active",
        training_dataset_ref="uci:851",
    )
    db.add(model_entry)

    alice = User(email="alice@apex.example", full_name="Alice", password_hash=hash_password("ValidPass123!"), is_active=True, is_verified=True)
    bob = User(email="bob@apex.example", full_name="Bob", password_hash=hash_password("ValidPass123!"), is_active=True, is_verified=True)
    carol = User(email="carol@boreal.example", full_name="Carol", password_hash=hash_password("ValidPass123!"), is_active=True, is_verified=True)
    for user in (alice, bob, carol):
        db.add(user)

    db.add(OrganizationMembership(organization_id=org_a.id, user_id=alice.id, role_id=mgr_role.id, status="active", is_default=True))
    db.add(OrganizationMembership(organization_id=org_a.id, user_id=bob.id, role_id=viewer_role.id, status="active", is_default=True))
    db.add(OrganizationMembership(organization_id=org_b.id, user_id=carol.id, role_id=mgr_role.id, status="active", is_default=True))
    db.commit()

    app = create_app()

    def _override_db() -> Iterator[Stage5FakeSession]:
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {
            "client": client,
            "db": db,
            "org_a": org_a,
            "org_b": org_b,
            "fac_a1": fac_a1,
            "fac_a2": fac_a2,
            "eq_a1": eq_a1,
            "eq_a2": eq_a2,
            "ds_a1": ds_a1,
            "ds_a2": ds_a2,
            "ds_b1": ds_b1,
            "model_entry": model_entry,
            "alice": alice,
            "bob": bob,
            "carol": carol,
        }
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def _hdr(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def test_predict_endpoint_persists_one_step_forecast_and_enforces_security(
    env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client: TestClient = env["client"]
    db: Stage5FakeSession = env["db"]
    org_a = env["org_a"]
    fac_a1, fac_a2 = env["fac_a1"], env["fac_a2"]
    ds_a1, ds_a2, ds_b1 = env["ds_a1"], env["ds_a2"], env["ds_b1"]
    url = f"/api/v1/organizations/{org_a.id}/forecasts/predict-next-hour"

    stub = _FakeForecaster(predicted_kwh=142.5)
    monkeypatch.setattr(forecast_inference_service, "get_energy_forecaster", lambda: stub)

    # Unauthenticated -> 401; readonly viewer -> 403; cross-tenant -> 403
    assert client.post(url, json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id}).status_code == 401
    assert client.post(url, headers=_hdr(env["bob"]), json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id}).status_code == 403
    assert client.post(url, headers=_hdr(env["carol"]), json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id}).status_code == 403

    # Multi-hour / non-hourly rejected explicitly
    assert client.post(url, headers=_hdr(env["alice"]), json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "horizon_steps": 24}).status_code == 422
    assert client.post(url, headers=_hdr(env["alice"]), json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "interval_granularity": "daily"}).status_code == 422

    # Cross-facility / cross-tenant resource references rejected
    assert client.post(url, headers=_hdr(env["alice"]), json={"facility_id": fac_a1.id, "dataset_id": ds_a2.id}).status_code == 400
    assert client.post(url, headers=_hdr(env["alice"]), json={"facility_id": fac_a1.id, "dataset_id": ds_b1.id}).status_code == 404
    assert client.post(url, headers=_hdr(env["alice"]), json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "equipment_id": env["eq_a2"].id}).status_code == 400

    # Valid one-step-ahead request persists ForecastRun + ForecastPoint + AuditLogs
    resp = client.post(
        url,
        headers=_hdr(env["alice"]),
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "peak_risk_threshold_kw": "120.0000"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["prediction_type"] == "one-step-ahead"
    assert body["forecast_horizon_steps"] == 1
    assert body["interval_granularity"] == "hourly"
    assert body["feature_count"] == 25
    assert body["is_peak_risk"] is True
    assert body["peak_risk_level"] == "high"
    assert body["persisted"] is True
    assert body["model_registry_id"] == env["model_entry"].id
    assert len(db.forecast_runs) == 1
    assert db.forecast_runs[0].result_origin == "ml_model"
    assert len(db.forecast_points) == 1
    assert db.forecast_points[0].step_index == 0
    assert {a.action for a in db.audit_logs} >= {"forecast_run.created", "forecast_points.persisted"}

    # persist=False does not write new DB rows
    runs_before = len(db.forecast_runs)
    dry_resp = client.post(
        url,
        headers=_hdr(env["alice"]),
        json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id, "persist": False},
    )
    assert dry_resp.status_code == 200
    assert dry_resp.json()["persisted"] is False
    assert dry_resp.json()["forecast_run_id"] is None
    assert len(db.forecast_runs) == runs_before

    # Commit failure rolls back cleanly
    db.fail_on_commit = RuntimeError("simulated db failure")
    rollbacks_before = db.rollbacks
    runs_before = len(db.forecast_runs)
    with pytest.raises(RuntimeError):
        client.post(url, headers=_hdr(env["alice"]), json={"facility_id": fac_a1.id, "dataset_id": ds_a1.id})
    assert db.rollbacks == rollbacks_before + 1
    assert len(db.forecast_runs) == runs_before


def test_predict_endpoint_surfaces_missing_artifact_as_503(
    env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client: TestClient = env["client"]
    org_a = env["org_a"]
    url = f"/api/v1/organizations/{org_a.id}/forecasts/predict-next-hour"
    monkeypatch.setattr(
        forecast_inference_service,
        "get_energy_forecaster",
        lambda: _FakeForecaster(error=ModelArtifactMissingError("Missing artifact: model.joblib")),
    )
    resp = client.post(url, headers=_hdr(env["alice"]), json={"facility_id": env["fac_a1"].id, "dataset_id": env["ds_a1"].id})
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "MODEL_ARTIFACT_MISSING"
