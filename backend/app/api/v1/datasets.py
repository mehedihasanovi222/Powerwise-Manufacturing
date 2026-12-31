"""Organization-scoped dataset upload, validation, mapping, and management endpoints (Phase 4.3.3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.dataset import (
    DatasetCategory,
    DatasetEnergyUnit,
    DatasetIngestRequest,
    DatasetIngestResponse,
    DatasetListResponse,
    DatasetMappingUpdateRequest,
    DatasetQualitySummaryResponse,
    DatasetResponse,
    DatasetReviewStatus,
    DatasetUpdateRequest,
    DatasetUploadHistoryListResponse,
    DatasetUploadResponse,
)
from app.services.dataset_service import (
    archive_dataset,
    get_dataset,
    get_dataset_quality_summary,
    ingest_dataset_records,
    list_dataset_upload_history,
    list_datasets,
    update_dataset,
    update_dataset_mapping,
    upload_csv_dataset,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/datasets",
    tags=["Datasets & CSV Ingestion"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.post(
    "/upload",
    response_model=DatasetUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and validate a CSV dataset",
)
async def post_upload_dataset(
    request: Request,
    facility_id: str = Form(..., min_length=1, max_length=36),
    file: UploadFile = File(...),
    category: DatasetCategory = Form(default="combined"),
    name: str | None = Form(default=None, max_length=200),
    energy_unit: DatasetEnergyUnit = Form(default="kWh"),
    ctx: OrganizationContext = Depends(require_permissions("datasets:manage")),
    db: Session = Depends(get_db),
) -> DatasetUploadResponse:
    """Stream, validate, store locally, and register a CSV dataset under the organization."""
    ip_address, user_agent = _client_meta(request)
    dataset, upload_entry = await upload_csv_dataset(
        db,
        ctx,
        facility_id=facility_id,
        upload_file=file,
        category=category,
        dataset_name=name,
        energy_unit=energy_unit,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return DatasetUploadResponse(dataset=dataset, upload_history=upload_entry)


@router.get(
    "",
    response_model=DatasetListResponse,
    summary="List organization datasets",
)
def get_datasets(
    facility_id: str | None = Query(default=None, max_length=36),
    category: DatasetCategory | None = Query(default=None),
    review_status: DatasetReviewStatus | None = Query(default=None),
    include_archived: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("datasets:read")),
    db: Session = Depends(get_db),
) -> DatasetListResponse:
    """Return paginated datasets scoped strictly to the authorized organization."""
    items, meta = list_datasets(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        category=category,
        review_status=review_status,
        include_archived=include_archived,
        page=page,
        page_size=page_size,
    )
    return DatasetListResponse(items=items, meta=meta)


@router.get(
    "/{dataset_id}",
    response_model=DatasetResponse,
    summary="Get dataset details",
)
def get_dataset_detail(
    dataset_id: str,
    include_archived: bool = Query(default=False),
    ctx: OrganizationContext = Depends(require_permissions("datasets:read")),
    db: Session = Depends(get_db),
) -> DatasetResponse:
    """Return metadata, column schema, mapping, and validation summary for a dataset."""
    return get_dataset(
        db,
        ctx.organization.id,
        dataset_id,
        include_archived=include_archived,
    )


@router.patch(
    "/{dataset_id}",
    response_model=DatasetResponse,
    summary="Update permitted dataset metadata",
)
def patch_dataset(
    dataset_id: str,
    payload: DatasetUpdateRequest,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("datasets:manage")),
    db: Session = Depends(get_db),
) -> DatasetResponse:
    """Update permitted dataset metadata (enforces readiness gate before analysis approval)."""
    ip_address, user_agent = _client_meta(request)
    return update_dataset(
        db,
        ctx,
        dataset_id,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.patch(
    "/{dataset_id}/mapping",
    response_model=DatasetResponse,
    summary="Update 18-role CSV column mapping and re-validate dataset",
)
def patch_dataset_mapping(
    dataset_id: str,
    payload: DatasetMappingUpdateRequest,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("datasets:manage")),
    db: Session = Depends(get_db),
) -> DatasetResponse:
    """Validate mapped columns against dataset headers and recompute quality readiness."""
    ip_address, user_agent = _client_meta(request)
    return update_dataset_mapping(
        db,
        ctx,
        dataset_id,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.post(
    "/{dataset_id}/ingest",
    response_model=DatasetIngestResponse,
    summary="Ingest validated CSV rows into canonical energy_records",
)
def post_ingest_dataset(
    dataset_id: str,
    request: Request,
    payload: DatasetIngestRequest | None = None,
    ctx: OrganizationContext = Depends(require_permissions("datasets:manage")),
    db: Session = Depends(get_db),
) -> DatasetIngestResponse:
    """Convert validated CSV rows into EnergyRecord rows with deduplication and provenance."""
    ip_address, user_agent = _client_meta(request)
    return ingest_dataset_records(
        db,
        ctx,
        dataset_id,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.get(
    "/{dataset_id}/history",
    response_model=DatasetUploadHistoryListResponse,
    summary="List immutable dataset upload history",
)
def get_dataset_history(
    dataset_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("datasets:read")),
    db: Session = Depends(get_db),
) -> DatasetUploadHistoryListResponse:
    """Return paginated upload history entries belonging strictly to the dataset and organization."""
    items, meta = list_dataset_upload_history(
        db,
        ctx.organization.id,
        dataset_id,
        page=page,
        page_size=page_size,
    )
    return DatasetUploadHistoryListResponse(items=items, meta=meta)


@router.get(
    "/{dataset_id}/quality",
    response_model=DatasetQualitySummaryResponse,
    summary="Get dataset status and data-quality summary",
)
def get_dataset_quality(
    dataset_id: str,
    include_archived: bool = Query(default=False),
    ctx: OrganizationContext = Depends(require_permissions("datasets:read")),
    db: Session = Depends(get_db),
) -> DatasetQualitySummaryResponse:
    """Return validation metrics, readiness state, and latest upload status for a dataset."""
    return get_dataset_quality_summary(
        db,
        ctx.organization.id,
        dataset_id,
        include_archived=include_archived,
    )


@router.post(
    "/{dataset_id}/archive",
    response_model=DatasetResponse,
    summary="Soft-archive a dataset",
)
def post_archive_dataset(
    dataset_id: str,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("datasets:manage")),
    db: Session = Depends(get_db),
) -> DatasetResponse:
    """Soft-archive the dataset without deleting historical energy records or upload history."""
    ip_address, user_agent = _client_meta(request)
    return archive_dataset(
        db,
        ctx,
        dataset_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.delete(
    "/{dataset_id}",
    response_model=DatasetResponse,
    summary="Soft-archive a dataset (never hard-deletes historical records)",
)
def delete_dataset(
    dataset_id: str,
    request: Request,
    ctx: OrganizationContext = Depends(require_permissions("datasets:manage")),
    db: Session = Depends(get_db),
) -> DatasetResponse:
    """Soft-archive via DELETE to preserve RESTRICT-linked EnergyRecord and upload history rows."""
    ip_address, user_agent = _client_meta(request)
    return archive_dataset(
        db,
        ctx,
        dataset_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
