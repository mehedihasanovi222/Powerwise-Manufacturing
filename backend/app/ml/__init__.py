"""PowerWise Stage 5 ML inference package (trusted, server-controlled artifacts only)."""

from app.ml.features import (
    FEATURE_COLUMNS,
    LAG_HOURS,
    MIN_HISTORY_HOURS,
    ROLLING_WINDOWS,
    FeatureValidationError,
    build_forecast_feature_dict,
    build_forecast_features,
    validate_and_normalize_history,
)
from app.ml.model_loader import (
    EnergyForecastModel,
    ModelArtifactError,
    ModelArtifactMissingError,
    ModelChecksumMismatchError,
    ModelDependencyMissingError,
    ModelLoadError,
    ModelSchemaMismatchError,
)
from app.ml.predictor import EnergyForecaster, NextHourPrediction

__all__ = [
    "FEATURE_COLUMNS",
    "LAG_HOURS",
    "MIN_HISTORY_HOURS",
    "ROLLING_WINDOWS",
    "EnergyForecastModel",
    "EnergyForecaster",
    "FeatureValidationError",
    "ModelArtifactError",
    "ModelArtifactMissingError",
    "ModelChecksumMismatchError",
    "ModelDependencyMissingError",
    "ModelLoadError",
    "ModelSchemaMismatchError",
    "NextHourPrediction",
    "build_forecast_feature_dict",
    "build_forecast_features",
    "validate_and_normalize_history",
]
