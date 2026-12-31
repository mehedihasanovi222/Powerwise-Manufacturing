"""Organization-scoped Report management, persisted-data assembly, and safe export services (Phase 4.3.7).

Uses existing Phase 4.2 ORM models strictly without creating tables, fabricating metrics,
or duplicating analytics/ML/scheduling engines. Unavailable persisted values remain None.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.analytics import (
    AnomalyEvent,
    AnomalyRun,
    EnergyAnalyticsSnapshot,
    ForecastPoint,
    ForecastRun,
)
from app.models.base import utc_now
from app.models.disruption import BackupEnergyLog, GridDisruptionEvent
from app.models.energy import Dataset
from app.models.identity import Facility
from app.models.production import DowntimeRecord
from app.models.reporting import Report
from app.models.scheduling import (
    BusinessImpactComparison,
    ScheduleAlternative,
    ScheduleRun,
)
from app.schemas.common import PaginationMeta
from app.schemas.reporting import (
    ReportCreateRequest,
    ReportExportMetadataResponse,
    ReportResponse,
    ReportUpdateRequest,
    SupportedExportFormat,
)
from app.services.auth_service import record_audit_event
from app.services.csv_ingestion import cleanup_file
from app.services.organization_service import build_pagination_meta

MAX_EXPORT_ROWS = 10_000
MAX_EXPORT_BYTES = 5 * 1024 * 1024  # 5 MiB hard cap per generated export
_SUPPORTED_EXPORT_FORMATS: frozenset[str] = frozenset({"csv", "json"})
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9_]+")
_CSV_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_RESERVED_SOURCE_LINK_KEYS: frozenset[str] = frozenset(
    {
        "source_snapshot_id",
        "source_forecast_run_id",
        "source_anomaly_run_id",
        "source_schedule_run_id",
    }
)
_CONTENT_INVALIDATING_FIELDS: frozenset[str] = frozenset(
    {
        "title",
        "format",
        "period_start",
        "period_end",
        "filters_json",
        "summary_payload_json",
    }
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_date_range(
    start_at: datetime | None,
    end_at: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    norm_start = _ensure_utc(start_at) if start_at is not None else None
    norm_end = _ensure_utc(end_at) if end_at is not None else None
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message="end_at must be greater than or equal to start_at.",
        )
    return norm_start, norm_end


def _decimal_to_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value)


def _dt_to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _ensure_utc(value).isoformat()


def _validate_uuid_segment(value: str, label: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as exc:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_STORAGE_SCOPE",
            message=f"Invalid {label} identifier for report export storage.",
        ) from exc


def _resolve_reports_root(upload_dir: str) -> Path:
    return (Path(upload_dir).resolve() / "reports").resolve()


def build_report_storage_path(
    upload_dir: str,
    organization_id: str,
    report_id: str,
    export_format: str,
) -> tuple[Path, str]:
    """Construct a traversal-proof server-controlled storage path and relative storage_ref."""
    if export_format not in _SUPPORTED_EXPORT_FORMATS:
        raise PowerWiseAPIError(
            status_code=400,
            code="UNSUPPORTED_EXPORT_FORMAT",
            message="Only 'csv' and 'json' export formats are supported.",
        )
    safe_org = _validate_uuid_segment(organization_id, "organization")
    safe_report = _validate_uuid_segment(report_id, "report")
    root = _resolve_reports_root(upload_dir)
    relative_ref = f"reports/{safe_org}/{safe_report}.{export_format}"
    target = (root / safe_org / f"{safe_report}.{export_format}").resolve()
    if not target.is_relative_to(root):
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_STORAGE_PATH",
            message="Report export storage path validation failed.",
        )
    return target, relative_ref


def resolve_stored_export_path(
    upload_dir: str,
    storage_ref: str | None,
    *,
    expected_org_id: str | None = None,
    expected_report_id: str | None = None,
) -> Path | None:
    """Safely resolve a stored relative report storage_ref with ownership and symlink checks."""
    if not storage_ref:
        return None
    cleaned = storage_ref.strip().replace("\\", "/")
    if not cleaned.startswith("reports/") or ".." in cleaned.split("/"):
        return None
    parts = cleaned.split("/")
    if len(parts) != 3:
        return None
    _, org_seg, filename = parts
    if "." not in filename:
        return None
    report_seg, ext = filename.rsplit(".", 1)
    if ext not in _SUPPORTED_EXPORT_FORMATS:
        return None
    try:
        safe_org = str(uuid.UUID(org_seg))
        safe_report = str(uuid.UUID(report_seg))
    except ValueError:
        return None
    if expected_org_id is not None:
        try:
            if safe_org != str(uuid.UUID(expected_org_id)):
                return None
        except ValueError:
            return None
    if expected_report_id is not None:
        try:
            if safe_report != str(uuid.UUID(expected_report_id)):
                return None
        except ValueError:
            return None

    root = _resolve_reports_root(upload_dir)
    org_dir = root / safe_org
    raw_target = org_dir / f"{safe_report}.{ext}"
    if org_dir.is_symlink() or raw_target.is_symlink():
        return None
    target = raw_target.resolve()
    if not target.is_relative_to(root):
        return None
    return target


def infer_stored_export_format(storage_ref: str | None) -> SupportedExportFormat | None:
    if not storage_ref:
        return None
    lowered = storage_ref.strip().lower()
    if lowered.endswith(".csv"):
        return "csv"
    if lowered.endswith(".json"):
        return "json"
    return None


def build_safe_export_filename(
    category: str,
    report_id: str,
    export_format: SupportedExportFormat,
) -> str:
    """Generate a deterministic, traversal-free server-side download filename."""
    safe_cat = _SAFE_SLUG_RE.sub("_", (category or "report").strip().lower()).strip("_") or "report"
    safe_id = _SAFE_SLUG_RE.sub("", (report_id or "export").strip().lower())[:12] or "export"
    return f"powerwise_{safe_cat}_report_{safe_id}.{export_format}"


def _default_export_format_for_report(report_format: str) -> SupportedExportFormat:
    if report_format == "csv":
        return "csv"
    return "json"


def _neutralize_csv_value(value: Any) -> str:
    """Serialize a cell cleanly while neutralizing spreadsheet formula prefixes on strings."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if isinstance(value, datetime):
        return _ensure_utc(value).isoformat()
    if isinstance(value, (dict, list)):
        text = json.dumps(value, default=str, ensure_ascii=False)
    else:
        text = str(value)
    if text and text.startswith(_CSV_FORMULA_PREFIXES) and not _PLAIN_NUMBER_RE.match(text):
        return f"'{text}"
    return text


def serialize_report(report: Report) -> ReportResponse:
    """Serialize a Report ORM row without exposing internal filesystem paths."""
    stored_fmt = infer_stored_export_format(report.storage_ref)
    default_ext: SupportedExportFormat = _default_export_format_for_report(report.format)
    return ReportResponse(
        id=report.id,
        organization_id=report.organization_id,
        facility_id=report.facility_id,
        dataset_id=report.dataset_id,
        schedule_run_id=report.schedule_run_id,
        created_by_user_id=report.created_by_user_id,
        title=report.title,
        category=report.category,  # type: ignore[arg-type]
        format=report.format,  # type: ignore[arg-type]
        period_start=report.period_start,
        period_end=report.period_end,
        filters_json=report.filters_json,
        summary_payload_json=report.summary_payload_json,
        has_stored_export=bool(stored_fmt),
        stored_export_format=stored_fmt,
        export_filename=build_safe_export_filename(report.category, report.id, default_ext),
        generated_at=report.generated_at,
        archived_at=report.archived_at,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


def _validate_report_references(
    db: Session,
    organization_id: str,
    *,
    facility_id: str,
    dataset_id: str | None,
    schedule_run_id: str | None,
) -> tuple[Facility, Dataset | None, ScheduleRun | None]:
    """Validate referenced facility, dataset, and schedule run belong to org and facility."""
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        organization_id,
        resource_name="Facility",
        allow_archived=False,
    )

    dataset: Dataset | None = None
    if dataset_id is not None:
        dataset = get_org_scoped_resource(
            db,
            Dataset,
            dataset_id,
            organization_id,
            resource_name="Dataset",
            allow_archived=False,
        )
        if dataset.facility_id != facility.id:
            raise PowerWiseAPIError(
                status_code=400,
                code="DATASET_FACILITY_MISMATCH",
                message="Referenced dataset does not belong to the specified facility.",
            )

    schedule_run: ScheduleRun | None = None
    if schedule_run_id is not None:
        schedule_run = get_org_scoped_resource(
            db,
            ScheduleRun,
            schedule_run_id,
            organization_id,
            resource_name="Schedule run",
        )
        if schedule_run.facility_id != facility.id:
            raise PowerWiseAPIError(
                status_code=400,
                code="SCHEDULE_RUN_FACILITY_MISMATCH",
                message="Referenced schedule run does not belong to the specified facility.",
            )

    return facility, dataset, schedule_run


def _sum_decimals_or_none(values: list[Decimal | None]) -> str | None:
    present = [v for v in values if v is not None]
    if not present:
        return None
    total = sum(present, Decimal("0"))
    return str(total)


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return _ensure_utc(value).isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _stamp_custom_summary_payload(raw_payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Mark client-supplied summary metadata clearly so it cannot impersonate system-verified data."""
    if raw_payload is None:
        return None
    sanitized: dict[str, Any] = {
        key: val for key, val in raw_payload.items() if key not in _RESERVED_SOURCE_LINK_KEYS
    }
    sanitized["data_origin"] = "client_supplied_metadata"
    sanitized["provenance"] = "user_provided"
    return sanitized


def _resolve_export_data_origin(summary: dict[str, Any] | None) -> str:
    if summary is None:
        return "metadata_only"
    if summary.get("provenance") == "system_assembled" and summary.get("data_origin") == "persisted_records_only":
        return "persisted_records_only"
    if summary.get("provenance") == "user_provided" or summary.get("data_origin") == "client_supplied_metadata":
        return "client_supplied_metadata"
    return "persisted_metadata"


def _assemble_persisted_summary(
    db: Session,
    *,
    organization_id: str,
    facility_id: str,
    category: str,
    dataset_id: str | None,
    schedule_run_id: str | None,
    period_start: datetime | None,
    period_end: datetime | None,
) -> dict[str, Any]:
    """Assemble an honest summary payload strictly from existing persisted ORM rows.

    Missing or unrecorded metrics are always returned as None (never coerced to 0).
    """
    base: dict[str, Any] = {
        "data_origin": "persisted_records_only",
        "provenance": "system_assembled",
        "category": category,
        "period_start": _dt_to_iso(period_start),
        "period_end": _dt_to_iso(period_end),
    }

    if category in ("energy", "cost_efficiency"):
        conds: list[Any] = [
            EnergyAnalyticsSnapshot.organization_id == organization_id,
            EnergyAnalyticsSnapshot.facility_id == facility_id,
        ]
        if dataset_id is not None:
            conds.append(EnergyAnalyticsSnapshot.dataset_id == dataset_id)
        if period_start is not None:
            conds.append(EnergyAnalyticsSnapshot.computed_at >= period_start)
        if period_end is not None:
            conds.append(EnergyAnalyticsSnapshot.computed_at <= period_end)

        snapshot = db.scalar(
            select(EnergyAnalyticsSnapshot)
            .where(*conds)
            .order_by(EnergyAnalyticsSnapshot.computed_at.desc(), EnergyAnalyticsSnapshot.id.desc())
        )
        if snapshot is None:
            base["availability"] = "unavailable"
            base["reason"] = "No persisted energy analytics snapshot found for the selected scope."
            base["metrics"] = {
                "total_energy_kwh": None,
                "average_energy_kwh": None,
                "peak_demand_kw": None,
                "total_energy_cost": None,
                "total_backup_energy_kwh": None,
                "total_backup_cost": None,
                "total_disruption_minutes": None,
                "total_downtime_minutes": None,
                "total_lost_units": None,
            }
            return base

        base["availability"] = "available"
        base["source_snapshot_id"] = snapshot.id
        base["source_dataset_id"] = snapshot.dataset_id
        base["snapshot_key"] = snapshot.snapshot_key
        base["computed_at"] = _dt_to_iso(snapshot.computed_at)
        base["metrics"] = {
            "total_energy_kwh": _decimal_to_str(snapshot.total_energy_kwh),
            "average_energy_kwh": _decimal_to_str(snapshot.average_energy_kwh),
            "peak_demand_kw": _decimal_to_str(snapshot.peak_demand_kw),
            "total_energy_cost": _decimal_to_str(snapshot.total_energy_cost),
            "total_backup_energy_kwh": _decimal_to_str(snapshot.total_backup_energy_kwh),
            "total_backup_cost": _decimal_to_str(snapshot.total_backup_cost),
            "total_disruption_minutes": _decimal_to_str(snapshot.total_disruption_minutes),
            "total_downtime_minutes": _decimal_to_str(snapshot.total_downtime_minutes),
            "total_lost_units": _decimal_to_str(snapshot.total_lost_units),
        }
        return base

    if category == "forecast":
        conds = [
            ForecastRun.organization_id == organization_id,
            ForecastRun.facility_id == facility_id,
        ]
        if dataset_id is not None:
            conds.append(ForecastRun.dataset_id == dataset_id)
        if period_start is not None:
            conds.append(ForecastRun.created_at >= period_start)
        if period_end is not None:
            conds.append(ForecastRun.created_at <= period_end)

        run = db.scalar(
            select(ForecastRun)
            .where(*conds)
            .order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())
        )
        if run is None:
            base["availability"] = "unavailable"
            base["reason"] = "No persisted forecast run found for the selected scope."
            base["metrics"] = {
                "forecast_run_id": None,
                "horizon_steps": None,
                "point_count": None,
                "peak_risk_point_count": None,
            }
            return base

        point_count = int(
            db.scalar(select(func.count(ForecastPoint.id)).where(ForecastPoint.forecast_run_id == run.id))
            or 0
        )
        peak_risk_count = int(
            db.scalar(
                select(func.count(ForecastPoint.id)).where(
                    ForecastPoint.forecast_run_id == run.id,
                    ForecastPoint.is_peak_risk.is_(True),
                )
            )
            or 0
        )
        base["availability"] = "available"
        base["source_forecast_run_id"] = run.id
        base["source_dataset_id"] = run.dataset_id
        base["method_name"] = run.method_name
        base["result_origin"] = run.result_origin
        base["status"] = run.status
        base["target_metric"] = run.target_metric
        base["interval_granularity"] = run.interval_granularity
        base["metrics"] = {
            "forecast_run_id": run.id,
            "horizon_steps": run.horizon_steps,
            "peak_risk_threshold_kw": _decimal_to_str(run.peak_risk_threshold_kw),
            "point_count": point_count,
            "peak_risk_point_count": peak_risk_count,
            "summary_metrics": run.summary_metrics_json,
        }
        return base

    if category == "anomaly":
        conds = [
            AnomalyRun.organization_id == organization_id,
            AnomalyRun.facility_id == facility_id,
        ]
        if dataset_id is not None:
            conds.append(AnomalyRun.dataset_id == dataset_id)
        if period_start is not None:
            conds.append(AnomalyRun.created_at >= period_start)
        if period_end is not None:
            conds.append(AnomalyRun.created_at <= period_end)

        run = db.scalar(
            select(AnomalyRun)
            .where(*conds)
            .order_by(AnomalyRun.created_at.desc(), AnomalyRun.id.desc())
        )
        if run is None:
            base["availability"] = "unavailable"
            base["reason"] = "No persisted anomaly detection run found for the selected scope."
            base["metrics"] = {
                "anomaly_run_id": None,
                "anomaly_count": None,
                "persisted_event_count": None,
            }
            return base

        event_count = int(
            db.scalar(
                select(func.count(AnomalyEvent.id)).where(
                    AnomalyEvent.organization_id == organization_id,
                    AnomalyEvent.anomaly_run_id == run.id,
                )
            )
            or 0
        )
        base["availability"] = "available"
        base["source_anomaly_run_id"] = run.id
        base["source_dataset_id"] = run.dataset_id
        base["method_name"] = run.method_name
        base["result_origin"] = run.result_origin
        base["status"] = run.status
        base["metrics"] = {
            "anomaly_run_id": run.id,
            "sensitivity_threshold": _decimal_to_str(run.sensitivity_threshold),
            "anomaly_count": run.anomaly_count,
            "persisted_event_count": event_count,
            "summary_metrics": run.summary_metrics_json,
        }
        return base

    if category == "production":
        run: ScheduleRun | None
        if schedule_run_id is not None:
            run = get_org_scoped_resource(
                db,
                ScheduleRun,
                schedule_run_id,
                organization_id,
                resource_name="Schedule run",
            )
        else:
            conds = [
                ScheduleRun.organization_id == organization_id,
                ScheduleRun.facility_id == facility_id,
            ]
            if dataset_id is not None:
                conds.append(ScheduleRun.source_dataset_id == dataset_id)
            if period_start is not None:
                conds.append(ScheduleRun.created_at >= period_start)
            if period_end is not None:
                conds.append(ScheduleRun.created_at <= period_end)
            run = db.scalar(
                select(ScheduleRun)
                .where(*conds)
                .order_by(ScheduleRun.created_at.desc(), ScheduleRun.id.desc())
            )

        if run is None:
            base["availability"] = "unavailable"
            base["reason"] = "No persisted schedule run found for the selected scope."
            base["metrics"] = {
                "schedule_run_id": None,
                "recommended_strategy_key": None,
                "alternative_count": None,
                "impact_comparison_count": None,
            }
            return base

        alt_rows = db.scalars(
            select(ScheduleAlternative)
            .where(ScheduleAlternative.schedule_run_id == run.id)
            .order_by(ScheduleAlternative.is_recommended.desc(), ScheduleAlternative.strategy_key.asc())
            .limit(20)
        ).all()
        comp_rows = db.scalars(
            select(BusinessImpactComparison)
            .where(
                BusinessImpactComparison.organization_id == organization_id,
                BusinessImpactComparison.schedule_run_id == run.id,
            )
            .order_by(BusinessImpactComparison.created_at.desc(), BusinessImpactComparison.id.desc())
            .limit(20)
        ).all()

        base["availability"] = "available"
        base["source_schedule_run_id"] = run.id
        base["name"] = run.name
        base["mode"] = run.mode
        base["status"] = run.status
        base["recommended_strategy_key"] = run.recommended_strategy_key
        base["metrics"] = {
            "schedule_run_id": run.id,
            "alternative_count": len(alt_rows),
            "impact_comparison_count": len(comp_rows),
            "alternatives": [
                {
                    "strategy_key": a.strategy_key,
                    "label": a.label,
                    "is_recommended": a.is_recommended,
                    "is_feasible": a.is_feasible,
                    "meets_deadline": a.meets_deadline,
                    "deadline_risk_level": a.deadline_risk_level,
                    "estimated_energy_kwh": _decimal_to_str(a.estimated_energy_kwh),
                    "estimated_peak_kw": _decimal_to_str(a.estimated_peak_kw),
                    "estimated_total_cost": _decimal_to_str(a.estimated_total_cost),
                    "currency_code": a.currency_code,
                }
                for a in alt_rows
            ],
            "impact_comparisons": [
                {
                    "baseline_label": c.baseline_label,
                    "recommended_label": c.recommended_label,
                    "currency_code": c.currency_code,
                    "estimated_cost_delta": _decimal_to_str(c.estimated_cost_delta),
                    "estimated_peak_kw_delta": _decimal_to_str(c.estimated_peak_kw_delta),
                    "estimated_downtime_min_delta": _decimal_to_str(c.estimated_downtime_min_delta),
                    "estimated_energy_kwh_delta": _decimal_to_str(c.estimated_energy_kwh_delta),
                    "is_realized_actual": False,
                }
                for c in comp_rows
            ],
        }
        return base

    # category == "disruption_impact"
    disrupt_conds: list[Any] = [
        GridDisruptionEvent.organization_id == organization_id,
        GridDisruptionEvent.facility_id == facility_id,
        GridDisruptionEvent.archived_at.is_(None),
    ]
    backup_conds: list[Any] = [
        BackupEnergyLog.organization_id == organization_id,
        BackupEnergyLog.facility_id == facility_id,
    ]
    downtime_conds: list[Any] = [
        DowntimeRecord.organization_id == organization_id,
        DowntimeRecord.facility_id == facility_id,
    ]
    if dataset_id is not None:
        disrupt_conds.append(GridDisruptionEvent.source_dataset_id == dataset_id)
        backup_conds.append(BackupEnergyLog.source_dataset_id == dataset_id)
        downtime_conds.append(DowntimeRecord.source_dataset_id == dataset_id)
    if period_start is not None:
        disrupt_conds.append(GridDisruptionEvent.started_at >= period_start)
        backup_conds.append(BackupEnergyLog.started_at >= period_start)
        downtime_conds.append(DowntimeRecord.started_at >= period_start)
    if period_end is not None:
        disrupt_conds.append(GridDisruptionEvent.started_at <= period_end)
        backup_conds.append(BackupEnergyLog.started_at <= period_end)
        downtime_conds.append(DowntimeRecord.started_at <= period_end)

    disrupt_rows = db.scalars(
        select(GridDisruptionEvent).where(*disrupt_conds).limit(MAX_EXPORT_ROWS + 1)
    ).all()
    backup_rows = db.scalars(
        select(BackupEnergyLog).where(*backup_conds).limit(MAX_EXPORT_ROWS + 1)
    ).all()
    downtime_rows = db.scalars(
        select(DowntimeRecord).where(*downtime_conds).limit(MAX_EXPORT_ROWS + 1)
    ).all()

    if (
        len(disrupt_rows) > MAX_EXPORT_ROWS
        or len(backup_rows) > MAX_EXPORT_ROWS
        or len(downtime_rows) > MAX_EXPORT_ROWS
    ):
        raise PowerWiseAPIError(
            status_code=413,
            code="EXPORT_TOO_LARGE",
            message=(
                f"Persisted disruption records exceed the {MAX_EXPORT_ROWS}-row limit. "
                "Narrow period_start/period_end filters and retry."
            ),
        )

    if not disrupt_rows and not backup_rows and not downtime_rows:
        base["availability"] = "unavailable"
        base["reason"] = "No persisted disruption, backup energy, or downtime records found."
        base["metrics"] = {
            "disruption_event_count": None,
            "total_disruption_minutes": None,
            "backup_log_count": None,
            "total_backup_energy_kwh": None,
            "total_backup_cost": None,
            "downtime_record_count": None,
            "total_downtime_minutes": None,
            "total_lost_production_units": None,
        }
        return base

    base["availability"] = "available"
    base["metrics"] = {
        "disruption_event_count": len(disrupt_rows) if disrupt_rows else None,
        "total_disruption_minutes": _sum_decimals_or_none([r.duration_minutes for r in disrupt_rows]),
        "backup_log_count": len(backup_rows) if backup_rows else None,
        "total_backup_energy_kwh": _sum_decimals_or_none([r.energy_kwh for r in backup_rows]),
        "total_backup_cost": _sum_decimals_or_none([r.total_cost for r in backup_rows]),
        "downtime_record_count": len(downtime_rows) if downtime_rows else None,
        "total_downtime_minutes": _sum_decimals_or_none([r.duration_minutes for r in downtime_rows]),
        "total_lost_production_units": _sum_decimals_or_none(
            [r.lost_production_units for r in downtime_rows]
        ),
    }
    return base


def create_report(
    db: Session,
    ctx: OrganizationContext,
    payload: ReportCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ReportResponse:
    """Create an organization-scoped Report record from persisted data or supplied metadata."""
    org_id = ctx.organization.id
    facility, dataset, schedule_run = _validate_report_references(
        db,
        org_id,
        facility_id=payload.facility_id,
        dataset_id=payload.dataset_id,
        schedule_run_id=payload.schedule_run_id,
    )

    norm_start = _ensure_utc(payload.period_start) if payload.period_start is not None else None
    norm_end = _ensure_utc(payload.period_end) if payload.period_end is not None else None

    summary_payload: dict[str, Any] | None
    is_system_assembled = False
    if payload.summary_payload_json is not None:
        summary_payload = _stamp_custom_summary_payload(payload.summary_payload_json)
    elif payload.assemble_from_persisted:
        summary_payload = _assemble_persisted_summary(
            db,
            organization_id=org_id,
            facility_id=facility.id,
            category=payload.category,
            dataset_id=dataset.id if dataset is not None else None,
            schedule_run_id=schedule_run.id if schedule_run is not None else None,
            period_start=norm_start,
            period_end=norm_end,
        )
        is_system_assembled = True
    else:
        summary_payload = None

    now = utc_now()
    report = Report(
        organization_id=org_id,
        facility_id=facility.id,
        dataset_id=dataset.id if dataset is not None else None,
        schedule_run_id=schedule_run.id if schedule_run is not None else None,
        created_by_user_id=ctx.user.id,
        title=payload.title,
        category=payload.category,
        format=payload.format,
        period_start=norm_start,
        period_end=norm_end,
        filters_json=payload.filters_json,
        summary_payload_json=summary_payload,
        storage_ref=None,
        generated_at=now,
    )
    db.add(report)
    try:
        db.flush()
        record_audit_event(
            db,
            action="report.created",
            entity_type="report",
            entity_id=report.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Report created.",
            changes_json={
                "category": report.category,
                "format": report.format,
                "dataset_id": report.dataset_id,
                "schedule_run_id": report.schedule_run_id,
                "assembled_from_persisted": is_system_assembled,
                "provenance": "system_assembled"
                if is_system_assembled
                else ("user_provided" if summary_payload is not None else "none"),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PowerWiseAPIError(
            status_code=409,
            code="REPORT_CONFLICT",
            message="Report could not be created due to a conflicting or invalid reference.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return serialize_report(report)


def list_reports(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    category: str | None = None,
    format_filter: str | None = None,
    dataset_id: str | None = None,
    schedule_run_id: str | None = None,
    include_archived: bool = False,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[ReportResponse], PaginationMeta]:
    """List paginated reports strictly scoped to organization_id."""
    norm_start, norm_end = _validate_date_range(start_at, end_at)
    if facility_id is not None:
        get_org_scoped_resource(
            db,
            Facility,
            facility_id,
            organization_id,
            resource_name="Facility",
            allow_archived=True,
        )

    conditions: list[Any] = [Report.organization_id == organization_id]
    if not include_archived:
        conditions.append(Report.archived_at.is_(None))
    if facility_id is not None:
        conditions.append(Report.facility_id == facility_id)
    if category is not None:
        conditions.append(Report.category == category)
    if format_filter is not None:
        conditions.append(Report.format == format_filter)
    if dataset_id is not None:
        conditions.append(Report.dataset_id == dataset_id)
    if schedule_run_id is not None:
        conditions.append(Report.schedule_run_id == schedule_run_id)
    if norm_start is not None:
        conditions.append(Report.generated_at >= norm_start)
    if norm_end is not None:
        conditions.append(Report.generated_at <= norm_end)

    total = int(db.scalar(select(func.count(Report.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(Report)
        .where(*conditions)
        .order_by(Report.generated_at.desc(), Report.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_report(r) for r in rows], build_pagination_meta(page, page_size, total)


def get_report(
    db: Session,
    organization_id: str,
    report_id: str,
    *,
    include_archived: bool = False,
) -> ReportResponse:
    """Retrieve a single report strictly scoped to organization_id."""
    report = get_org_scoped_resource(
        db,
        Report,
        report_id,
        organization_id,
        resource_name="Report",
        allow_archived=include_archived,
    )
    return serialize_report(report)


def update_report(
    db: Session,
    ctx: OrganizationContext,
    report_id: str,
    payload: ReportUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ReportResponse:
    """Update permitted metadata on a non-archived Report inside the caller's organization."""
    org_id = ctx.organization.id
    report = get_org_scoped_resource(
        db,
        Report,
        report_id,
        org_id,
        resource_name="Report",
        allow_archived=True,
    )
    if report.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="REPORT_ARCHIVED",
            message="Archived reports are immutable and cannot be modified.",
        )

    fields_set = payload.model_fields_set
    effective_start = (
        _ensure_utc(payload.period_start)
        if "period_start" in fields_set and payload.period_start is not None
        else (None if "period_start" in fields_set else report.period_start)
    )
    effective_end = (
        _ensure_utc(payload.period_end)
        if "period_end" in fields_set and payload.period_end is not None
        else (None if "period_end" in fields_set else report.period_end)
    )
    _validate_date_range(effective_start, effective_end)

    changed_fields: list[str] = []
    for field_name in sorted(fields_set):
        new_value = getattr(payload, field_name)
        if field_name in ("period_start", "period_end") and new_value is not None:
            new_value = _ensure_utc(new_value)
        elif field_name == "summary_payload_json" and new_value is not None:
            new_value = _stamp_custom_summary_payload(new_value)
        if getattr(report, field_name) != new_value:
            setattr(report, field_name, new_value)
            changed_fields.append(field_name)

    if not changed_fields:
        return serialize_report(report)

    previous_storage_ref = report.storage_ref
    invalidated_stored_export = False
    if previous_storage_ref and any(f in _CONTENT_INVALIDATING_FIELDS for f in changed_fields):
        report.storage_ref = None
        invalidated_stored_export = True

    report.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="report.updated",
            entity_type="report",
            entity_id=report.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=report.facility_id,
            summary="Report metadata updated.",
            changes_json={
                "updated_fields": changed_fields,
                "invalidated_stored_export": invalidated_stored_export,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PowerWiseAPIError(
            status_code=409,
            code="REPORT_CONFLICT",
            message="Report update conflicted with existing data constraints.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    if invalidated_stored_export and previous_storage_ref:
        settings = get_settings()
        old_path = resolve_stored_export_path(
            settings.upload_dir,
            previous_storage_ref,
            expected_org_id=org_id,
            expected_report_id=report.id,
        )
        cleanup_file(old_path)

    return serialize_report(report)


def archive_report(
    db: Session,
    ctx: OrganizationContext,
    report_id: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ReportResponse:
    """Soft-archive a Report without deleting historical metadata or audit records."""
    org_id = ctx.organization.id
    report = get_org_scoped_resource(
        db,
        Report,
        report_id,
        org_id,
        resource_name="Report",
        allow_archived=True,
    )
    if report.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="REPORT_ALREADY_ARCHIVED",
            message="This report is already archived.",
        )

    now = utc_now()
    report.archived_at = now
    report.updated_at = now
    try:
        record_audit_event(
            db,
            action="report.archived",
            entity_type="report",
            entity_id=report.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=report.facility_id,
            summary="Report soft-archived; historical record preserved.",
            changes_json={"archived_at": now.isoformat()},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return serialize_report(report)


def _check_byte_limit(size_bytes: int) -> None:
    if size_bytes > MAX_EXPORT_BYTES:
        raise PowerWiseAPIError(
            status_code=413,
            code="EXPORT_TOO_LARGE",
            message=f"Generated report export exceeds the {MAX_EXPORT_BYTES}-byte limit.",
        )


def _build_csv_rows_for_report(
    db: Session,
    report: Report,
) -> tuple[list[str], list[list[Any]]]:
    """Build bounded CSV headers and rows strictly from persisted summary or verified child rows."""
    summary = report.summary_payload_json if isinstance(report.summary_payload_json, dict) else None
    is_system_summary = bool(summary and summary.get("provenance") == "system_assembled")

    if report.category == "forecast" and is_system_summary and summary and summary.get("source_forecast_run_id"):
        run_id = str(summary["source_forecast_run_id"])
        run = db.scalar(
            select(ForecastRun).where(
                ForecastRun.id == run_id,
                ForecastRun.organization_id == report.organization_id,
                ForecastRun.facility_id == report.facility_id,
            )
        )
        if run is not None:
            points = db.scalars(
                select(ForecastPoint)
                .where(ForecastPoint.forecast_run_id == run.id)
                .order_by(ForecastPoint.step_index.asc())
                .limit(MAX_EXPORT_ROWS + 1)
            ).all()
            if len(points) > MAX_EXPORT_ROWS:
                raise PowerWiseAPIError(
                    status_code=413,
                    code="EXPORT_TOO_LARGE",
                    message=f"Forecast export exceeds the {MAX_EXPORT_ROWS}-row limit.",
                )
            if points:
                headers = [
                    "step_index",
                    "target_timestamp",
                    "predicted_value",
                    "lower_bound",
                    "upper_bound",
                    "is_peak_risk",
                    "peak_risk_level",
                ]
                rows = [
                    [
                        p.step_index,
                        _dt_to_iso(p.target_timestamp),
                        _decimal_to_str(p.predicted_value),
                        _decimal_to_str(p.lower_bound),
                        _decimal_to_str(p.upper_bound),
                        p.is_peak_risk,
                        p.peak_risk_level,
                    ]
                    for p in points
                ]
                return headers, rows

    if report.category == "anomaly" and is_system_summary and summary and summary.get("source_anomaly_run_id"):
        run_id = str(summary["source_anomaly_run_id"])
        run = db.scalar(
            select(AnomalyRun).where(
                AnomalyRun.id == run_id,
                AnomalyRun.organization_id == report.organization_id,
                AnomalyRun.facility_id == report.facility_id,
            )
        )
        if run is not None:
            events = db.scalars(
                select(AnomalyEvent)
                .where(
                    AnomalyEvent.organization_id == report.organization_id,
                    AnomalyEvent.anomaly_run_id == run.id,
                )
                .order_by(AnomalyEvent.detected_at.asc(), AnomalyEvent.id.asc())
                .limit(MAX_EXPORT_ROWS + 1)
            ).all()
            if len(events) > MAX_EXPORT_ROWS:
                raise PowerWiseAPIError(
                    status_code=413,
                    code="EXPORT_TOO_LARGE",
                    message=f"Anomaly export exceeds the {MAX_EXPORT_ROWS}-row limit.",
                )
            if events:
                headers = [
                    "detected_at",
                    "metric_name",
                    "observed_value",
                    "expected_value",
                    "deviation_score",
                    "deviation_pct",
                    "severity",
                    "direction",
                    "classification",
                ]
                rows = [
                    [
                        _dt_to_iso(e.detected_at),
                        e.metric_name,
                        _decimal_to_str(e.observed_value),
                        _decimal_to_str(e.expected_value),
                        _decimal_to_str(e.deviation_score),
                        _decimal_to_str(e.deviation_pct),
                        e.severity,
                        e.direction,
                        e.classification,
                    ]
                    for e in events
                ]
                return headers, rows

    if report.category == "production":
        run_id = report.schedule_run_id or (
            str(summary["source_schedule_run_id"])
            if is_system_summary and summary and summary.get("source_schedule_run_id")
            else None
        )
        if run_id is not None:
            run = db.scalar(
                select(ScheduleRun).where(
                    ScheduleRun.id == run_id,
                    ScheduleRun.organization_id == report.organization_id,
                    ScheduleRun.facility_id == report.facility_id,
                )
            )
            if run is not None:
                alts = db.scalars(
                    select(ScheduleAlternative)
                    .where(ScheduleAlternative.schedule_run_id == run.id)
                    .order_by(
                        ScheduleAlternative.is_recommended.desc(),
                        ScheduleAlternative.strategy_key.asc(),
                    )
                    .limit(MAX_EXPORT_ROWS + 1)
                ).all()
                if len(alts) > MAX_EXPORT_ROWS:
                    raise PowerWiseAPIError(
                        status_code=413,
                        code="EXPORT_TOO_LARGE",
                        message=f"Production report export exceeds the {MAX_EXPORT_ROWS}-row limit.",
                    )
                if alts:
                    headers = [
                        "strategy_key",
                        "label",
                        "is_recommended",
                        "is_feasible",
                        "meets_deadline",
                        "deadline_risk_level",
                        "estimated_energy_kwh",
                        "estimated_peak_kw",
                        "estimated_total_cost",
                        "currency_code",
                    ]
                    rows = [
                        [
                            a.strategy_key,
                            a.label,
                            a.is_recommended,
                            a.is_feasible,
                            a.meets_deadline,
                            a.deadline_risk_level,
                            _decimal_to_str(a.estimated_energy_kwh),
                            _decimal_to_str(a.estimated_peak_kw),
                            _decimal_to_str(a.estimated_total_cost),
                            a.currency_code,
                        ]
                        for a in alts
                    ]
                    return headers, rows

    # Fallback: flatten persisted summary metrics into key/value rows with explicit provenance.
    headers = ["report_id", "category", "metric", "value", "availability", "provenance", "generated_at"]
    availability = str(summary.get("availability", "unknown")) if summary else "unavailable"
    provenance = str(summary.get("provenance", "unknown")) if summary else "none"
    gen_iso = _dt_to_iso(report.generated_at)
    metrics = summary.get("metrics") if summary and isinstance(summary.get("metrics"), dict) else None

    rows: list[list[Any]] = []
    if metrics:
        for key, val in sorted(metrics.items()):
            rows.append([report.id, report.category, key, val, availability, provenance, gen_iso])
    elif summary:
        for key, val in sorted(summary.items()):
            rows.append([report.id, report.category, key, val, availability, provenance, gen_iso])
    else:
        rows.append([report.id, report.category, "summary", None, "unavailable", "none", gen_iso])

    if len(rows) > MAX_EXPORT_ROWS:
        raise PowerWiseAPIError(
            status_code=413,
            code="EXPORT_TOO_LARGE",
            message=f"Report export exceeds the {MAX_EXPORT_ROWS}-row limit.",
        )
    return headers, rows


def _render_report_bytes(
    db: Session,
    report: Report,
    export_format: SupportedExportFormat,
) -> tuple[bytes, str, int | None]:
    """Serialize report content into bounded UTF-8 CSV or JSON bytes."""
    summary = report.summary_payload_json if isinstance(report.summary_payload_json, dict) else None
    if export_format == "json":
        doc: dict[str, Any] = {
            "report_id": report.id,
            "organization_id": report.organization_id,
            "facility_id": report.facility_id,
            "dataset_id": report.dataset_id,
            "schedule_run_id": report.schedule_run_id,
            "title": report.title,
            "category": report.category,
            "format": report.format,
            "period_start": _dt_to_iso(report.period_start),
            "period_end": _dt_to_iso(report.period_end),
            "generated_at": _dt_to_iso(report.generated_at),
            "filters": report.filters_json,
            "summary": report.summary_payload_json,
            "data_origin": _resolve_export_data_origin(summary),
        }
        raw = json.dumps(doc, default=_json_default, ensure_ascii=False, indent=2).encode("utf-8")
        _check_byte_limit(len(raw))
        return raw, "application/json; charset=utf-8", None

    headers, rows = _build_csv_rows_for_report(db, report)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([_neutralize_csv_value(h) for h in headers])
    byte_estimate = buf.tell()
    for row in rows:
        encoded_row = [_neutralize_csv_value(cell) for cell in row]
        writer.writerow(encoded_row)
        # Check size incrementally while building CSV to bound memory.
        current_pos = buf.tell()
        if current_pos > MAX_EXPORT_BYTES:
            raise PowerWiseAPIError(
                status_code=413,
                code="EXPORT_TOO_LARGE",
                message=f"Generated CSV export exceeds the {MAX_EXPORT_BYTES}-byte limit.",
            )
        byte_estimate = current_pos

    raw = buf.getvalue().encode("utf-8")
    _check_byte_limit(max(len(raw), byte_estimate))
    return raw, "text/csv; charset=utf-8", len(rows)


def _normalize_export_format(
    requested_format: str | None,
    report_format: str,
) -> SupportedExportFormat:
    if requested_format is None:
        return _default_export_format_for_report(report_format)
    cleaned = requested_format.strip().lower()
    if cleaned not in _SUPPORTED_EXPORT_FORMATS:
        raise PowerWiseAPIError(
            status_code=400,
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=(
                f"Export format '{cleaned}' is not supported by the backend exporter. "
                "Allowed: csv, json."
            ),
        )
    return cleaned  # type: ignore[return-value]


def export_report_content(
    db: Session,
    ctx: OrganizationContext,
    report_id: str,
    *,
    export_format: str | None = None,
    include_archived: bool = False,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[bytes, str, str]:
    """Generate (or safely read matching stored) bounded report export bytes and audit the export.

    Returns (content_bytes, media_type, safe_filename).
    Records audit event only after content generation/read succeeds.
    """
    org_id = ctx.organization.id
    report = get_org_scoped_resource(
        db,
        Report,
        report_id,
        org_id,
        resource_name="Report",
        allow_archived=include_archived,
    )
    resolved_fmt = _normalize_export_format(export_format, report.format)
    safe_filename = build_safe_export_filename(report.category, report.id, resolved_fmt)

    settings = get_settings()
    content: bytes | None = None
    media_type = "text/csv; charset=utf-8" if resolved_fmt == "csv" else "application/json; charset=utf-8"
    row_count: int | None = None
    served_from_storage = False

    stored_fmt = infer_stored_export_format(report.storage_ref)
    if stored_fmt == resolved_fmt and report.storage_ref:
        candidate = resolve_stored_export_path(
            settings.upload_dir,
            report.storage_ref,
            expected_org_id=org_id,
            expected_report_id=report.id,
        )
        if candidate is not None and candidate.is_file():
            try:
                file_size = candidate.stat().st_size
                _check_byte_limit(file_size)
                content = candidate.read_bytes()
                _check_byte_limit(len(content))
                served_from_storage = True
            except PowerWiseAPIError:
                raise
            except OSError as exc:
                raise PowerWiseAPIError(
                    status_code=500,
                    code="EXPORT_READ_FAILED",
                    message="Unable to read stored report export file.",
                ) from exc

    if content is None:
        content, media_type, row_count = _render_report_bytes(db, report, resolved_fmt)

    try:
        record_audit_event(
            db,
            action="report.exported",
            entity_type="report",
            entity_id=report.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=report.facility_id,
            summary="Report exported.",
            changes_json={
                "export_format": resolved_fmt,
                "filename": safe_filename,
                "size_bytes": len(content),
                "row_count": row_count,
                "served_from_storage": served_from_storage,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return content, media_type, safe_filename


def generate_and_store_report_export(
    db: Session,
    ctx: OrganizationContext,
    report_id: str,
    *,
    export_format: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ReportExportMetadataResponse:
    """Render and atomically store a bounded CSV/JSON export file for a non-archived Report."""
    org_id = ctx.organization.id
    report = get_org_scoped_resource(
        db,
        Report,
        report_id,
        org_id,
        resource_name="Report",
        allow_archived=True,
    )
    if report.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="REPORT_ARCHIVED",
            message="Cannot generate and store an export file for an archived report.",
        )

    resolved_fmt = _normalize_export_format(export_format, report.format)
    content, media_type, row_count = _render_report_bytes(db, report, resolved_fmt)

    settings = get_settings()
    final_path, relative_ref = build_report_storage_path(
        settings.upload_dir,
        org_id,
        report.id,
        resolved_fmt,
    )
    safe_filename = build_safe_export_filename(report.category, report.id, resolved_fmt)

    previous_storage_ref = report.storage_ref
    same_path_overwrite = previous_storage_ref == relative_ref
    staged_path: Path | None = None
    backup_path: Path | None = None
    promoted = False
    try:
        final_path.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(
            dir=final_path.parent,
            prefix=".tmp_export_",
            suffix=f".{resolved_fmt}",
        )
        staged_path = Path(raw_tmp)
        with os.fdopen(fd, "wb") as tmp_file:
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        # Stage DB updates & validate constraints before touching the existing export file.
        now = utc_now()
        report.storage_ref = relative_ref
        report.updated_at = now
        db.flush()

        record_audit_event(
            db,
            action="report.export_stored",
            entity_type="report",
            entity_id=report.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=report.facility_id,
            summary="Report export snapshot generated and stored.",
            changes_json={
                "export_format": resolved_fmt,
                "filename": safe_filename,
                "size_bytes": len(content),
                "row_count": row_count,
                "replaced_previous_export": bool(previous_storage_ref),
                "replaced_format_changed": bool(previous_storage_ref and not same_path_overwrite),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )

        # Back up the previous file on same-format overwrite so commit failure restores it cleanly.
        if same_path_overwrite and final_path.is_file():
            bak_fd, raw_bak = tempfile.mkstemp(
                dir=final_path.parent,
                prefix=".tmp_bak_",
                suffix=f".{resolved_fmt}",
            )
            os.close(bak_fd)
            backup_path = Path(raw_bak)
            shutil.copy2(final_path, backup_path)

        os.replace(staged_path, final_path)
        staged_path = None
        promoted = True

        db.commit()
    except IntegrityError as exc:
        db.rollback()
        cleanup_file(staged_path)
        if promoted:
            if backup_path is not None and backup_path.exists():
                try:
                    os.replace(backup_path, final_path)
                    backup_path = None
                except OSError:
                    cleanup_file(backup_path)
            else:
                cleanup_file(final_path)
        else:
            cleanup_file(backup_path)
        raise PowerWiseAPIError(
            status_code=409,
            code="REPORT_CONFLICT",
            message="Report export metadata could not be updated due to a database conflict.",
        ) from exc
    except OSError as exc:
        db.rollback()
        cleanup_file(staged_path)
        if promoted:
            if backup_path is not None and backup_path.exists():
                try:
                    os.replace(backup_path, final_path)
                    backup_path = None
                except OSError:
                    cleanup_file(backup_path)
            else:
                cleanup_file(final_path)
        else:
            cleanup_file(backup_path)
        raise PowerWiseAPIError(
            status_code=500,
            code="EXPORT_STORAGE_FAILED",
            message="Unable to persist report export file.",
        ) from exc
    except Exception:
        db.rollback()
        cleanup_file(staged_path)
        if promoted:
            if backup_path is not None and backup_path.exists():
                try:
                    os.replace(backup_path, final_path)
                    backup_path = None
                except OSError:
                    cleanup_file(backup_path)
            else:
                cleanup_file(final_path)
        else:
            cleanup_file(backup_path)
        raise
    else:
        cleanup_file(backup_path)

    # Clean up the superseded cross-format file ONLY after db.commit() has succeeded.
    if previous_storage_ref and not same_path_overwrite:
        old_path = resolve_stored_export_path(
            settings.upload_dir,
            previous_storage_ref,
            expected_org_id=org_id,
            expected_report_id=report.id,
        )
        if old_path is not None and old_path != final_path:
            cleanup_file(old_path)

    return ReportExportMetadataResponse(
        report=serialize_report(report),
        export_format=resolved_fmt,
        filename=safe_filename,
        content_type=media_type,
        size_bytes=len(content),
        row_count=row_count,
        generated_at=report.updated_at,
    )
