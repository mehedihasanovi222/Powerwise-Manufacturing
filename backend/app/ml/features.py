"""Feature engineering and strict history validation for PowerWise energy forecasting v1.

Preserves the exact 25-feature order and calculations used during model training in
Google Colab (`PowerWise_Energy_Forecast_Backend_v1/features.py`), while adding:
- timezone-aware UTC normalization,
- finite-number checks (rejecting NaN, inf, and -inf),
- duplicate timestamp, negative reading, minimum-history, and continuous-hourly checks,
- a pure-stdlib core validator/builder so unit tests can verify exact math even when
  optional ML runtime libraries are not installed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
from typing import Any

FEATURE_COLUMNS: list[str] = [
    "is_weekend",
    "lag_1",
    "lag_2",
    "lag_3",
    "lag_6",
    "lag_12",
    "lag_24",
    "lag_48",
    "lag_168",
    "rolling_mean_3",
    "rolling_std_3",
    "rolling_mean_6",
    "rolling_std_6",
    "rolling_mean_12",
    "rolling_std_12",
    "rolling_mean_24",
    "rolling_std_24",
    "rolling_mean_168",
    "rolling_std_168",
    "hour_sin",
    "hour_cos",
    "weekday_sin",
    "weekday_cos",
    "month_sin",
    "month_cos",
]

LAG_HOURS: tuple[int, ...] = (1, 2, 3, 6, 12, 24, 48, 168)
ROLLING_WINDOWS: tuple[int, ...] = (3, 6, 12, 24, 168)
MIN_HISTORY_HOURS: int = 168
REQUIRED_HISTORY_COLUMNS: tuple[str, str] = ("timestamp", "Usage_kWh")


class FeatureValidationError(ValueError):
    """Structured validation error raised when input history cannot produce valid features."""

    def __init__(self, message: str, *, code: str = "INVALID_FORECAST_HISTORY") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parse_utc_timestamp(value: Any) -> datetime:
    """Parse a timestamp value into a timezone-aware UTC datetime."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        raise FeatureValidationError(
            "Invalid or missing timestamp in energy history.",
            code="MISSING_HISTORY_VALUE",
        )
    if type(value).__name__ in ("NaTType", "NAType"):
        raise FeatureValidationError(
            "Invalid or missing timestamp in energy history.",
            code="MISSING_HISTORY_VALUE",
        )
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise FeatureValidationError(
                "Invalid or missing timestamp in energy history.",
                code="MISSING_HISTORY_VALUE",
            )
        if raw.endswith("Z"):
            raw = f"{raw[:-1]}+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise FeatureValidationError(
                "Invalid timestamp format in energy history.",
                code="INVALID_HISTORY_TIMESTAMP",
            ) from exc
    else:
        # Handles pandas.Timestamp or datetime-like objects exposing to_pydatetime()
        to_pydatetime = getattr(value, "to_pydatetime", None)
        if callable(to_pydatetime):
            converted = to_pydatetime()
            if isinstance(converted, datetime):
                dt = converted
            else:
                raise FeatureValidationError(
                    "Invalid timestamp object in energy history.",
                    code="INVALID_HISTORY_TIMESTAMP",
                )
        else:
            raise FeatureValidationError(
                "Invalid timestamp type in energy history.",
                code="INVALID_HISTORY_TIMESTAMP",
            )

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_usage_kwh(value: Any) -> float:
    """Parse an energy reading to a finite float, rejecting None/NaN/Inf/booleans."""
    if value is None or isinstance(value, bool):
        raise FeatureValidationError(
            "Invalid or missing energy consumption reading in history.",
            code="MISSING_HISTORY_VALUE",
        )
    try:
        if isinstance(value, (int, float, Decimal)):
            numeric = float(value)
        elif isinstance(value, str):
            raw = value.strip()
            if not raw:
                raise FeatureValidationError(
                    "Invalid or missing energy consumption reading in history.",
                    code="MISSING_HISTORY_VALUE",
                )
            numeric = float(raw)
        else:
            numeric = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FeatureValidationError(
            "Invalid or non-numeric energy consumption reading detected in history.",
            code="MISSING_HISTORY_VALUE",
        ) from exc

    if not math.isfinite(numeric):
        raise FeatureValidationError(
            "Missing or non-finite energy consumption reading detected in history.",
            code="MISSING_HISTORY_VALUE",
        )
    if numeric < 0.0:
        raise FeatureValidationError(
            "Negative energy usage detected in history.",
            code="NEGATIVE_ENERGY_READING",
        )
    return numeric


def _extract_rows(history: Any) -> list[tuple[Any, Any]]:
    """Extract (timestamp, Usage_kWh) pairs from a pandas DataFrame or sequence of mappings."""
    if hasattr(history, "columns") and hasattr(history, "iterrows"):
        col_list = list(history.columns)
        for required_col in REQUIRED_HISTORY_COLUMNS:
            if col_list.count(required_col) > 1:
                raise FeatureValidationError(
                    f"Duplicate required column '{required_col}' detected in energy history.",
                    code="INVALID_HISTORY_COLUMNS",
                )
        columns = set(col_list)
        if not set(REQUIRED_HISTORY_COLUMNS).issubset(columns):
            raise FeatureValidationError(
                "Required columns: timestamp, Usage_kWh",
                code="MISSING_REQUIRED_COLUMNS",
            )
        ts_series = history["timestamp"]
        val_series = history["Usage_kWh"]
        if getattr(ts_series, "ndim", 1) != 1 or getattr(val_series, "ndim", 1) != 1:
            raise FeatureValidationError(
                "Required columns must each map to a single 1-D series.",
                code="INVALID_HISTORY_COLUMNS",
            )
        ts_col = ts_series.tolist()
        val_col = val_series.tolist()
        return list(zip(ts_col, val_col, strict=True))

    if isinstance(history, Sequence) and not isinstance(history, (str, bytes)):
        rows: list[tuple[Any, Any]] = []
        for item in history:
            if not isinstance(item, Mapping):
                raise FeatureValidationError(
                    "Each history row must provide 'timestamp' and 'Usage_kWh' keys.",
                    code="MISSING_REQUIRED_COLUMNS",
                )
            if "timestamp" not in item or "Usage_kWh" not in item:
                raise FeatureValidationError(
                    "Required columns: timestamp, Usage_kWh",
                    code="MISSING_REQUIRED_COLUMNS",
                )
            rows.append((item["timestamp"], item["Usage_kWh"]))
        return rows

    if isinstance(history, Iterable) and not isinstance(history, (str, bytes)):
        return _extract_rows(list(history))

    raise FeatureValidationError(
        "Required columns: timestamp, Usage_kWh",
        code="MISSING_REQUIRED_COLUMNS",
    )


def validate_and_normalize_history(history: Any) -> list[tuple[datetime, float]]:
    """Validate and sort historical hourly observations into UTC (timestamp, usage_kwh) tuples."""
    raw_rows = _extract_rows(history)
    if not raw_rows:
        raise FeatureValidationError(
            f"At least {MIN_HISTORY_HOURS} continuous hourly records are required.",
            code="INSUFFICIENT_HISTORY",
        )

    normalized: list[tuple[datetime, float]] = [
        (_parse_utc_timestamp(ts), _parse_usage_kwh(val))
        for ts, val in raw_rows
    ]
    normalized.sort(key=lambda pair: pair[0])

    for idx in range(1, len(normalized)):
        if normalized[idx][0] == normalized[idx - 1][0]:
            raise FeatureValidationError(
                "Duplicate timestamps detected in energy history.",
                code="DUPLICATE_TIMESTAMPS",
            )

    if len(normalized) < MIN_HISTORY_HOURS:
        raise FeatureValidationError(
            f"At least {MIN_HISTORY_HOURS} hourly records required (received {len(normalized)}).",
            code="INSUFFICIENT_HISTORY",
        )

    one_hour = timedelta(hours=1)
    for idx in range(1, len(normalized)):
        delta = normalized[idx][0] - normalized[idx - 1][0]
        if delta != one_hour:
            raise FeatureValidationError(
                "History must contain continuous hourly records with no gaps or sub-hourly intervals.",
                code="NON_CONTINUOUS_HOURLY_HISTORY",
            )

    return normalized


def _sample_std(values: Sequence[float]) -> float:
    """Compute sample standard deviation (ddof=1) matching pandas Series.std(ddof=1)."""
    count = len(values)
    if count < 2:
        raise ValueError("Sample standard deviation requires at least 2 values.")
    mean = math.fsum(values) / count
    variance = math.fsum((v - mean) ** 2 for v in values) / (count - 1)
    return math.sqrt(variance)


def build_forecast_feature_dict(history: Any) -> tuple[dict[str, float | int], datetime, datetime, datetime, int]:
    """Compute the exact 25-feature mapping from validated continuous hourly history.

    Returns:
        (features_dict, prediction_timestamp_utc, history_start_utc, history_end_utc, record_count)
    """
    normalized = validate_and_normalize_history(history)
    usage = [val for _, val in normalized]
    history_start = normalized[0][0]
    history_end = normalized[-1][0]
    prediction_time = history_end + timedelta(hours=1)

    features: dict[str, float | int] = {}
    features["is_weekend"] = int(prediction_time.weekday() >= 5)

    for lag in LAG_HOURS:
        features[f"lag_{lag}"] = usage[-lag]

    for window in ROLLING_WINDOWS:
        window_values = usage[-window:]
        features[f"rolling_mean_{window}"] = math.fsum(window_values) / window
        features[f"rolling_std_{window}"] = _sample_std(window_values)

    hour = prediction_time.hour
    weekday = prediction_time.weekday()
    month = prediction_time.month

    features["hour_sin"] = math.sin(2.0 * math.pi * hour / 24.0)
    features["hour_cos"] = math.cos(2.0 * math.pi * hour / 24.0)

    features["weekday_sin"] = math.sin(2.0 * math.pi * weekday / 7.0)
    features["weekday_cos"] = math.cos(2.0 * math.pi * weekday / 7.0)

    features["month_sin"] = math.sin(2.0 * math.pi * (month - 1) / 12.0)
    features["month_cos"] = math.cos(2.0 * math.pi * (month - 1) / 12.0)

    ordered = {col: features[col] for col in FEATURE_COLUMNS}
    for col, val in ordered.items():
        if not math.isfinite(float(val)):
            raise FeatureValidationError(
                f"Computed feature '{col}' is not finite.",
                code="INVALID_FEATURE_VALUE",
            )

    return ordered, prediction_time, history_start, history_end, len(normalized)


def build_forecast_features(history: Any) -> Any:
    """Return a single-row pandas DataFrame ordered strictly by FEATURE_COLUMNS."""
    try:
        import pandas as pd
    except ImportError as exc:
        raise ImportError(
            "pandas is required to construct the model input DataFrame. Install backend/requirements.txt."
        ) from exc

    features, _, _, _, _ = build_forecast_feature_dict(history)
    return pd.DataFrame([features], columns=FEATURE_COLUMNS)
