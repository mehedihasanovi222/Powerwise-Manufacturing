"""Organization-scoped Reports and safe Export APIs (Phase 4.3.7)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.reporting import (
    ReportCategory,
    ReportCreateRequest,
    ReportExportMetadataResponse,
    ReportFormat,
    ReportListResponse,
    ReportResponse,
    ReportUpdateRequest,
)
from app.services.report_service import (
    archive_report,
    create_report,
    export_report_content,
    generate_and_store_report_export,
    get_report,
    list_reports,
    update_report,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/reports",
    tags=["Reports & Exports"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.post(
    "",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a report from persisted data or supplied metadata",
)
def post_report(
    request: Request,
    payload: ReportCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("reports:manage")),
    db: Session = Depends(get_db),
) -> ReportResponse:
    ip_address, user_agent = _client_meta(request)
    return create_report(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "",
    response_model=ReportListResponse,
    summary="List organization reports with pagination and filters",
)
def get_reports(
    facility_id: str | None = Query(default=None, max_length=36),
    category: ReportCategory | None = Query(default=None),
    format_filter: ReportFormat | None = Query(default=None, alias="format"),
    dataset_id: str | None = Query(default=None, max_length=36),
    schedule_run_id: str | None = Query(default=None, max_length=36),
    include_archived: bool = Query(default=False),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("reports:read")),
    db: Session = Depends(get_db),
) -> ReportListResponse:
    items, meta = list_reports(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        category=category,
        format_filter=format_filter,
        dataset_id=dataset_id,
        schedule_run_id=schedule_run_id,
        include_archived=include_archived,
        start_at=start_at,
        end_at=end_at,
        page=page,
        page_size=page_size,
    )
    return ReportListResponse(items=items, meta=meta)


@router.get(
    "/{report_id}",
    response_model=ReportResponse,
    summary="Get organization report details",
)
def get_report_detail(
    report_id: str,
    include_archived: bool = Query(default=False),
    ctx: OrganizationContext = Depends(require_permissions("reports:read")),
    db: Session = Depends(get_db),
) -> ReportResponse:
    return get_report(db, ctx.organization.id, report_id, include_archived=include_archived)


@router.patch(
    "/{report_id}",
    response_model=ReportResponse,
    summary="Update permitted metadata on a non-archived report",
)
def patch_report(
    request: Request,
    report_id: str,
    payload: ReportUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("reports:manage")),
    db: Session = Depends(get_db),
) -> ReportResponse:
    ip_address, user_agent = _client_meta(request)
    return update_report(db, ctx, report_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/{report_id}/archive",
    response_model=ReportResponse,
    summary="Soft-archive a report without deleting historical records",
)
def post_archive_report(
    request: Request,
    report_id: str,
    ctx: OrganizationContext = Depends(require_permissions("reports:manage")),
    db: Session = Depends(get_db),
) -> ReportResponse:
    ip_address, user_agent = _client_meta(request)
    return archive_report(db, ctx, report_id, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/{report_id}/generate-export",
    response_model=ReportExportMetadataResponse,
    summary="Generate and atomically store a CSV or JSON report export snapshot",
)
def post_generate_report_export(
    request: Request,
    report_id: str,
    export_format: str | None = Query(default=None, max_length=24),
    ctx: OrganizationContext = Depends(require_permissions("reports:manage")),
    db: Session = Depends(get_db),
) -> ReportExportMetadataResponse:
    ip_address, user_agent = _client_meta(request)
    return generate_and_store_report_export(
        db,
        ctx,
        report_id,
        export_format=export_format,
        ip_address=ip_address,
        user_agent=user_agent,
    )


@router.get(
    "/{report_id}/export",
    summary="Download a report safely in CSV or JSON format",
)
def get_report_export(
    request: Request,
    report_id: str,
    export_format: str | None = Query(default=None, max_length=24),
    include_archived: bool = Query(default=False),
    ctx: OrganizationContext = Depends(require_permissions("reports:read")),
    db: Session = Depends(get_db),
) -> Response:
    ip_address, user_agent = _client_meta(request)
    content, media_type, safe_filename = export_report_content(
        db,
        ctx,
        report_id,
        export_format=export_format,
        include_archived=include_archived,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
