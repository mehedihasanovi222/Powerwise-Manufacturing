"""Organization-scoped one-step-ahead hourly ML energy forecast inference service (Stage 5 Phase 1).

Reads real historical EnergyRecord observations strictly scoped to the caller's
organization/facility/dataset (and optional equipment), validates continuity and data
quality, runs the verified server-controlled v1 forecasting model, and optionally
persists ForecastRun + ForecastPoint + AuditLog records using existing tables.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
import math
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.ml.features import FeatureValidationError, MIN_HISTORY_HOURS
from app.ml.model_loader import ModelArtifactError, ModelLoadError
from app.ml.predictor import EnergyForecaster, NextHourPrediction
from app.models.analytics import ForecastPoint, ForecastRun, MlModelRegistry
from app.models.energy import EnergyRecord, Equipment
from app.schemas.forecast import (
    ForecastPredictNextHourRequest,
    ForecastPredictNextHourResponse,
)
from app.services.auth_service import record_audit_event
from app.services.forecast_service import (
    ensure_utc,
    resolve_model_registry_entry,
    serialize_forecast_run,
    serialize_model_summary,
    validate_facility_and_dataset,
)

FORECAST_MODEL_KEY = "powerwise_energy_forecast_v1"
FORECAST_METHOD_NAME = "hist_gradient_boosting_1h_v1"
MAX_HISTORY_FETCH_ROWS = 5000
_FOUR_DP = Decimal("0.0001")


_MAX_NUMERIC_14_4 = Decimal("9999999999.9999")


def _quantize_4dp(value: float) -> Decimal:
    if not math.isfinite(value) or value < 0.0:
        raise ModelLoadError("Model returned an invalid prediction value.")
    try:
        quantized = Decimal(str(value)).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ModelLoadError("Model prediction could not be converted to a valid numeric value.") from exc
    if quantized > _MAX_NUMERIC_14_4:
        raise ModelLoadError("Model prediction exceeds the supported numeric storage range.")
    return quantized


def _compute_peak_risk(
    predicted_kwh: Decimal,
    threshold_kw: Decimal | None,
) -> tuple[bool, str | None]:
    """Screen a 1-hour energy prediction (kWh / 1 h = avg kW) against an optional kW limit."""
    if threshold_kw is None:
        return False, None
    if predicted_kwh >= threshold_kw * Decimal("1.15"):
        return True, "high"
    if predicted_kwh > threshold_kw:
        return True, "elevated"
    return False, "normal"


def _get_default_forecaster_cached(
    models_dir: str,
    model_subdir: str,
    max_artifact_size_bytes: int,
) -> EnergyForecaster:
    base_dir = Path(models_dir)
    if not base_dir.is_absolute():
        # Resolve relative paths relative to backend/ root (parents[2] from app/services/*.py).
        backend_root = Path(__file__).resolve().parents[2]
        base_dir = backend_root / base_dir
    package_dir = base_dir / model_subdir
    return EnergyForecaster(
        package_dir=package_dir,
        allowed_base_dir=base_dir,
        max_artifact_size_bytes=max_artifact_size_bytes,
    )


@lru_cache(maxsize=4)
def _cached_forecaster(
    models_dir: str,
    model_subdir: str,
    max_artifact_size_bytes: int,
) -> EnergyForecaster:
    return _get_default_forecaster_cached(models_dir, model_subdir, max_artifact_size_bytes)


def get_energy_forecaster() -> EnergyForecaster:
    """Return the singleton server-controlled EnergyForecaster instance."""
    settings = get_settings()
    return _cached_forecaster(
        settings.ml_models_dir,
        settings.ml_forecast_model_subdir,
        settings.ml_max_artifact_size_bytes,
    )


def _resolve_registry_record_for_inference(
    db: Session,
    organization_id: str,
    model_registry_id: str | None,
    *,
    model_version: str | None = None,
) -> MlModelRegistry | None:
    """Resolve explicit model_registry_id or auto-link matching active/registered registry entry."""
    if model_registry_id is not None:
        model = resolve_model_registry_entry(
            db,
            organization_id,
            model_registry_id,
            expected_task_type="demand_forecast",
        )
        if model is not None and model.status == "retired":
            raise PowerWiseAPIError(
                status_code=409,
                code="MODEL_RETIRED",
                message="The selected ML model registry entry is retired and cannot be used for inference.",
            )
        return model

    if not model_version:
        return None

    # Best-effort link to an existing org-scoped or global registry row without requiring migrations/seeding.
    return db.scalar(
        select(MlModelRegistry)
        .where(
            MlModelRegistry.model_key == FORECAST_MODEL_KEY,
            MlModelRegistry.version == model_version,
            MlModelRegistry.task_type == "demand_forecast",
            MlModelRegistry.status != "retired",
            or_(
                MlModelRegistry.organization_id == organization_id,
                MlModelRegistry.organization_id.is_(None),
            ),
        )
        .order_by(MlModelRegistry.organization_id.desc())
    )


def _fetch_hourly_history_rows(
    db: Session,
    organization_id: str,
    facility_id: str,
    dataset_id: str,
    *,
    equipment_id: str | None,
    cutoff_at: datetime | None,
    history_hours: int,
) -> list[dict[str, Any]]:
    """Fetch bounded EnergyRecord observations and prepare raw dicts for strict validation.

    Does NOT filter out NULL energy_kwh values in SQL so missing readings inside the
    history window are explicitly detected and rejected instead of silently skipped.
    """
    conditions: list[Any] = [
        EnergyRecord.organization_id == organization_id,
        EnergyRecord.facility_id == facility_id,
        EnergyRecord.dataset_id == dataset_id,
    ]
    if equipment_id is not None:
        conditions.append(EnergyRecord.equipment_id == equipment_id)
    if cutoff_at is not None:
        conditions.append(EnergyRecord.recorded_at <= ensure_utc(cutoff_at))

    fetch_limit = min(max(history_hours + 1, MIN_HISTORY_HOURS), MAX_HISTORY_FETCH_ROWS)
    records = list(
        db.scalars(
            select(EnergyRecord)
            .where(*conditions)
            .order_by(EnergyRecord.recorded_at.desc(), EnergyRecord.row_index.desc())
            .limit(fetch_limit)
        ).all()
    )

    if not records:
        raise PowerWiseAPIError(
            status_code=422,
            code="INSUFFICIENT_HISTORY",
            message=f"No energy records found. At least {MIN_HISTORY_HOURS} continuous hourly records are required.",
        )

    # Sort deterministically in Python as well (guards ordering regardless of backend/session).
    records.sort(key=lambda r: (ensure_utc(r.recorded_at), r.row_index))

    if len(records) > history_hours:
        boundary_record = records[-history_hours]
        preceding_record = records[-history_hours - 1]
        if ensure_utc(preceding_record.recorded_at) == ensure_utc(boundary_record.recorded_at):
            raise PowerWiseAPIError(
                status_code=422,
                code="DUPLICATE_TIMESTAMPS",
                message="Duplicate timestamps detected at the boundary of the requested hourly history window.",
            )
        records = records[-history_hours:]

    return [
        {
            "timestamp": ensure_utc(rec.recorded_at),
            "Usage_kWh": rec.energy_kwh,
        }
        for rec in records
    ]


def predict_next_hour_energy(
    db: Session,
    ctx: OrganizationContext,
    payload: ForecastPredictNextHourRequest,
    *,
    forecaster: EnergyForecaster | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ForecastPredictNextHourResponse:
    """Execute a verified one-step-ahead hourly energy forecast for an authorized organization."""
    facility, dataset = validate_facility_and_dataset(
        db,
        ctx.organization.id,
        payload.facility_id,
        payload.dataset_id,
        allow_archived=False,
    )

    equipment_id: str | None = None
    if payload.equipment_id is not None:
        equipment = get_org_scoped_resource(
            db,
            Equipment,
            payload.equipment_id,
            ctx.organization.id,
            resource_name="Equipment",
            allow_archived=False,
        )
        if equipment.facility_id != facility.id:
            raise PowerWiseAPIError(
                status_code=400,
                code="EQUIPMENT_FACILITY_MISMATCH",
                message="The specified equipment does not belong to the specified facility.",
            )
        equipment_id = equipment.id

    # Validate explicit model_registry_id early before loading model or querying history.
    explicit_model: MlModelRegistry | None = None
    if payload.model_registry_id is not None:
        explicit_model = _resolve_registry_record_for_inference(
            db,
            ctx.organization.id,
            payload.model_registry_id,
        )

    history_rows = _fetch_hourly_history_rows(
        db,
        ctx.organization.id,
        facility.id,
        dataset.id,
        equipment_id=equipment_id,
        cutoff_at=payload.cutoff_at,
        history_hours=payload.history_hours,
    )

    active_forecaster = forecaster or get_energy_forecaster()
    try:
        prediction: NextHourPrediction = active_forecaster.predict_next_hour(history_rows)
    except FeatureValidationError as exc:
        raise PowerWiseAPIError(
            status_code=422,
            code=exc.code,
            message=exc.message,
        ) from exc
    except ModelArtifactError as exc:
        raise PowerWiseAPIError(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
        ) from exc

    predicted_kwh = _quantize_4dp(prediction.predicted_energy_kwh)
    is_peak_risk, peak_risk_level = _compute_peak_risk(predicted_kwh, payload.peak_risk_threshold_kw)

    model_record = explicit_model
    if model_record is None:
        model_record = _resolve_registry_record_for_inference(
            db,
            ctx.organization.id,
            None,
            model_version=prediction.model_version,
        )

    parameters_snapshot: dict[str, Any] = {
        "prediction_type": prediction.prediction_type,
        "model_key": FORECAST_MODEL_KEY,
        "model_name": prediction.model_name,
        "model_version": prediction.model_version,
        "algorithm": prediction.algorithm_name,
        "artifact_sha256": prediction.model_sha256,
        "feature_count": prediction.feature_count,
        "frequency": prediction.frequency,
        "history_start_at": ensure_utc(prediction.history_start_at).isoformat(),
        "history_end_at": ensure_utc(prediction.history_end_at).isoformat(),
        "history_record_count": prediction.history_record_count,
        "equipment_id": equipment_id,
        "cutoff_at": ensure_utc(payload.cutoff_at).isoformat() if payload.cutoff_at else None,
        "peak_risk_basis": "implied_1h_average_kw_from_predicted_kwh" if payload.peak_risk_threshold_kw is not None else None,
        "runtime_versions": prediction.runtime_versions,
    }
    summary_metrics: dict[str, Any] = {
        "prediction_type": prediction.prediction_type,
        "forecast_horizon_steps": 1,
        "predicted_energy_kwh": float(predicted_kwh),
        "is_peak_risk": is_peak_risk,
        "peak_risk_level": peak_risk_level,
        "training_metrics": prediction.training_metrics,
    }

    forecast_run_response = None
    forecast_run_id: str | None = None
    if payload.persist:
        run = ForecastRun(
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            dataset_id=dataset.id,
            model_registry_id=model_record.id if model_record is not None else None,
            created_by_user_id=ctx.user.id,
            method_name=FORECAST_METHOD_NAME,
            result_origin="ml_model",
            status="completed",
            target_metric="energy_kwh",
            interval_granularity="hourly",
            horizon_steps=1,
            peak_risk_threshold_kw=payload.peak_risk_threshold_kw,
            parameters_json=parameters_snapshot,
            summary_metrics_json=summary_metrics,
        )
        try:
            db.add(run)
            db.flush()

            point = ForecastPoint(
                forecast_run_id=run.id,
                step_index=0,
                target_timestamp=ensure_utc(prediction.prediction_timestamp),
                predicted_value=predicted_kwh,
                lower_bound=None,
                upper_bound=None,
                is_peak_risk=is_peak_risk,
                peak_risk_level=peak_risk_level,
            )
            db.add(point)
            db.flush()

            record_audit_event(
                db,
                action="forecast_run.created",
                entity_type="forecast_run",
                entity_id=run.id,
                actor_user_id=ctx.user.id,
                organization_id=ctx.organization.id,
                facility_id=facility.id,
                summary="One-step-ahead ML energy forecast run executed and persisted.",
                changes_json={
                    "dataset_id": dataset.id,
                    "equipment_id": equipment_id,
                    "method_name": run.method_name,
                    "result_origin": run.result_origin,
                    "prediction_type": prediction.prediction_type,
                    "model_version": prediction.model_version,
                    "artifact_sha256": prediction.model_sha256,
                    "horizon_steps": 1,
                    "model_registry_id": run.model_registry_id,
                    "inline_point_count": 1,
                },
                ip_address=ip_address,
                user_agent=user_agent,
            )
            record_audit_event(
                db,
                action="forecast_points.persisted",
                entity_type="forecast_run",
                entity_id=run.id,
                actor_user_id=ctx.user.id,
                organization_id=ctx.organization.id,
                facility_id=facility.id,
                summary="One-step-ahead ML forecast point persisted.",
                changes_json={
                    "point_count": 1,
                    "min_step_index": 0,
                    "max_step_index": 0,
                },
                ip_address=ip_address,
                user_agent=user_agent,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        forecast_run_id = run.id
        forecast_run_response = serialize_forecast_run(
            run,
            model=serialize_model_summary(model_record) if model_record is not None else None,
            point_count=1,
        )

    return ForecastPredictNextHourResponse(
        prediction_type="one-step-ahead",
        prediction_timestamp=ensure_utc(prediction.prediction_timestamp),
        predicted_energy_kwh=predicted_kwh,
        unit="kWh",
        frequency=prediction.frequency,
        interval_granularity="hourly",
        forecast_horizon_steps=1,
        target_metric="energy_kwh",
        feature_count=prediction.feature_count,
        model_name=prediction.model_name,
        model_version=prediction.model_version,
        algorithm_name=prediction.algorithm_name,
        model_sha256=prediction.model_sha256,
        model_registry_id=model_record.id if model_record is not None else None,
        history_start_at=ensure_utc(prediction.history_start_at),
        history_end_at=ensure_utc(prediction.history_end_at),
        history_record_count=prediction.history_record_count,
        equipment_id=equipment_id,
        is_peak_risk=is_peak_risk,
        peak_risk_level=peak_risk_level,
        persisted=payload.persist,
        forecast_run_id=forecast_run_id,
        forecast_run=forecast_run_response,
    )
