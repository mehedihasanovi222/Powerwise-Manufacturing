"""Runtime loading, parity, and inference tests for PowerWise energy_forecast_v1.

Requires the real ML runtime stack from backend/requirements.txt:
- numpy>=2.0,<3.0 (model.joblib references numpy._core.multiarray)
- pandas>=2.2,<3.0
- scikit-learn==1.6.1
- joblib==1.6.0

By default, these tests skip cleanly when optional ML libraries are absent so
non-ML unit test runs still pass. Set RUN_ML_RUNTIME_TESTS=1 to fail fast instead
of skipping (recommended in CI and local Stage 5 verification).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
from typing import Any

import pytest

from app.ml.features import (
    FEATURE_COLUMNS,
    FeatureValidationError,
    build_forecast_features,
)
from app.ml.model_loader import (
    EnergyForecastModel,
    ModelChecksumMismatchError,
    ModelSchemaMismatchError,
)
from app.ml.predictor import EnergyForecaster

ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "app" / "ml" / "artifacts" / "energy_forecast_v1"
EXPECTED_SHA256 = "bd51cdc20632bb52bd0d9f73595a7826a4480bcdc6a3d4ba3fb4892e2aecc60c"


def _require_ml_runtime() -> tuple[Any, Any, Any, Any]:
    strict = os.getenv("RUN_ML_RUNTIME_TESTS", "").strip() in {"1", "true", "TRUE", "yes"}
    missing: list[str] = []
    modules: list[Any] = []
    for name in ("numpy", "pandas", "sklearn", "joblib"):
        try:
            modules.append(__import__(name))
        except ImportError:
            missing.append(name)
    if missing:
        msg = f"ML runtime packages not installed ({', '.join(missing)}). Install backend/requirements.txt."
        if strict:
            pytest.fail(msg)
        pytest.skip(msg)
    return modules[0], modules[1], modules[2], modules[3]


def _make_history_df(
    pd: Any,
    hours: int = 168,
    *,
    start: str = "2026-01-05T00:00:00+00:00",
    amplitude: float = 40.0,
) -> Any:
    timestamps = pd.date_range(start=start, periods=hours, freq="h", tz="UTC")
    values = [round(120.0 + amplitude * math.sin(2.0 * math.pi * i / 24.0) + (i % 7) * 3.5, 4) for i in range(hours)]
    return pd.DataFrame({"timestamp": timestamps, "Usage_kWh": values})


def _colab_reference_build_features(np: Any, pd: Any, history: Any) -> Any:
    """Inline copy of the original Colab PowerWise_Energy_Forecast_Backend_v1/features.py logic."""
    data = history[["timestamp", "Usage_kWh"]].copy()
    data["timestamp"] = pd.to_datetime(data["timestamp"], errors="coerce")
    data["Usage_kWh"] = pd.to_numeric(data["Usage_kWh"], errors="coerce")
    data = data.sort_values("timestamp").reset_index(drop=True)

    usage = data["Usage_kWh"]
    prediction_time = data["timestamp"].iloc[-1] + pd.Timedelta(hours=1)
    features: dict[str, Any] = {}
    features["is_weekend"] = int(prediction_time.dayofweek >= 5)

    for lag in [1, 2, 3, 6, 12, 24, 48, 168]:
        features[f"lag_{lag}"] = usage.iloc[-lag]

    for window in [3, 6, 12, 24, 168]:
        values = usage.iloc[-window:]
        features[f"rolling_mean_{window}"] = values.mean()
        features[f"rolling_std_{window}"] = values.std(ddof=1)

    hour = prediction_time.hour
    weekday = prediction_time.dayofweek
    month = prediction_time.month

    features["hour_sin"] = np.sin(2 * np.pi * hour / 24)
    features["hour_cos"] = np.cos(2 * np.pi * hour / 24)
    features["weekday_sin"] = np.sin(2 * np.pi * weekday / 7)
    features["weekday_cos"] = np.cos(2 * np.pi * weekday / 7)
    features["month_sin"] = np.sin(2 * np.pi * (month - 1) / 12)
    features["month_cos"] = np.cos(2 * np.pi * (month - 1) / 12)

    return pd.DataFrame([features], columns=FEATURE_COLUMNS)


def test_runtime_package_versions_match_training_contract() -> None:
    np, pd, sklearn, joblib = _require_ml_runtime()
    numpy_major = int(np.__version__.split(".", 1)[0])
    assert numpy_major >= 2, f"Expected numpy>=2.0 for numpy._core.multiarray compatibility, got {np.__version__}"
    assert sklearn.__version__ == "1.6.1", f"Expected scikit-learn==1.6.1, got {sklearn.__version__}"
    assert joblib.__version__ == "1.6.0", f"Expected joblib==1.6.0, got {joblib.__version__}"
    assert hasattr(pd, "DataFrame")


def test_real_model_loads_and_matches_exact_25_feature_contract() -> None:
    _require_ml_runtime()
    metadata = json.loads((ARTIFACT_DIR / "metadata.json").read_text(encoding="utf-8"))
    loader = EnergyForecastModel(ARTIFACT_DIR, allowed_base_dir=ARTIFACT_DIR.parent).load()

    assert loader.model is not None
    assert loader.verified_sha256 == EXPECTED_SHA256
    assert type(loader.model).__name__ == "HistGradientBoostingRegressor"
    assert getattr(loader.model, "n_features_in_", None) == 25
    assert [str(c) for c in list(loader.model.feature_names_in_)] == FEATURE_COLUMNS
    assert [str(c) for c in list(loader.model.feature_names_in_)] == metadata["features"]
    assert getattr(loader.model, "_sklearn_version", None) == "1.6.1"
    assert loader.runtime_versions["scikit_learn_version"] == "1.6.1"
    assert loader.runtime_versions["joblib_version"] == "1.6.0"


def test_feature_dataframe_matches_original_colab_implementation() -> None:
    np, pd, _, _ = _require_ml_runtime()
    history_df = _make_history_df(pd, hours=240, start="2026-07-01T06:00:00+00:00")

    backend_df = build_forecast_features(history_df)
    colab_df = _colab_reference_build_features(np, pd, history_df)

    assert list(backend_df.columns) == FEATURE_COLUMNS
    assert list(colab_df.columns) == FEATURE_COLUMNS
    assert backend_df.shape == (1, 25)
    for col in FEATURE_COLUMNS:
        assert float(backend_df[col].iloc[0]) == pytest.approx(
            float(colab_df[col].iloc[0]),
            rel=1e-12,
            abs=1e-12,
        ), f"Parity mismatch on feature '{col}'"


def test_real_model_inference_is_finite_non_negative_and_deterministic() -> None:
    _, pd, _, _ = _require_ml_runtime()
    forecaster = EnergyForecaster(ARTIFACT_DIR, allowed_base_dir=ARTIFACT_DIR.parent)

    history_df = _make_history_df(pd, hours=168)
    shuffled_df = history_df.sample(frac=1.0, random_state=42).reset_index(drop=True)

    pred_a = forecaster.predict_next_hour(history_df)
    pred_b = forecaster.predict_next_hour(shuffled_df)

    assert math.isfinite(pred_a.predicted_energy_kwh)
    assert pred_a.predicted_energy_kwh >= 0.0
    assert pred_a.predicted_energy_kwh == pytest.approx(pred_b.predicted_energy_kwh, abs=1e-12)
    assert pred_a.prediction_timestamp == datetime(2026, 1, 12, 0, 0, tzinfo=timezone.utc)
    assert pred_a.history_start_at == datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    assert pred_a.history_end_at == datetime(2026, 1, 11, 23, 0, tzinfo=timezone.utc)
    assert pred_a.history_record_count == 168
    assert pred_a.horizon_steps == 1
    assert pred_a.prediction_type == "one-step-ahead"
    assert pred_a.unit == "kWh"
    assert pred_a.frequency == "1 hour"
    assert pred_a.feature_count == 25
    assert pred_a.model_version == "1.0.0"
    assert pred_a.model_sha256 == EXPECTED_SHA256


def test_runtime_rejects_corrupted_artifact_and_invalid_dataframe_inputs(tmp_path: Path) -> None:
    _, pd, _, _ = _require_ml_runtime()
    metadata = json.loads((ARTIFACT_DIR / "metadata.json").read_text(encoding="utf-8"))
    real_bytes = (ARTIFACT_DIR / "model.joblib").read_bytes()

    # Single-byte flip in a copied artifact must fail checksum validation before unpickling.
    tampered = bytearray(real_bytes)
    tampered[-1] ^= 0x01
    bad_dir = tmp_path / "tampered"
    bad_dir.mkdir()
    (bad_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (bad_dir / "SHA256.txt").write_text(f"{EXPECTED_SHA256}  model.joblib\n", encoding="utf-8")
    (bad_dir / "model.joblib").write_bytes(bytes(tampered))
    with pytest.raises(ModelChecksumMismatchError):
        EnergyForecastModel(bad_dir, allowed_base_dir=tmp_path).load()

    # Duplicate columns in pandas DataFrame must raise FeatureValidationError cleanly.
    history_df = _make_history_df(pd, hours=168)
    dup_col_df = pd.concat([history_df, history_df[["Usage_kWh"]]], axis=1)
    with pytest.raises(FeatureValidationError) as exc_info:
        build_forecast_features(dup_col_df)
    assert exc_info.value.code == "INVALID_HISTORY_COLUMNS"

    # pandas.NaT timestamp must raise MISSING_HISTORY_VALUE cleanly.
    nat_df = history_df.copy()
    nat_df.loc[0, "timestamp"] = pd.NaT
    with pytest.raises(FeatureValidationError) as nat_exc:
        build_forecast_features(nat_df)
    assert nat_exc.value.code == "MISSING_HISTORY_VALUE"

    # Wrong feature order passed directly to EnergyForecastModel.predict() must raise ModelSchemaMismatchError.
    loader = EnergyForecastModel(ARTIFACT_DIR, allowed_base_dir=ARTIFACT_DIR.parent).load()
    valid_features = build_forecast_features(history_df)
    with pytest.raises(ModelSchemaMismatchError):
        loader.predict(valid_features[list(reversed(FEATURE_COLUMNS))])
