"""One-step-ahead hourly energy consumption predictor adapter for PowerWise backend."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.ml.features import (
    FEATURE_COLUMNS,
    build_forecast_feature_dict,
)
from app.ml.model_loader import (
    DEFAULT_MAX_ARTIFACT_SIZE_BYTES,
    EnergyForecastModel,
)


@dataclass(frozen=True)
class NextHourPrediction:
    """Validated one-step-ahead hourly forecast result produced by the v1 ML model."""

    prediction_timestamp: datetime
    predicted_energy_kwh: float
    unit: str
    frequency: str
    horizon_steps: int
    prediction_type: str
    feature_count: int
    model_name: str
    model_version: str
    algorithm_name: str
    model_sha256: str
    history_start_at: datetime
    history_end_at: datetime
    history_record_count: int
    training_metrics: dict[str, Any]
    runtime_versions: dict[str, str]


class EnergyForecaster:
    """High-level inference wrapper matching the packaged v1 Colab predictor contract."""

    def __init__(
        self,
        package_dir: str | Path,
        *,
        allowed_base_dir: str | Path | None = None,
        max_artifact_size_bytes: int = DEFAULT_MAX_ARTIFACT_SIZE_BYTES,
        model_loader: EnergyForecastModel | None = None,
    ) -> None:
        self.package_dir = Path(package_dir)
        self.model_loader = model_loader or EnergyForecastModel(
            package_dir,
            allowed_base_dir=allowed_base_dir,
            max_artifact_size_bytes=max_artifact_size_bytes,
        )

    def ensure_loaded(self) -> EnergyForecastModel:
        if self.model_loader.model is None:
            self.model_loader.load()
        return self.model_loader

    def predict_next_hour(self, history: Any) -> NextHourPrediction:
        """Validate continuous hourly history, build 25 ordered features, and predict next hour."""
        features_dict, prediction_ts, history_start, history_end, record_count = (
            build_forecast_feature_dict(history)
        )

        # Fail cleanly on missing/mismatched artifact or missing runtime packages.
        loader = self.ensure_loaded()

        try:
            import pandas as pd
        except ImportError as exc:
            from app.ml.model_loader import ModelDependencyMissingError

            raise ModelDependencyMissingError(
                "pandas is required to run energy forecasting inference. Install backend/requirements.txt."
            ) from exc

        features_df = pd.DataFrame([features_dict], columns=FEATURE_COLUMNS)
        prediction = loader.predict(features_df)
        metadata = loader.metadata or {}

        return NextHourPrediction(
            prediction_timestamp=prediction_ts,
            predicted_energy_kwh=prediction,
            unit=str(metadata.get("target_unit", "kWh")),
            frequency=str(metadata.get("prediction_frequency", "1 hour")),
            horizon_steps=int(metadata.get("forecast_horizon_steps", 1)),
            prediction_type=str(metadata.get("prediction_type", "one-step-ahead")),
            feature_count=len(FEATURE_COLUMNS),
            model_name=str(metadata.get("model_name", "Energy Consumption Forecasting Model")),
            model_version=str(metadata.get("model_version", "1.0.0")),
            algorithm_name=str(metadata.get("algorithm", "HistGradientBoostingRegressor")),
            model_sha256=str(loader.verified_sha256 or ""),
            history_start_at=history_start,
            history_end_at=history_end,
            history_record_count=record_count,
            training_metrics=dict(metadata.get("metrics") or {}),
            runtime_versions=dict(loader.runtime_versions or {}),
        )
