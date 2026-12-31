"""Organization-scoped dataset management and ingestion services (Phase 4.3.3).

Reuses Phase 4.2 Dataset and DatasetUploadHistory ORM models, Phase 4.3.1 tenant
isolation, and append-only AuditLog entries. Never hard-deletes historical energy
records or upload history; deletion soft-archives the dataset.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dependencies import (
    OrganizationContext,
    get_org_scoped_resource,
)
from app.core.errors import PowerWiseAPIError
from app.models.base import DATASET_CATEGORIES, REVIEW_STATUSES, utc_now
from app.models.energy import (
    Dataset,
    DatasetUploadHistory,
    ElectricityTariff,
    EnergyRecord,
    EnergySource,
    Equipment,
    ProductionShift,
)
from app.models.identity import Facility
from app.models.production import ProductionOrder
from app.schemas.common import PaginationMeta
from app.schemas.dataset import (
    DatasetIngestRequest,
    DatasetIngestResponse,
    DatasetMappingUpdateRequest,
    DatasetQualitySummaryResponse,
    DatasetResponse,
    DatasetUpdateRequest,
    DatasetUploadHistoryResponse,
)
from app.services.auth_service import record_audit_event
from app.services.csv_ingestion import (
    build_storage_path,
    cleanup_file,
    evaluate_mapping_readiness,
    iter_energy_records_from_csv,
    promote_staged_file,
    resolve_source_energy_unit,
    stream_upload_to_staging,
    validate_csv_file,
    validate_mapping_against_headers,
)
from app.services.organization_service import build_pagination_meta

INGEST_BATCH_SIZE = 500
MAX_ROW_ERROR_SAMPLES = 50


def _count_imported_records(db: Session, organization_id: str, dataset_id: str) -> int:
    return int(
        db.scalar(
            select(func.count(EnergyRecord.id)).where(
                EnergyRecord.organization_id == organization_id,
                EnergyRecord.dataset_id == dataset_id,
            )
        )
        or 0
    )


def _max_existing_row_index(db: Session, organization_id: str, dataset_id: str) -> int | None:
    max_idx = db.scalar(
        select(func.max(EnergyRecord.row_index)).where(
            EnergyRecord.organization_id == organization_id,
            EnergyRecord.dataset_id == dataset_id,
        )
    )
    return int(max_idx) if max_idx is not None else None


def _lookup_existing_record_hashes(
    db: Session,
    organization_id: str,
    dataset_id: str,
    batch_rows: list[dict[str, Any]],
) -> set[str]:
    """Query existing record_hash values for one bounded batch without loading the table.

    Uses the existing composite index (dataset_id, recorded_at) to bound the scan
    because record_hash incorporates recorded_at.isoformat(), so any matching hash
    must fall inside the batch's [min_recorded_at, max_recorded_at] window.
    """
    if not batch_rows:
        return set()
    batch_hashes = [fields["record_hash"] for fields in batch_rows]
    timestamps = [fields["recorded_at"] for fields in batch_rows]
    existing = db.scalars(
        select(EnergyRecord.record_hash).where(
            EnergyRecord.organization_id == organization_id,
            EnergyRecord.dataset_id == dataset_id,
            EnergyRecord.recorded_at >= min(timestamps),
            EnergyRecord.recorded_at <= max(timestamps),
            EnergyRecord.record_hash.in_(batch_hashes),
        )
    ).all()
    return {h for h in existing if h is not None}


def _flush_energy_record_batch(
    db: Session,
    *,
    organization_id: str,
    facility_id: str,
    dataset_id: str,
    req: DatasetIngestRequest,
    batch_rows: list[dict[str, Any]],
    next_row_index: int,
    min_time: Any,
    max_time: Any,
) -> tuple[int, int, int, Any, Any]:
    """Deduplicate one bounded batch against DB (including prior flushed batches) and flush."""
    existing_hashes = _lookup_existing_record_hashes(
        db,
        organization_id,
        dataset_id,
        batch_rows,
    )
    imported_delta = 0
    dup_delta = 0
    for fields in batch_rows:
        if fields["record_hash"] in existing_hashes:
            dup_delta += 1
            continue
        rec = EnergyRecord(
            organization_id=organization_id,
            facility_id=facility_id,
            dataset_id=dataset_id,
            equipment_id=req.equipment_id,
            shift_id=req.shift_id,
            energy_source_id=req.energy_source_id,
            tariff_id=req.tariff_id,
            production_order_ref_id=req.production_order_ref_id,
            row_index=next_row_index,
            **fields,
        )
        next_row_index += 1
        db.add(rec)
        imported_delta += 1

        recorded_at = fields["recorded_at"]
        if min_time is None or recorded_at < min_time:
            min_time = recorded_at
        if max_time is None or recorded_at > max_time:
            max_time = recorded_at

    if imported_delta > 0:
        # Flush so subsequent batches inside the same transaction detect cross-batch duplicates.
        db.flush()
    return imported_delta, dup_delta, next_row_index, min_time, max_time


def serialize_dataset(ds: Dataset) -> DatasetResponse:
    """Serialize a Dataset ORM instance without exposing server filesystem paths."""
    return DatasetResponse(
        id=ds.id,
        organization_id=ds.organization_id,
        facility_id=ds.facility_id,
        uploaded_by_user_id=ds.uploaded_by_user_id,
        name=ds.name,
        source_filename=ds.source_filename,
        category=ds.category,
        review_status=ds.review_status,
        energy_unit=ds.energy_unit,
        record_count=ds.record_count,
        column_schema_json=ds.column_schema_json,
        column_mapping_json=ds.column_mapping_json,
        validation_summary_json=ds.validation_summary_json,
        period_start=ds.period_start,
        period_end=ds.period_end,
        is_active=ds.is_active,
        archived_at=ds.archived_at,
        created_at=ds.created_at,
        updated_at=ds.updated_at,
    )


def serialize_upload_history(entry: DatasetUploadHistory) -> DatasetUploadHistoryResponse:
    """Serialize a DatasetUploadHistory ORM instance."""
    return DatasetUploadHistoryResponse(
        id=entry.id,
        organization_id=entry.organization_id,
        facility_id=entry.facility_id,
        dataset_id=entry.dataset_id,
        uploaded_by_user_id=entry.uploaded_by_user_id,
        original_filename=entry.original_filename,
        file_size_bytes=entry.file_size_bytes,
        content_checksum=entry.content_checksum,
        upload_status=entry.upload_status,
        rows_total=entry.rows_total,
        rows_imported=entry.rows_imported,
        rows_rejected=entry.rows_rejected,
        error_summary_json=entry.error_summary_json,
        uploaded_at=entry.uploaded_at,
        created_at=entry.created_at,
    )


async def upload_csv_dataset(
    db: Session,
    ctx: OrganizationContext,
    *,
    facility_id: str,
    upload_file: UploadFile,
    category: str = "combined",
    dataset_name: str | None = None,
    energy_unit: str = "kWh",
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[DatasetResponse, DatasetUploadHistoryResponse]:
    """Stream, validate, store, and register a CSV dataset with atomic rollback cleanup."""
    if category not in DATASET_CATEGORIES:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATASET_CATEGORY",
            message=f"Invalid dataset category. Allowed: {', '.join(DATASET_CATEGORIES)}.",
        )
    if energy_unit not in ("kWh", "MWh", "GJ"):
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_ENERGY_UNIT",
            message="Invalid energy unit. Allowed: kWh, MWh, GJ.",
        )

    # Reject missing, cross-tenant, or archived facilities before writing any file bytes.
    facility = get_org_scoped_resource(
        db,
        Facility,
        facility_id,
        ctx.organization.id,
        resource_name="Facility",
        allow_archived=False,
    )

    settings = get_settings()
    staged_path: Path | None = None
    final_path: Path | None = None
    try:
        staged_path, original_filename, file_size_bytes, checksum = await stream_upload_to_staging(
            upload_file,
            upload_dir=settings.upload_dir,
            max_upload_size_bytes=settings.max_upload_size_bytes,
        )
        parsed = validate_csv_file(staged_path, category=category)
        validation_summary = parsed["validation_summary"]
        clean_name = (dataset_name or "").strip() or original_filename
        if len(clean_name) > 200:
            clean_name = clean_name[:200]

        now = utc_now()
        dataset = Dataset(
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            uploaded_by_user_id=ctx.user.id,
            name=clean_name,
            source_filename=original_filename,
            category=category,
            review_status="pending_review",
            energy_unit=energy_unit,
            record_count=parsed["record_count"],
            column_schema_json=parsed["headers"],
            column_mapping_json=parsed["column_mapping"],
            validation_summary_json=validation_summary,
            period_start=parsed["period_start"],
            period_end=parsed["period_end"],
            is_active=True,
        )
        db.add(dataset)
        db.flush()

        # Upload status is honestly 'validated' because full EnergyRecord row ingestion is not run in Phase 4.3.3.
        upload_entry = DatasetUploadHistory(
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            dataset_id=dataset.id,
            uploaded_by_user_id=ctx.user.id,
            original_filename=original_filename,
            file_size_bytes=file_size_bytes,
            content_checksum=checksum,
            upload_status="validated",
            rows_total=parsed["record_count"],
            rows_imported=0,
            rows_rejected=parsed["invalid_record_count"],
            error_summary_json={
                "status": validation_summary["status"],
                "issues": validation_summary["issues"],
                "missingRequiredColumns": validation_summary["missingRequiredColumns"],
            },
            uploaded_at=now,
        )
        db.add(upload_entry)
        db.flush()

        final_path = build_storage_path(
            settings.upload_dir,
            ctx.organization.id,
            dataset.id,
            upload_entry.id,
        )
        promote_staged_file(staged_path, final_path)
        staged_path = None

        record_audit_event(
            db,
            action="dataset.uploaded",
            entity_type="dataset",
            entity_id=dataset.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=facility.id,
            summary="CSV dataset uploaded and validated.",
            changes_json={
                "category": category,
                "record_count": parsed["record_count"],
                "file_size_bytes": file_size_bytes,
                "validation_status": validation_summary["status"],
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
        return serialize_dataset(dataset), serialize_upload_history(upload_entry)
    except Exception:
        db.rollback()
        cleanup_file(staged_path)
        cleanup_file(final_path)
        raise


def list_datasets(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    category: str | None = None,
    review_status: str | None = None,
    include_archived: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[DatasetResponse], PaginationMeta]:
    """List datasets scoped strictly to organization_id."""
    if category is not None and category not in DATASET_CATEGORIES:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATASET_CATEGORY",
            message=f"Invalid dataset category. Allowed: {', '.join(DATASET_CATEGORIES)}.",
        )
    if review_status is not None and review_status not in REVIEW_STATUSES:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_REVIEW_STATUS",
            message=f"Invalid review status. Allowed: {', '.join(REVIEW_STATUSES)}.",
        )
    if facility_id is not None:
        get_org_scoped_resource(
            db,
            Facility,
            facility_id,
            organization_id,
            resource_name="Facility",
            allow_archived=True,
        )

    conditions = [Dataset.organization_id == organization_id]
    if not include_archived:
        conditions.append(Dataset.archived_at.is_(None))
    if facility_id is not None:
        conditions.append(Dataset.facility_id == facility_id)
    if category is not None:
        conditions.append(Dataset.category == category)
    if review_status is not None:
        conditions.append(Dataset.review_status == review_status)

    total = int(db.scalar(select(func.count(Dataset.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    stmt = (
        select(Dataset)
        .where(*conditions)
        .order_by(Dataset.created_at.desc(), Dataset.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = db.scalars(stmt).all()
    return [serialize_dataset(ds) for ds in rows], build_pagination_meta(page, page_size, total)


def get_dataset(
    db: Session,
    organization_id: str,
    dataset_id: str,
    *,
    include_archived: bool = False,
) -> DatasetResponse:
    """Retrieve a single dataset strictly scoped to organization_id."""
    ds = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        organization_id,
        resource_name="Dataset",
        allow_archived=include_archived,
    )
    return serialize_dataset(ds)


def update_dataset(
    db: Session,
    ctx: OrganizationContext,
    dataset_id: str,
    payload: DatasetUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> DatasetResponse:
    """Update permitted dataset metadata with readiness gating for ready_for_analysis."""
    ds = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        ctx.organization.id,
        resource_name="Dataset",
        allow_archived=False,
    )

    fields_set = payload.model_fields_set
    target_category = payload.category if "category" in fields_set else ds.category
    imported_count = _count_imported_records(db, ctx.organization.id, ds.id)
    updated_summary: dict[str, Any] | None = None

    if "category" in fields_set and payload.category != ds.category:
        base_summary = dict(ds.validation_summary_json or {})
        readiness = evaluate_mapping_readiness(
            target_category,
            ds.column_mapping_json or {},
            ds.record_count,
            base_summary.get("validRecordCount"),
            imported_record_count=imported_count,
        )
        base_summary.update(readiness)
        updated_summary = base_summary

    effective_summary = updated_summary if updated_summary is not None else (ds.validation_summary_json or {})
    target_review_status = payload.review_status if "review_status" in fields_set else ds.review_status

    if target_review_status == "ready_for_analysis":
        if imported_count <= 0:
            raise PowerWiseAPIError(
                status_code=409,
                code="DATASET_NOT_READY_FOR_ANALYSIS",
                message="Rows must be imported into energy records before approving for analysis.",
            )
        if not bool(effective_summary.get("mappingComplete")) or not bool(effective_summary.get("analysisReady")):
            raise PowerWiseAPIError(
                status_code=409,
                code="DATASET_NOT_READY_FOR_ANALYSIS",
                message=effective_summary.get("readinessReason")
                or "Resolve dataset validation issues before approving for analysis.",
            )

    changed_fields: list[str] = []
    for field_name in sorted(fields_set):
        new_value = getattr(payload, field_name)
        if getattr(ds, field_name) != new_value:
            setattr(ds, field_name, new_value)
            changed_fields.append(field_name)

    if updated_summary is not None:
        ds.validation_summary_json = updated_summary
        if not effective_summary.get("analysisReady") and ds.review_status == "ready_for_analysis":
            ds.review_status = "pending_review"
            if "review_status" not in changed_fields:
                changed_fields.append("review_status")

    if not changed_fields:
        return serialize_dataset(ds)

    ds.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="dataset.updated",
            entity_type="dataset",
            entity_id=ds.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=ds.facility_id,
            summary="Dataset metadata updated.",
            changes_json={"updated_fields": sorted(changed_fields)},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_dataset(ds)


def _find_latest_stored_upload_and_path(
    db: Session,
    organization_id: str,
    dataset_id: str,
) -> tuple[DatasetUploadHistory, Path] | None:
    uploads = db.scalars(
        select(DatasetUploadHistory)
        .where(
            DatasetUploadHistory.organization_id == organization_id,
            DatasetUploadHistory.dataset_id == dataset_id,
        )
        .order_by(DatasetUploadHistory.uploaded_at.desc(), DatasetUploadHistory.id.desc())
    ).all()
    if not uploads:
        return None
    settings = get_settings()
    for entry in uploads:
        try:
            candidate = build_storage_path(
                settings.upload_dir,
                organization_id,
                dataset_id,
                entry.id,
            )
        except PowerWiseAPIError:
            continue
        if candidate.exists():
            return entry, candidate
    return None


def update_dataset_mapping(
    db: Session,
    ctx: OrganizationContext,
    dataset_id: str,
    payload: DatasetMappingUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> DatasetResponse:
    """Validate and update the dataset's 18-role CSV column mapping and re-validate quality."""
    ds = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        ctx.organization.id,
        resource_name="Dataset",
        allow_archived=False,
    )
    headers = list(ds.column_schema_json or [])
    if not headers:
        raise PowerWiseAPIError(
            status_code=409,
            code="DATASET_HEADERS_MISSING",
            message="This dataset does not have stored CSV headers available for remapping.",
        )

    raw_mapping = payload.column_mapping.model_dump()
    validated_mapping = validate_mapping_against_headers(raw_mapping, headers)
    imported_count = _count_imported_records(db, ctx.organization.id, ds.id)

    stored_ref = _find_latest_stored_upload_and_path(db, ctx.organization.id, ds.id)
    stored_file = stored_ref[1] if stored_ref is not None else None
    if stored_file is not None:
        revalidated = validate_csv_file(
            stored_file,
            category=ds.category,
            mapping_override=validated_mapping,
        )
        new_summary = revalidated["validation_summary"]
        readiness = evaluate_mapping_readiness(
            ds.category,
            validated_mapping,
            revalidated["record_count"],
            revalidated["valid_record_count"],
            imported_record_count=imported_count,
        )
        new_summary.update(readiness)
        ds.record_count = revalidated["record_count"]
        ds.period_start = revalidated["period_start"]
        ds.period_end = revalidated["period_end"]
    else:
        new_summary = dict(ds.validation_summary_json or {})
        readiness = evaluate_mapping_readiness(
            ds.category,
            validated_mapping,
            ds.record_count,
            new_summary.get("validRecordCount"),
            imported_record_count=imported_count,
        )
        new_summary.update(readiness)
        if readiness["missingRequiredColumns"]:
            new_summary["status"] = "issues_detected"

    ds.column_mapping_json = validated_mapping
    ds.validation_summary_json = new_summary
    if not bool(new_summary.get("analysisReady")):
        ds.review_status = "pending_review"
    ds.updated_at = utc_now()

    try:
        record_audit_event(
            db,
            action="dataset.mapping_updated",
            entity_type="dataset",
            entity_id=ds.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=ds.facility_id,
            summary="Dataset column mapping updated and re-validated.",
            changes_json={
                "mapping_complete": bool(new_summary.get("mappingComplete")),
                "rows_imported": imported_count,
                "analysis_ready": bool(new_summary.get("analysisReady")),
                "revalidated_from_file": stored_file is not None,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_dataset(ds)


def ingest_dataset_records(
    db: Session,
    ctx: OrganizationContext,
    dataset_id: str,
    payload: DatasetIngestRequest | None = None,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> DatasetIngestResponse:
    """Stream validated CSV rows into canonical EnergyRecord rows with safe deduplication.

    Preserves the original uploaded CSV file and never overwrites previously imported
    historical EnergyRecord rows. Uses bounded batching and atomic commit/rollback.
    """
    req = payload or DatasetIngestRequest()
    ds = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        ctx.organization.id,
        resource_name="Dataset",
        allow_archived=False,
    )
    get_org_scoped_resource(
        db,
        Facility,
        ds.facility_id,
        ctx.organization.id,
        resource_name="Facility",
        allow_archived=False,
    )

    for model, ref_id, label, error_code in (
        (Equipment, req.equipment_id, "Equipment", "EQUIPMENT_FACILITY_MISMATCH"),
        (ProductionShift, req.shift_id, "Production shift", "SHIFT_FACILITY_MISMATCH"),
        (EnergySource, req.energy_source_id, "Energy source", "ENERGY_SOURCE_FACILITY_MISMATCH"),
        (ElectricityTariff, req.tariff_id, "Electricity tariff", "TARIFF_FACILITY_MISMATCH"),
        (ProductionOrder, req.production_order_ref_id, "Production order", "ORDER_FACILITY_MISMATCH"),
    ):
        if ref_id is None:
            continue
        entity = get_org_scoped_resource(db, model, ref_id, ctx.organization.id, resource_name=label)
        if getattr(entity, "facility_id", None) != ds.facility_id:
            raise PowerWiseAPIError(
                status_code=400,
                code=error_code,
                message=f"The specified {label.lower()} does not belong to the dataset's facility.",
            )

    column_mapping = dict(ds.column_mapping_json or {})
    precheck = evaluate_mapping_readiness(
        ds.category,
        column_mapping,
        ds.record_count,
        imported_record_count=1,  # Only check mapping completeness + non-empty file here
    )
    if not precheck["mappingComplete"]:
        raise PowerWiseAPIError(
            status_code=409,
            code="MAPPING_INCOMPLETE",
            message=(
                "Complete all required column mappings before ingesting records: "
                + ", ".join(precheck["missingRequiredColumns"])
                + "."
            ),
        )

    stored_ref = _find_latest_stored_upload_and_path(db, ctx.organization.id, ds.id)
    if stored_ref is None:
        raise PowerWiseAPIError(
            status_code=404,
            code="STORED_CSV_NOT_FOUND",
            message="The original uploaded CSV file is not available for ingestion.",
        )
    source_upload, stored_path = stored_ref

    source_unit = resolve_source_energy_unit(
        req.source_energy_unit,
        ds.energy_unit,
        column_mapping.get("energy"),
    )

    existing_imported_count = _count_imported_records(db, ctx.organization.id, ds.id)
    max_row_index = _max_existing_row_index(db, ctx.organization.id, ds.id)
    next_row_index = (max_row_index + 1) if max_row_index is not None else 0

    rows_total = 0
    rows_imported = 0
    rows_rejected = 0
    duplicate_rows_skipped = 0
    row_errors_sample: list[dict[str, Any]] = []
    batch_rows: list[dict[str, Any]] = []
    batch_seen_hashes: set[str] = set()
    min_time = ds.period_start
    max_time = ds.period_end

    try:
        for csv_row_num, fields, error_msg in iter_energy_records_from_csv(
            stored_path,
            category=ds.category,
            column_mapping=column_mapping,
            source_energy_unit=source_unit,
        ):
            rows_total += 1
            if error_msg is not None or fields is None:
                rows_rejected += 1
                if len(row_errors_sample) < MAX_ROW_ERROR_SAMPLES:
                    row_errors_sample.append({"row": csv_row_num, "error": error_msg or "Invalid row."})
                continue

            row_hash = fields["record_hash"]
            if row_hash in batch_seen_hashes:
                duplicate_rows_skipped += 1
                continue
            batch_seen_hashes.add(row_hash)
            batch_rows.append(fields)

            if len(batch_rows) >= INGEST_BATCH_SIZE:
                imp_delta, dup_delta, next_row_index, min_time, max_time = _flush_energy_record_batch(
                    db,
                    organization_id=ctx.organization.id,
                    facility_id=ds.facility_id,
                    dataset_id=ds.id,
                    req=req,
                    batch_rows=batch_rows,
                    next_row_index=next_row_index,
                    min_time=min_time,
                    max_time=max_time,
                )
                rows_imported += imp_delta
                duplicate_rows_skipped += dup_delta
                batch_rows.clear()
                batch_seen_hashes.clear()

        if batch_rows:
            imp_delta, dup_delta, next_row_index, min_time, max_time = _flush_energy_record_batch(
                db,
                organization_id=ctx.organization.id,
                facility_id=ds.facility_id,
                dataset_id=ds.id,
                req=req,
                batch_rows=batch_rows,
                next_row_index=next_row_index,
                min_time=min_time,
                max_time=max_time,
            )
            rows_imported += imp_delta
            duplicate_rows_skipped += dup_delta
            batch_rows.clear()
            batch_seen_hashes.clear()

        total_imported_records = existing_imported_count + rows_imported
        if rows_imported > 0:
            upload_status = "imported"
        elif total_imported_records == 0 and rows_rejected > 0:
            upload_status = "rejected"
        else:
            upload_status = "validated"

        now = utc_now()
        history_entry = DatasetUploadHistory(
            organization_id=ctx.organization.id,
            facility_id=ds.facility_id,
            dataset_id=ds.id,
            uploaded_by_user_id=ctx.user.id,
            original_filename=source_upload.original_filename,
            file_size_bytes=source_upload.file_size_bytes,
            content_checksum=source_upload.content_checksum,
            upload_status=upload_status,
            rows_total=rows_total,
            rows_imported=rows_imported,
            rows_rejected=rows_rejected,
            error_summary_json={
                "sourceEnergyUnitApplied": source_unit,
                "duplicateRowsSkipped": duplicate_rows_skipped,
                "totalImportedRecords": total_imported_records,
                "rowErrorsSample": row_errors_sample,
            },
            uploaded_at=now,
        )
        db.add(history_entry)
        db.flush()

        summary = dict(ds.validation_summary_json or {})
        readiness = evaluate_mapping_readiness(
            ds.category,
            column_mapping,
            rows_total,
            total_imported_records,
            imported_record_count=total_imported_records,
        )
        summary.update(readiness)
        summary["validRecordCount"] = total_imported_records
        summary["invalidRecordCount"] = rows_rejected
        summary["duplicateRowsSkipped"] = duplicate_rows_skipped
        summary["sourceEnergyUnitApplied"] = source_unit
        if rows_rejected > 0 or duplicate_rows_skipped > 0:
            if summary.get("status") == "validated":
                summary["status"] = "warnings"
        if total_imported_records == 0:
            summary["status"] = "issues_detected"

        ds.record_count = rows_total
        ds.period_start = min_time
        ds.period_end = max_time
        ds.validation_summary_json = summary
        if not readiness["analysisReady"]:
            ds.review_status = "pending_review"
        ds.updated_at = now

        record_audit_event(
            db,
            action="dataset.records_ingested",
            entity_type="dataset",
            entity_id=ds.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=ds.facility_id,
            summary="Validated CSV rows ingested into energy_records.",
            changes_json={
                "upload_status": upload_status,
                "rows_total": rows_total,
                "rows_imported": rows_imported,
                "rows_rejected": rows_rejected,
                "duplicate_rows_skipped": duplicate_rows_skipped,
                "source_energy_unit": source_unit,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return DatasetIngestResponse(
        dataset=serialize_dataset(ds),
        upload_history=serialize_upload_history(history_entry),
        rows_total=rows_total,
        rows_imported=rows_imported,
        rows_rejected=rows_rejected,
        duplicate_rows_skipped=duplicate_rows_skipped,
        total_imported_records=total_imported_records,
        source_energy_unit_applied=source_unit,
        row_errors_sample=row_errors_sample,
    )


def archive_dataset(
    db: Session,
    ctx: OrganizationContext,
    dataset_id: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> DatasetResponse:
    """Soft-archive a dataset without deleting historical EnergyRecord or upload history rows."""
    ds = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        ctx.organization.id,
        resource_name="Dataset",
        allow_archived=True,
    )
    if ds.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="DATASET_ALREADY_ARCHIVED",
            message="This dataset is already archived.",
        )

    now = utc_now()
    ds.is_active = False
    ds.archived_at = now
    ds.updated_at = now
    try:
        record_audit_event(
            db,
            action="dataset.archived",
            entity_type="dataset",
            entity_id=ds.id,
            actor_user_id=ctx.user.id,
            organization_id=ctx.organization.id,
            facility_id=ds.facility_id,
            summary="Dataset soft-archived; historical energy records and upload history preserved.",
            changes_json={"archived_at": now.isoformat()},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return serialize_dataset(ds)


def list_dataset_upload_history(
    db: Session,
    organization_id: str,
    dataset_id: str,
    *,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[DatasetUploadHistoryResponse], PaginationMeta]:
    """List immutable upload history records for an authorized dataset."""
    # Verify dataset belongs to this organization (allow archived so audit history remains viewable).
    get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        organization_id,
        resource_name="Dataset",
        allow_archived=True,
    )
    conditions = [
        DatasetUploadHistory.organization_id == organization_id,
        DatasetUploadHistory.dataset_id == dataset_id,
    ]
    total = int(db.scalar(select(func.count(DatasetUploadHistory.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    stmt = (
        select(DatasetUploadHistory)
        .where(*conditions)
        .order_by(DatasetUploadHistory.uploaded_at.desc(), DatasetUploadHistory.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = db.scalars(stmt).all()
    return [serialize_upload_history(entry) for entry in rows], build_pagination_meta(page, page_size, total)


def get_dataset_quality_summary(
    db: Session,
    organization_id: str,
    dataset_id: str,
    *,
    include_archived: bool = False,
) -> DatasetQualitySummaryResponse:
    """Return status, readiness, and data-quality metrics for an authorized dataset."""
    ds = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        organization_id,
        resource_name="Dataset",
        allow_archived=include_archived,
    )
    latest_upload = db.scalar(
        select(DatasetUploadHistory)
        .where(
            DatasetUploadHistory.organization_id == organization_id,
            DatasetUploadHistory.dataset_id == ds.id,
        )
        .order_by(DatasetUploadHistory.uploaded_at.desc(), DatasetUploadHistory.id.desc())
    )
    imported_count = _count_imported_records(db, organization_id, ds.id)
    summary = dict(ds.validation_summary_json or {})
    summary["rowsImported"] = imported_count
    return DatasetQualitySummaryResponse(
        dataset_id=ds.id,
        organization_id=ds.organization_id,
        facility_id=ds.facility_id,
        name=ds.name,
        category=ds.category,
        review_status=ds.review_status,
        record_count=ds.record_count,
        imported_record_count=imported_count,
        period_start=ds.period_start,
        period_end=ds.period_end,
        column_schema_json=ds.column_schema_json,
        column_mapping_json=ds.column_mapping_json,
        validation_summary=summary,
        latest_upload_status=latest_upload.upload_status if latest_upload else None,
        latest_uploaded_at=latest_upload.uploaded_at if latest_upload else None,
    )
