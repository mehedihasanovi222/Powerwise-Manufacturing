"""Checksum-verified, path-confined model loader for trusted PowerWise ML artifacts.

Never loads arbitrary user-supplied pickle or joblib files. Only resolves the single
configured artifact directory strictly inside a server-controlled base directory,
rejects symlinks escaping that directory, validates SHA-256 against both SHA256.txt
and metadata.json using constant-time comparison, checks exact 25-feature schema order,
and enforces finite, non-negative regression outputs.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import math
from pathlib import Path
import re
import threading
from typing import Any

from app.ml.features import FEATURE_COLUMNS

logger = logging.getLogger("powerwise.ml")

EXPECTED_ARTIFACT_FILENAME = "model.joblib"
DEFAULT_MAX_ARTIFACT_SIZE_BYTES = 100 * 1024 * 1024
MAX_METADATA_SIZE_BYTES = 1 * 1024 * 1024
MAX_CHECKSUM_FILE_SIZE_BYTES = 4 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HASH_CHUNK_SIZE = 1024 * 1024


class ModelArtifactError(RuntimeError):
    """Base error for trusted ML model loading and inference failures."""

    def __init__(self, message: str, *, code: str = "MODEL_ARTIFACT_ERROR", status_code: int = 503) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ModelArtifactMissingError(ModelArtifactError):
    """Raised when the required model binary, metadata, or checksum file is missing."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="MODEL_ARTIFACT_MISSING", status_code=503)


class ModelChecksumMismatchError(ModelArtifactError):
    """Raised when SHA256.txt, metadata.json, or the model binary checksum fails verification."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="MODEL_CHECKSUM_MISMATCH", status_code=503)


class ModelSchemaMismatchError(ModelArtifactError):
    """Raised when metadata.json or the loaded estimator does not match the 25-feature contract."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="MODEL_SCHEMA_MISMATCH", status_code=503)


class ModelDependencyMissingError(ModelArtifactError):
    """Raised when required ML runtime packages (scikit-learn, joblib, pandas, numpy) are unavailable."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="MODEL_DEPENDENCY_MISSING", status_code=503)


class ModelLoadError(ModelArtifactError):
    """Raised when loading or executing the verified model artifact fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="MODEL_LOAD_FAILED", status_code=503)


def _read_bounded_bytes(path: Path, *, max_bytes: int) -> bytes:
    """Read a file strictly capped at max_bytes to prevent unbounded memory consumption."""
    file_size = path.stat().st_size
    if file_size <= 0:
        raise ModelArtifactError(
            f"Artifact '{path.name}' is empty.",
            code="MODEL_ARTIFACT_INVALID",
            status_code=503,
        )
    if file_size > max_bytes:
        raise ModelArtifactError(
            f"Artifact '{path.name}' exceeds maximum allowed size ({max_bytes} bytes).",
            code="MODEL_ARTIFACT_INVALID",
            status_code=503,
        )

    buffer = bytearray()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            if len(buffer) + len(chunk) > max_bytes:
                raise ModelArtifactError(
                    f"Artifact '{path.name}' exceeds maximum allowed size ({max_bytes} bytes).",
                    code="MODEL_ARTIFACT_INVALID",
                    status_code=503,
                )
            buffer.extend(chunk)
    return bytes(buffer)


def compute_file_sha256(path: Path, *, max_bytes: int = DEFAULT_MAX_ARTIFACT_SIZE_BYTES) -> str:
    """Stream SHA-256 of a local file while enforcing an upper file-size cap."""
    file_size = path.stat().st_size
    if file_size <= 0:
        raise ModelArtifactError(
            f"Artifact '{path.name}' is empty.",
            code="MODEL_ARTIFACT_INVALID",
            status_code=503,
        )
    if file_size > max_bytes:
        raise ModelArtifactError(
            f"Artifact '{path.name}' exceeds maximum allowed size ({max_bytes} bytes).",
            code="MODEL_ARTIFACT_INVALID",
            status_code=503,
        )

    digest = hashlib.sha256()
    total_read = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                raise ModelArtifactError(
                    f"Artifact '{path.name}' exceeds maximum allowed size ({max_bytes} bytes).",
                    code="MODEL_ARTIFACT_INVALID",
                    status_code=503,
                )
            digest.update(chunk)
    return digest.hexdigest().lower()


def _normalize_sha256(raw_hash: str, *, source: str) -> str:
    cleaned = (raw_hash or "").strip().lower()
    if not _SHA256_RE.fullmatch(cleaned):
        raise ModelChecksumMismatchError(f"Invalid SHA-256 checksum format in {source}.")
    return cleaned


def _parse_checksum_file(content: str) -> str:
    """Parse SHA256.txt strictly, rejecting multiple entries or mismatched filenames."""
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if len(lines) != 1:
        raise ModelChecksumMismatchError("SHA256.txt must contain exactly one checksum entry.")
    parts = lines[0].split(None, 1)
    expected_hash = _normalize_sha256(parts[0], source="SHA256.txt")
    if len(parts) == 2:
        filename = parts[1].strip().lstrip("*")
        if filename != EXPECTED_ARTIFACT_FILENAME:
            raise ModelChecksumMismatchError(
                f"SHA256.txt target filename must be '{EXPECTED_ARTIFACT_FILENAME}'."
            )
    return expected_hash


def resolve_confined_package_dir(package_dir: str | Path, *, allowed_base_dir: str | Path | None = None) -> Path:
    """Resolve the model artifact directory and reject path traversal or escaping symlinks."""
    raw_target = Path(package_dir)
    if raw_target.is_symlink():
        raise ModelArtifactError(
            "Model artifact directory cannot be a symlink.",
            code="MODEL_PATH_INVALID",
            status_code=503,
        )
    resolved_target = raw_target.resolve()

    if allowed_base_dir is not None:
        resolved_base = Path(allowed_base_dir).resolve()
        try:
            resolved_target.relative_to(resolved_base)
        except ValueError as exc:
            raise ModelArtifactError(
                "Model artifact directory escapes the configured server models directory.",
                code="MODEL_PATH_INVALID",
                status_code=503,
            ) from exc

    return resolved_target


def _resolve_artifact_file(package_dir: Path, filename: str) -> Path:
    """Resolve a required file strictly inside package_dir, rejecting symlinks."""
    candidate = package_dir / filename
    if candidate.is_symlink():
        raise ModelArtifactError(
            f"Artifact file '{filename}' cannot be a symlink.",
            code="MODEL_PATH_INVALID",
            status_code=503,
        )
    resolved = candidate.resolve()
    try:
        resolved.relative_to(package_dir)
    except ValueError as exc:
        raise ModelArtifactError(
            f"Artifact file '{filename}' escapes the model directory.",
            code="MODEL_PATH_INVALID",
            status_code=503,
        ) from exc
    if not resolved.is_file():
        raise ModelArtifactMissingError(f"Missing artifact: {filename}")
    return resolved


def validate_metadata_contract(metadata: dict[str, Any]) -> str:
    """Validate metadata.json structure, feature order, one-step hourly contract, and checksum."""
    if not isinstance(metadata, dict):
        raise ModelSchemaMismatchError("metadata.json must contain a JSON object.")

    features = metadata.get("features")
    if features != FEATURE_COLUMNS:
        raise ModelSchemaMismatchError("Model feature schema mismatch.")

    if metadata.get("feature_count") != len(FEATURE_COLUMNS):
        raise ModelSchemaMismatchError("Metadata feature count mismatch.")

    if metadata.get("task") != "regression":
        raise ModelSchemaMismatchError("Model task must equal 'regression'.")

    if metadata.get("target") != "Usage_kWh":
        raise ModelSchemaMismatchError("Model target must equal 'Usage_kWh'.")

    if metadata.get("prediction_type") != "one-step-ahead":
        raise ModelSchemaMismatchError("Only 'one-step-ahead' forecast models are supported by this loader.")

    if metadata.get("forecast_horizon_steps") != 1:
        raise ModelSchemaMismatchError("Model forecast_horizon_steps must equal 1 for next-hour inference.")

    if metadata.get("prediction_frequency") != "1 hour":
        raise ModelSchemaMismatchError("Model prediction_frequency must equal '1 hour'.")

    if metadata.get("target_unit") != "kWh":
        raise ModelSchemaMismatchError("Model target_unit must equal 'kWh'.")

    artifact = metadata.get("artifact")
    if not isinstance(artifact, dict):
        raise ModelSchemaMismatchError("Metadata artifact block is missing or invalid.")

    if artifact.get("filename") != EXPECTED_ARTIFACT_FILENAME:
        raise ModelSchemaMismatchError(
            f"Metadata artifact filename must be '{EXPECTED_ARTIFACT_FILENAME}'."
        )

    return _normalize_sha256(str(artifact.get("sha256", "")), source="metadata.json")


def _validate_loaded_estimator(loaded_model: Any) -> None:
    """Verify the loaded estimator supports predict() and matches the exact 25-feature contract."""
    if not callable(getattr(loaded_model, "predict", None)):
        raise ModelSchemaMismatchError("Loaded model artifact does not expose a callable predict() method.")

    if getattr(loaded_model, "n_features_in_", None) != len(FEATURE_COLUMNS):
        raise ModelSchemaMismatchError("Model input feature count mismatch.")

    feature_names_in = getattr(loaded_model, "feature_names_in_", None)
    if feature_names_in is not None:
        if [str(name) for name in list(feature_names_in)] != FEATURE_COLUMNS:
            raise ModelSchemaMismatchError("Loaded model feature_names_in_ does not match FEATURE_COLUMNS order.")


def _validate_prediction_frame(features: Any) -> None:
    """Verify the input DataFrame is a single finite row ordered strictly by FEATURE_COLUMNS."""
    if list(features.columns) != FEATURE_COLUMNS:
        raise ModelSchemaMismatchError("Prediction feature order mismatch.")
    if len(features) != 1:
        raise ModelSchemaMismatchError("Prediction input must contain exactly one feature row.")

    row_values = features.iloc[0].tolist()
    if len(row_values) != len(FEATURE_COLUMNS):
        raise ModelSchemaMismatchError("Prediction feature count mismatch.")
    for col, raw_value in zip(FEATURE_COLUMNS, row_values, strict=True):
        if isinstance(raw_value, bool) or raw_value is None:
            raise ModelSchemaMismatchError(f"Prediction feature '{col}' is invalid or missing.")
        try:
            numeric = float(raw_value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ModelSchemaMismatchError(f"Prediction feature '{col}' is not numeric.") from exc
        if not math.isfinite(numeric):
            raise ModelSchemaMismatchError(f"Prediction feature '{col}' is not finite.")


class EnergyForecastModel:
    """Thread-safe loader and inference wrapper for the verified v1 forecasting artifact."""

    def __init__(
        self,
        package_dir: str | Path,
        *,
        allowed_base_dir: str | Path | None = None,
        max_artifact_size_bytes: int = DEFAULT_MAX_ARTIFACT_SIZE_BYTES,
    ) -> None:
        self.allowed_base_dir = allowed_base_dir
        self.max_artifact_size_bytes = max_artifact_size_bytes
        self.package_dir = resolve_confined_package_dir(package_dir, allowed_base_dir=allowed_base_dir)
        self.model_path = self.package_dir / EXPECTED_ARTIFACT_FILENAME
        self.metadata_path = self.package_dir / "metadata.json"
        self.checksum_path = self.package_dir / "SHA256.txt"
        self.model: Any = None
        self.metadata: dict[str, Any] | None = None
        self.verified_sha256: str | None = None
        self.runtime_versions: dict[str, str] = {}
        self._lock = threading.Lock()

    def load(self) -> EnergyForecastModel:
        """Verify metadata, SHA-256 checksum, library compatibility, and load model.joblib."""
        with self._lock:
            if self.model is not None:
                return self

            metadata_file = _resolve_artifact_file(self.package_dir, "metadata.json")
            checksum_file = _resolve_artifact_file(self.package_dir, "SHA256.txt")
            model_file = _resolve_artifact_file(self.package_dir, EXPECTED_ARTIFACT_FILENAME)

            try:
                metadata_bytes = _read_bounded_bytes(metadata_file, max_bytes=MAX_METADATA_SIZE_BYTES)
                metadata = json.loads(metadata_bytes.decode("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ModelSchemaMismatchError("Unable to parse metadata.json.") from exc

            metadata_sha256 = validate_metadata_contract(metadata)

            try:
                checksum_bytes = _read_bounded_bytes(checksum_file, max_bytes=MAX_CHECKSUM_FILE_SIZE_BYTES)
                checksum_content = checksum_bytes.decode("utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise ModelChecksumMismatchError("Unable to read SHA256.txt.") from exc

            expected_sha256 = _parse_checksum_file(checksum_content)

            if not hmac.compare_digest(expected_sha256, metadata_sha256):
                raise ModelChecksumMismatchError("SHA256.txt does not match metadata.json artifact checksum.")

            # Read model bytes once and deserialize the exact verified buffer (no TOCTOU window).
            model_bytes = _read_bounded_bytes(model_file, max_bytes=self.max_artifact_size_bytes)
            actual_sha256 = hashlib.sha256(model_bytes).hexdigest().lower()
            if not hmac.compare_digest(actual_sha256, expected_sha256):
                raise ModelChecksumMismatchError("Model SHA256 checksum mismatch.")

            try:
                import joblib
                import numpy as np
                import sklearn
            except ImportError as exc:
                raise ModelDependencyMissingError(
                    "ML runtime packages (scikit-learn==1.6.1, joblib==1.6.0, numpy>=2.0, pandas) are not installed."
                ) from exc

            training_env = metadata.get("training_environment") or {}
            expected_sklearn = training_env.get("scikit_learn_version")
            expected_joblib = training_env.get("joblib_version")
            actual_sklearn = getattr(sklearn, "__version__", "unknown")
            actual_joblib = getattr(joblib, "__version__", "unknown")
            actual_numpy = getattr(np, "__version__", "unknown")

            if expected_sklearn and actual_sklearn != expected_sklearn:
                logger.warning(
                    "scikit-learn version mismatch: trained with %s, runtime has %s.",
                    expected_sklearn,
                    actual_sklearn,
                )
            if expected_joblib and actual_joblib != expected_joblib:
                logger.warning(
                    "joblib version mismatch: trained with %s, runtime has %s.",
                    expected_joblib,
                    actual_joblib,
                )

            try:
                loaded_model = joblib.load(io.BytesIO(model_bytes))
            except ModuleNotFoundError as exc:
                if exc.name and exc.name.startswith("numpy._core"):
                    raise ModelDependencyMissingError(
                        "Model artifact requires NumPy 2.x (numpy>=2.0,<3.0)."
                    ) from exc
                raise ModelLoadError(
                    f"Failed to deserialize verified model artifact: {type(exc).__name__}."
                ) from exc
            except Exception as exc:
                raise ModelLoadError(
                    f"Failed to deserialize verified model artifact: {type(exc).__name__}."
                ) from exc

            _validate_loaded_estimator(loaded_model)

            runtime_versions: dict[str, str] = {
                "scikit_learn_version": actual_sklearn,
                "joblib_version": actual_joblib,
                "numpy_version": actual_numpy,
            }
            try:
                import pandas as pd

                runtime_versions["pandas_version"] = getattr(pd, "__version__", "unknown")
            except ImportError:
                pass

            self.metadata = metadata
            self.verified_sha256 = actual_sha256
            self.runtime_versions = runtime_versions
            self.model = loaded_model
            return self

    def predict(self, features: Any) -> float:
        """Predict next-hour energy consumption (kWh) from a single-row 25-feature DataFrame."""
        if self.model is None:
            raise RuntimeError("Model has not been loaded.")

        _validate_prediction_frame(features)

        raw_output = self.model.predict(features)
        if len(raw_output) != 1:
            raise ModelLoadError("Model returned an unexpected prediction output shape.")

        prediction = float(raw_output[0])
        if not math.isfinite(prediction):
            raise ModelLoadError("Model returned a non-finite prediction value.")

        return max(0.0, prediction)
