"""Organization-scoped ProductionOrder and ProductionQueueItem endpoints (Phase 4.3.6)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import OrganizationContext, require_permissions
from app.schemas.production import (
    OrderStatus,
    PriorityLevel,
    ProductionOrderCreateRequest,
    ProductionOrderListResponse,
    ProductionOrderResponse,
    ProductionOrderUpdateRequest,
    ProductionQueueDeleteResponse,
    ProductionQueueItemCreateRequest,
    ProductionQueueItemResponse,
    ProductionQueueItemUpdateRequest,
    ProductionQueueListResponse,
    ProductionQueueReorderRequest,
    ProductionQueueReorderResponse,
    QueueItemStatus,
)
from app.services.production_service import (
    archive_production_order,
    create_production_order,
    create_queue_item,
    get_production_order,
    get_queue_item,
    list_production_orders,
    list_queue_items,
    remove_queue_item,
    reorder_queue_items,
    update_production_order,
    update_queue_item,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/production",
    tags=["Production Orders & Queue"],
)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


# ---------------------------------------------------------------------------
# ProductionOrder endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/orders",
    response_model=ProductionOrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a production order",
)
def post_production_order(
    request: Request,
    payload: ProductionOrderCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("production:manage")),
    db: Session = Depends(get_db),
) -> ProductionOrderResponse:
    ip_address, user_agent = _client_meta(request)
    return create_production_order(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/orders",
    response_model=ProductionOrderListResponse,
    summary="List organization production orders",
)
def get_production_orders(
    facility_id: str | None = Query(default=None, max_length=36),
    equipment_id: str | None = Query(default=None, max_length=36),
    status_filter: OrderStatus | None = Query(default=None, alias="status"),
    priority: PriorityLevel | None = Query(default=None),
    due_from: datetime | None = Query(default=None),
    due_to: datetime | None = Query(default=None),
    start_at: datetime | None = Query(default=None),
    end_at: datetime | None = Query(default=None),
    include_archived: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("production:read")),
    db: Session = Depends(get_db),
) -> ProductionOrderListResponse:
    items, meta = list_production_orders(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        equipment_id=equipment_id,
        status=status_filter,
        priority=priority,
        due_from=due_from,
        due_to=due_to,
        start_at=start_at,
        end_at=end_at,
        include_archived=include_archived,
        page=page,
        page_size=page_size,
    )
    return ProductionOrderListResponse(items=items, meta=meta)


@router.get(
    "/orders/{order_id}",
    response_model=ProductionOrderResponse,
    summary="Get production order details",
)
def get_production_order_detail(
    order_id: str,
    include_archived: bool = Query(default=False),
    ctx: OrganizationContext = Depends(require_permissions("production:read")),
    db: Session = Depends(get_db),
) -> ProductionOrderResponse:
    return get_production_order(db, ctx.organization.id, order_id, include_archived=include_archived)


@router.patch(
    "/orders/{order_id}",
    response_model=ProductionOrderResponse,
    summary="Update permitted fields on a production order",
)
def patch_production_order(
    request: Request,
    order_id: str,
    payload: ProductionOrderUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("production:manage")),
    db: Session = Depends(get_db),
) -> ProductionOrderResponse:
    ip_address, user_agent = _client_meta(request)
    return update_production_order(db, ctx, order_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/orders/{order_id}/archive",
    response_model=ProductionOrderResponse,
    summary="Soft-archive a production order without deleting history",
)
def post_archive_production_order(
    request: Request,
    order_id: str,
    ctx: OrganizationContext = Depends(require_permissions("production:manage")),
    db: Session = Depends(get_db),
) -> ProductionOrderResponse:
    ip_address, user_agent = _client_meta(request)
    return archive_production_order(db, ctx, order_id, ip_address=ip_address, user_agent=user_agent)


# ---------------------------------------------------------------------------
# ProductionQueueItem endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/queue",
    response_model=ProductionQueueItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a production order to a facility queue",
)
def post_queue_item(
    request: Request,
    payload: ProductionQueueItemCreateRequest,
    ctx: OrganizationContext = Depends(require_permissions("production:manage")),
    db: Session = Depends(get_db),
) -> ProductionQueueItemResponse:
    ip_address, user_agent = _client_meta(request)
    return create_queue_item(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/queue",
    response_model=ProductionQueueListResponse,
    summary="List organization production queue items",
)
def get_queue_items(
    facility_id: str | None = Query(default=None, max_length=36),
    queue_status: QueueItemStatus | None = Query(default=None),
    priority_override: PriorityLevel | None = Query(default=None),
    deadline_risk_flag: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ctx: OrganizationContext = Depends(require_permissions("production:read")),
    db: Session = Depends(get_db),
) -> ProductionQueueListResponse:
    items, meta = list_queue_items(
        db,
        ctx.organization.id,
        facility_id=facility_id,
        queue_status=queue_status,
        priority_override=priority_override,
        deadline_risk_flag=deadline_risk_flag,
        page=page,
        page_size=page_size,
    )
    return ProductionQueueListResponse(items=items, meta=meta)


@router.post(
    "/queue/reorder",
    response_model=ProductionQueueReorderResponse,
    summary="Atomically reorder all queue items for a facility",
)
def post_reorder_queue_items(
    request: Request,
    payload: ProductionQueueReorderRequest,
    ctx: OrganizationContext = Depends(require_permissions("production:manage")),
    db: Session = Depends(get_db),
) -> ProductionQueueReorderResponse:
    ip_address, user_agent = _client_meta(request)
    return reorder_queue_items(db, ctx, payload, ip_address=ip_address, user_agent=user_agent)


@router.get(
    "/queue/{item_id}",
    response_model=ProductionQueueItemResponse,
    summary="Get production queue item details",
)
def get_queue_item_detail(
    item_id: str,
    ctx: OrganizationContext = Depends(require_permissions("production:read")),
    db: Session = Depends(get_db),
) -> ProductionQueueItemResponse:
    return get_queue_item(db, ctx.organization.id, item_id)


@router.patch(
    "/queue/{item_id}",
    response_model=ProductionQueueItemResponse,
    summary="Update priority, status, position, or notes on a queue item",
)
def patch_queue_item(
    request: Request,
    item_id: str,
    payload: ProductionQueueItemUpdateRequest,
    ctx: OrganizationContext = Depends(require_permissions("production:manage")),
    db: Session = Depends(get_db),
) -> ProductionQueueItemResponse:
    ip_address, user_agent = _client_meta(request)
    return update_queue_item(db, ctx, item_id, payload, ip_address=ip_address, user_agent=user_agent)


@router.delete(
    "/queue/{item_id}",
    response_model=ProductionQueueDeleteResponse,
    summary="Remove a queue item while preserving the underlying production order",
)
def delete_queue_item(
    request: Request,
    item_id: str,
    ctx: OrganizationContext = Depends(require_permissions("production:manage")),
    db: Session = Depends(get_db),
) -> ProductionQueueDeleteResponse:
    ip_address, user_agent = _client_meta(request)
    return remove_queue_item(db, ctx, item_id, ip_address=ip_address, user_agent=user_agent)
