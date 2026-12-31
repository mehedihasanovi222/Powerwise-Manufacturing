"""Organization-scoped ProductionOrder and ProductionQueueItem services (Phase 4.3.6).

Reuses Phase 4.2 ORM models, Phase 4.3.1 tenant-isolation helpers, and append-only
audit logging. Production orders are soft-archived (never hard-deleted). Queue entries
have no archived_at column, so removal deletes only the queue link while keeping the
underlying ProductionOrder intact and logging an audit snapshot.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import OrganizationContext, get_org_scoped_resource
from app.core.errors import PowerWiseAPIError
from app.models.base import utc_now
from app.models.energy import Dataset, Equipment
from app.models.identity import Facility
from app.models.production import ProductionOrder, ProductionQueueItem
from app.schemas.common import PaginationMeta
from app.schemas.production import (
    ProductionOrderCreateRequest,
    ProductionOrderResponse,
    ProductionOrderUpdateRequest,
    ProductionQueueDeleteResponse,
    ProductionQueueItemCreateRequest,
    ProductionQueueItemResponse,
    ProductionQueueItemUpdateRequest,
    ProductionQueueOrderSummary,
    ProductionQueueReorderRequest,
    ProductionQueueReorderResponse,
)
from app.services.auth_service import record_audit_event
from app.services.organization_service import build_pagination_meta

_NON_QUEUEABLE_ORDER_STATUSES: frozenset[str] = frozenset({"completed", "cancelled"})


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_date_range(
    start_at: datetime | None,
    end_at: datetime | None,
    *,
    start_label: str = "start_at",
    end_label: str = "end_at",
) -> tuple[datetime | None, datetime | None]:
    norm_start = _ensure_utc(start_at) if start_at is not None else None
    norm_end = _ensure_utc(end_at) if end_at is not None else None
    if norm_start is not None and norm_end is not None and norm_end < norm_start:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message=f"{end_label} must be greater than or equal to {start_label}.",
        )
    return norm_start, norm_end


def _validate_equipment_in_facility(
    db: Session,
    organization_id: str,
    facility_id: str,
    equipment_id: str | None,
    *,
    allow_archived: bool = False,
) -> Equipment | None:
    if equipment_id is None:
        return None
    equipment = get_org_scoped_resource(
        db,
        Equipment,
        equipment_id,
        organization_id,
        resource_name="Equipment",
        allow_archived=allow_archived,
    )
    if equipment.facility_id != facility_id:
        raise PowerWiseAPIError(
            status_code=400,
            code="EQUIPMENT_FACILITY_MISMATCH",
            message="The specified equipment does not belong to the specified facility.",
        )
    return equipment


def _validate_dataset_in_facility(
    db: Session,
    organization_id: str,
    facility_id: str,
    dataset_id: str | None,
) -> Dataset | None:
    if dataset_id is None:
        return None
    dataset = get_org_scoped_resource(
        db,
        Dataset,
        dataset_id,
        organization_id,
        resource_name="Dataset",
        allow_archived=False,
    )
    if dataset.facility_id != facility_id:
        raise PowerWiseAPIError(
            status_code=400,
            code="FACILITY_DATASET_MISMATCH",
            message="The specified dataset does not belong to the specified facility.",
        )
    return dataset


def serialize_production_order(order: ProductionOrder) -> ProductionOrderResponse:
    """Convert a ProductionOrder ORM object into a response schema preserving NULLs."""
    return ProductionOrderResponse(
        id=order.id,
        organization_id=order.organization_id,
        facility_id=order.facility_id,
        equipment_id=order.equipment_id,
        source_dataset_id=order.source_dataset_id,
        created_by_user_id=order.created_by_user_id,
        order_code=order.order_code,
        name=order.name,
        product_name=order.product_name,
        priority=order.priority,
        status=order.status,
        source_origin=order.source_origin,
        required_quantity=order.required_quantity,
        production_duration_hours=order.production_duration_hours,
        available_capacity_per_hr=order.available_capacity_per_hr,
        earliest_start_at=order.earliest_start_at,
        due_at=order.due_at,
        allowed_shifts_json=order.allowed_shifts_json,
        estimated_energy_kwh=order.estimated_energy_kwh,
        estimated_peak_kw=order.estimated_peak_kw,
        estimated_tariff_rate=order.estimated_tariff_rate,
        notes=order.notes,
        archived_at=order.archived_at,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


def _serialize_order_summary(order: ProductionOrder | None) -> ProductionQueueOrderSummary | None:
    if order is None:
        return None
    return ProductionQueueOrderSummary(
        id=order.id,
        order_code=order.order_code,
        name=order.name,
        priority=order.priority,
        status=order.status,
        due_at=order.due_at,
        required_quantity=order.required_quantity,
        production_duration_hours=order.production_duration_hours,
        archived_at=order.archived_at,
    )


def serialize_queue_item(
    item: ProductionQueueItem,
    *,
    order: ProductionOrder | None = None,
) -> ProductionQueueItemResponse:
    """Convert a ProductionQueueItem ORM object into a response schema."""
    return ProductionQueueItemResponse(
        id=item.id,
        organization_id=item.organization_id,
        facility_id=item.facility_id,
        production_order_id=item.production_order_id,
        updated_by_user_id=item.updated_by_user_id,
        queue_position=item.queue_position,
        priority_override=item.priority_override,
        queue_status=item.queue_status,
        deadline_risk_flag=item.deadline_risk_flag,
        notes=item.notes,
        production_order=_serialize_order_summary(order),
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _batch_load_orders(
    db: Session,
    organization_id: str,
    order_ids: set[str],
) -> dict[str, ProductionOrder]:
    if not order_ids:
        return {}
    rows = db.scalars(
        select(ProductionOrder).where(
            ProductionOrder.organization_id == organization_id,
            ProductionOrder.id.in_(list(order_ids)),
        )
    ).all()
    return {o.id: o for o in rows}


# ---------------------------------------------------------------------------
# ProductionOrder services
# ---------------------------------------------------------------------------


def create_production_order(
    db: Session,
    ctx: OrganizationContext,
    payload: ProductionOrderCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ProductionOrderResponse:
    """Create a tenant-scoped ProductionOrder after validating facility and cross-table references."""
    org_id = ctx.organization.id
    facility = get_org_scoped_resource(
        db,
        Facility,
        payload.facility_id,
        org_id,
        resource_name="Facility",
        allow_archived=False,
    )
    equipment = _validate_equipment_in_facility(db, org_id, facility.id, payload.equipment_id)
    dataset = _validate_dataset_in_facility(db, org_id, facility.id, payload.source_dataset_id)

    existing = db.scalar(
        select(ProductionOrder).where(
            ProductionOrder.organization_id == org_id,
            ProductionOrder.facility_id == facility.id,
            ProductionOrder.order_code == payload.order_code,
        )
    )
    if existing is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="ORDER_CODE_EXISTS",
            message="A production order with this order_code already exists in this facility.",
        )

    earliest_start, due_at = _validate_date_range(
        payload.earliest_start_at,
        payload.due_at,
        start_label="earliest_start_at",
        end_label="due_at",
    )

    order = ProductionOrder(
        organization_id=org_id,
        facility_id=facility.id,
        equipment_id=equipment.id if equipment is not None else None,
        source_dataset_id=dataset.id if dataset is not None else None,
        created_by_user_id=ctx.user.id,
        order_code=payload.order_code,
        name=payload.name,
        product_name=payload.product_name,
        priority=payload.priority,
        status=payload.status,
        source_origin=payload.source_origin,
        required_quantity=payload.required_quantity,
        production_duration_hours=payload.production_duration_hours,
        available_capacity_per_hr=payload.available_capacity_per_hr,
        earliest_start_at=earliest_start,
        due_at=due_at,
        allowed_shifts_json=payload.allowed_shifts_json,
        estimated_energy_kwh=payload.estimated_energy_kwh,
        estimated_peak_kw=payload.estimated_peak_kw,
        estimated_tariff_rate=payload.estimated_tariff_rate,
        notes=payload.notes,
    )
    try:
        db.add(order)
        db.flush()
        record_audit_event(
            db,
            action="production_order.created",
            entity_type="production_order",
            entity_id=order.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Production order created.",
            changes_json={
                "order_code": order.order_code,
                "priority": order.priority,
                "status": order.status,
                "source_origin": order.source_origin,
                "equipment_id": order.equipment_id,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        conflict = db.scalar(
            select(ProductionOrder).where(
                ProductionOrder.organization_id == org_id,
                ProductionOrder.facility_id == facility.id,
                ProductionOrder.order_code == payload.order_code,
            )
        )
        if conflict is not None:
            raise PowerWiseAPIError(
                status_code=409,
                code="ORDER_CODE_EXISTS",
                message="A production order with this order_code already exists in this facility.",
            ) from exc
        raise PowerWiseAPIError(
            status_code=409,
            code="PRODUCTION_ORDER_CONFLICT",
            message="Production order could not be created due to a concurrent update. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return serialize_production_order(order)


def list_production_orders(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    equipment_id: str | None = None,
    status: str | None = None,
    priority: str | None = None,
    due_from: datetime | None = None,
    due_to: datetime | None = None,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    include_archived: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[ProductionOrderResponse], PaginationMeta]:
    """List paginated ProductionOrder records strictly scoped to organization_id."""
    norm_due_from, norm_due_to = _validate_date_range(
        due_from, due_to, start_label="due_from", end_label="due_to"
    )
    norm_start, norm_end = _validate_date_range(start_at, end_at)

    if facility_id is not None:
        get_org_scoped_resource(
            db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True
        )
    if equipment_id is not None:
        get_org_scoped_resource(
            db, Equipment, equipment_id, organization_id, resource_name="Equipment", allow_archived=True
        )

    conditions: list[Any] = [ProductionOrder.organization_id == organization_id]
    if not include_archived:
        conditions.append(ProductionOrder.archived_at.is_(None))
    if facility_id is not None:
        conditions.append(ProductionOrder.facility_id == facility_id)
    if equipment_id is not None:
        conditions.append(ProductionOrder.equipment_id == equipment_id)
    if status is not None:
        conditions.append(ProductionOrder.status == status)
    if priority is not None:
        conditions.append(ProductionOrder.priority == priority)
    if norm_due_from is not None:
        conditions.append(ProductionOrder.due_at >= norm_due_from)
    if norm_due_to is not None:
        conditions.append(ProductionOrder.due_at <= norm_due_to)
    if norm_start is not None:
        conditions.append(ProductionOrder.created_at >= norm_start)
    if norm_end is not None:
        conditions.append(ProductionOrder.created_at <= norm_end)

    total = int(db.scalar(select(func.count(ProductionOrder.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(ProductionOrder)
        .where(*conditions)
        .order_by(ProductionOrder.created_at.desc(), ProductionOrder.id.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return [serialize_production_order(o) for o in rows], build_pagination_meta(page, page_size, total)


def get_production_order(
    db: Session,
    organization_id: str,
    order_id: str,
    *,
    include_archived: bool = False,
) -> ProductionOrderResponse:
    """Retrieve a single ProductionOrder scoped strictly to organization_id."""
    order = get_org_scoped_resource(
        db,
        ProductionOrder,
        order_id,
        organization_id,
        resource_name="Production order",
        allow_archived=include_archived,
    )
    return serialize_production_order(order)


def update_production_order(
    db: Session,
    ctx: OrganizationContext,
    order_id: str,
    payload: ProductionOrderUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ProductionOrderResponse:
    """Update permitted mutable fields on a non-archived ProductionOrder."""
    org_id = ctx.organization.id
    order = get_org_scoped_resource(
        db,
        ProductionOrder,
        order_id,
        org_id,
        resource_name="Production order",
        allow_archived=False,
    )
    fields_set = payload.model_fields_set

    if "equipment_id" in fields_set and payload.equipment_id is not None:
        _validate_equipment_in_facility(db, org_id, order.facility_id, payload.equipment_id)

    if "order_code" in fields_set and payload.order_code is not None and payload.order_code != order.order_code:
        duplicate = db.scalar(
            select(ProductionOrder).where(
                ProductionOrder.organization_id == org_id,
                ProductionOrder.facility_id == order.facility_id,
                ProductionOrder.order_code == payload.order_code,
                ProductionOrder.id != order.id,
            )
        )
        if duplicate is not None:
            raise PowerWiseAPIError(
                status_code=409,
                code="ORDER_CODE_EXISTS",
                message="A production order with this order_code already exists in this facility.",
            )

    effective_start = (
        _ensure_utc(payload.earliest_start_at)
        if "earliest_start_at" in fields_set and payload.earliest_start_at is not None
        else (None if "earliest_start_at" in fields_set else order.earliest_start_at)
    )
    effective_due = (
        _ensure_utc(payload.due_at)
        if "due_at" in fields_set and payload.due_at is not None
        else (None if "due_at" in fields_set else order.due_at)
    )
    if effective_start is not None and effective_due is not None:
        _validate_date_range(
            effective_start, effective_due, start_label="earliest_start_at", end_label="due_at"
        )

    changed_fields: list[str] = []
    for field_name in sorted(fields_set):
        if field_name == "earliest_start_at":
            new_value: Any = effective_start
        elif field_name == "due_at":
            new_value = effective_due
        else:
            new_value = getattr(payload, field_name)
        if getattr(order, field_name) != new_value:
            setattr(order, field_name, new_value)
            changed_fields.append(field_name)

    if not changed_fields:
        return serialize_production_order(order)

    order.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="production_order.updated",
            entity_type="production_order",
            entity_id=order.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=order.facility_id,
            summary="Production order updated.",
            changes_json={"updated_fields": changed_fields, "status": order.status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if payload.order_code is not None:
            conflict = db.scalar(
                select(ProductionOrder).where(
                    ProductionOrder.organization_id == org_id,
                    ProductionOrder.facility_id == order.facility_id,
                    ProductionOrder.order_code == payload.order_code,
                    ProductionOrder.id != order.id,
                )
            )
            if conflict is not None:
                raise PowerWiseAPIError(
                    status_code=409,
                    code="ORDER_CODE_EXISTS",
                    message="A production order with this order_code already exists in this facility.",
                ) from exc
        raise PowerWiseAPIError(
            status_code=409,
            code="PRODUCTION_ORDER_CONFLICT",
            message="Production order update conflicted with another record. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return serialize_production_order(order)


def archive_production_order(
    db: Session,
    ctx: OrganizationContext,
    order_id: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ProductionOrderResponse:
    """Soft-archive a ProductionOrder while preserving historical records."""
    org_id = ctx.organization.id
    order = get_org_scoped_resource(
        db,
        ProductionOrder,
        order_id,
        org_id,
        resource_name="Production order",
        allow_archived=True,
    )
    if order.archived_at is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="ORDER_ALREADY_ARCHIVED",
            message="This production order is already archived.",
        )

    now = utc_now()
    order.archived_at = now
    order.updated_at = now
    try:
        record_audit_event(
            db,
            action="production_order.archived",
            entity_type="production_order",
            entity_id=order.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=order.facility_id,
            summary="Production order soft-archived; historical records preserved.",
            changes_json={"order_code": order.order_code, "archived_at": now.isoformat()},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return serialize_production_order(order)


# ---------------------------------------------------------------------------
# ProductionQueueItem services
# ---------------------------------------------------------------------------


def create_queue_item(
    db: Session,
    ctx: OrganizationContext,
    payload: ProductionQueueItemCreateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ProductionQueueItemResponse:
    """Add a non-archived ProductionOrder to its facility queue without duplicates."""
    org_id = ctx.organization.id
    facility = get_org_scoped_resource(
        db,
        Facility,
        payload.facility_id,
        org_id,
        resource_name="Facility",
        allow_archived=False,
    )
    order = get_org_scoped_resource(
        db,
        ProductionOrder,
        payload.production_order_id,
        org_id,
        resource_name="Production order",
        allow_archived=False,
    )
    if order.facility_id != facility.id:
        raise PowerWiseAPIError(
            status_code=400,
            code="PRODUCTION_ORDER_FACILITY_MISMATCH",
            message="The production order does not belong to the specified facility.",
        )
    if order.status in _NON_QUEUEABLE_ORDER_STATUSES:
        raise PowerWiseAPIError(
            status_code=409,
            code="ORDER_NOT_QUEUEABLE",
            message=f"Production orders with status '{order.status}' cannot be added to the queue.",
        )

    existing = db.scalar(
        select(ProductionQueueItem).where(
            ProductionQueueItem.organization_id == org_id,
            ProductionQueueItem.facility_id == facility.id,
            ProductionQueueItem.production_order_id == order.id,
        )
    )
    if existing is not None:
        raise PowerWiseAPIError(
            status_code=409,
            code="ORDER_ALREADY_QUEUED",
            message="This production order is already in the facility queue.",
        )

    if payload.queue_position is not None:
        position = payload.queue_position
    else:
        max_pos = db.scalar(
            select(func.max(ProductionQueueItem.queue_position)).where(
                ProductionQueueItem.organization_id == org_id,
                ProductionQueueItem.facility_id == facility.id,
            )
        )
        position = 0 if max_pos is None else int(max_pos) + 1

    item = ProductionQueueItem(
        organization_id=org_id,
        facility_id=facility.id,
        production_order_id=order.id,
        updated_by_user_id=ctx.user.id,
        queue_position=position,
        priority_override=payload.priority_override,
        queue_status=payload.queue_status,
        deadline_risk_flag=payload.deadline_risk_flag,
        notes=payload.notes,
    )
    try:
        db.add(item)
        db.flush()
        record_audit_event(
            db,
            action="production_queue.added",
            entity_type="production_queue_item",
            entity_id=item.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Production order added to queue.",
            changes_json={
                "production_order_id": order.id,
                "order_code": order.order_code,
                "queue_position": item.queue_position,
                "queue_status": item.queue_status,
                "priority_override": item.priority_override,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        conflict = db.scalar(
            select(ProductionQueueItem).where(
                ProductionQueueItem.organization_id == org_id,
                ProductionQueueItem.facility_id == facility.id,
                ProductionQueueItem.production_order_id == order.id,
            )
        )
        if conflict is not None:
            raise PowerWiseAPIError(
                status_code=409,
                code="ORDER_ALREADY_QUEUED",
                message="This production order is already in the facility queue.",
            ) from exc
        raise PowerWiseAPIError(
            status_code=409,
            code="QUEUE_CONFLICT",
            message="Queue entry could not be created due to a concurrent update. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    return serialize_queue_item(item, order=order)


def list_queue_items(
    db: Session,
    organization_id: str,
    *,
    facility_id: str | None = None,
    queue_status: str | None = None,
    priority_override: str | None = None,
    deadline_risk_flag: bool | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[ProductionQueueItemResponse], PaginationMeta]:
    """List paginated ProductionQueueItem entries ordered by queue_position."""
    if facility_id is not None:
        get_org_scoped_resource(
            db, Facility, facility_id, organization_id, resource_name="Facility", allow_archived=True
        )

    conditions: list[Any] = [ProductionQueueItem.organization_id == organization_id]
    if facility_id is not None:
        conditions.append(ProductionQueueItem.facility_id == facility_id)
    if queue_status is not None:
        conditions.append(ProductionQueueItem.queue_status == queue_status)
    if priority_override is not None:
        conditions.append(ProductionQueueItem.priority_override == priority_override)
    if deadline_risk_flag is not None:
        conditions.append(ProductionQueueItem.deadline_risk_flag.is_(deadline_risk_flag))

    total = int(db.scalar(select(func.count(ProductionQueueItem.id)).where(*conditions)) or 0)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(ProductionQueueItem)
        .where(*conditions)
        .order_by(
            ProductionQueueItem.queue_position.asc(),
            ProductionQueueItem.created_at.asc(),
            ProductionQueueItem.id.asc(),
        )
        .offset(offset)
        .limit(page_size)
    ).all()

    orders_map = _batch_load_orders(db, organization_id, {r.production_order_id for r in rows})
    items = [serialize_queue_item(r, order=orders_map.get(r.production_order_id)) for r in rows]
    return items, build_pagination_meta(page, page_size, total)


def get_queue_item(
    db: Session,
    organization_id: str,
    item_id: str,
) -> ProductionQueueItemResponse:
    """Retrieve a single ProductionQueueItem scoped strictly to organization_id."""
    item = get_org_scoped_resource(
        db,
        ProductionQueueItem,
        item_id,
        organization_id,
        resource_name="Production queue item",
    )
    order = db.scalar(
        select(ProductionOrder).where(
            ProductionOrder.id == item.production_order_id,
            ProductionOrder.organization_id == organization_id,
        )
    )
    return serialize_queue_item(item, order=order)


def update_queue_item(
    db: Session,
    ctx: OrganizationContext,
    item_id: str,
    payload: ProductionQueueItemUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ProductionQueueItemResponse:
    """Update priority override, queue status, deadline risk flag, position, or notes."""
    org_id = ctx.organization.id
    item = get_org_scoped_resource(
        db,
        ProductionQueueItem,
        item_id,
        org_id,
        resource_name="Production queue item",
    )

    changed_fields: list[str] = []
    for field_name in sorted(payload.model_fields_set):
        new_value = getattr(payload, field_name)
        if getattr(item, field_name) != new_value:
            setattr(item, field_name, new_value)
            changed_fields.append(field_name)

    order = db.scalar(
        select(ProductionOrder).where(
            ProductionOrder.id == item.production_order_id,
            ProductionOrder.organization_id == org_id,
        )
    )
    if not changed_fields:
        return serialize_queue_item(item, order=order)

    item.updated_by_user_id = ctx.user.id
    item.updated_at = utc_now()
    try:
        record_audit_event(
            db,
            action="production_queue.updated",
            entity_type="production_queue_item",
            entity_id=item.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=item.facility_id,
            summary="Production queue item updated.",
            changes_json={
                "updated_fields": changed_fields,
                "queue_position": item.queue_position,
                "queue_status": item.queue_status,
                "priority_override": item.priority_override,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return serialize_queue_item(item, order=order)


def reorder_queue_items(
    db: Session,
    ctx: OrganizationContext,
    payload: ProductionQueueReorderRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ProductionQueueReorderResponse:
    """Atomically reorder all queue items for a facility into contiguous 0..N-1 positions."""
    org_id = ctx.organization.id
    facility = get_org_scoped_resource(
        db,
        Facility,
        payload.facility_id,
        org_id,
        resource_name="Facility",
        allow_archived=False,
    )

    existing_items = db.scalars(
        select(ProductionQueueItem)
        .where(
            ProductionQueueItem.organization_id == org_id,
            ProductionQueueItem.facility_id == facility.id,
        )
        .order_by(ProductionQueueItem.id.asc())
        .with_for_update()
    ).all()
    existing_by_id = {it.id: it for it in existing_items}

    requested_ids = payload.ordered_item_ids
    requested_set = set(requested_ids)
    existing_set = set(existing_by_id.keys())

    unknown_ids = requested_set - existing_set
    if unknown_ids:
        raise PowerWiseAPIError(
            status_code=404,
            code="QUEUE_ITEM_NOT_FOUND",
            message="One or more queue item IDs were not found in this facility queue.",
        )
    if requested_set != existing_set:
        raise PowerWiseAPIError(
            status_code=400,
            code="INCOMPLETE_QUEUE_REORDER",
            message="ordered_item_ids must include every queue item belonging to the specified facility.",
        )

    now = utc_now()
    ordered_models: list[ProductionQueueItem] = []
    try:
        for position, item_id in enumerate(requested_ids):
            it = existing_by_id[item_id]
            it.queue_position = position
            it.updated_by_user_id = ctx.user.id
            it.updated_at = now
            ordered_models.append(it)
        db.flush()
        record_audit_event(
            db,
            action="production_queue.reordered",
            entity_type="facility",
            entity_id=facility.id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility.id,
            summary="Production queue reordered atomically.",
            changes_json={
                "reordered_count": len(ordered_models),
                "ordered_item_ids": requested_ids,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PowerWiseAPIError(
            status_code=409,
            code="QUEUE_CONFLICT",
            message="Production queue reorder conflicted with a concurrent update. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    orders_map = _batch_load_orders(db, org_id, {m.production_order_id for m in ordered_models})
    return ProductionQueueReorderResponse(
        facility_id=facility.id,
        reordered_count=len(ordered_models),
        items=[serialize_queue_item(m, order=orders_map.get(m.production_order_id)) for m in ordered_models],
    )


def remove_queue_item(
    db: Session,
    ctx: OrganizationContext,
    item_id: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ProductionQueueDeleteResponse:
    """Remove a queue entry while preserving the underlying ProductionOrder record.

    ProductionQueueItem has no archived_at column; use PATCH queue_status='deferred'
    if the entry must remain visible in the queue history.
    """
    org_id = ctx.organization.id
    item = get_org_scoped_resource(
        db,
        ProductionQueueItem,
        item_id,
        org_id,
        resource_name="Production queue item",
    )
    deleted_id = item.id
    facility_id = item.facility_id
    production_order_id = item.production_order_id
    snapshot = {
        "production_order_id": production_order_id,
        "queue_position": item.queue_position,
        "queue_status": item.queue_status,
        "priority_override": item.priority_override,
    }
    try:
        db.delete(item)
        record_audit_event(
            db,
            action="production_queue.removed",
            entity_type="production_queue_item",
            entity_id=deleted_id,
            actor_user_id=ctx.user.id,
            organization_id=org_id,
            facility_id=facility_id,
            summary="Production queue item removed; underlying production order preserved.",
            changes_json=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return ProductionQueueDeleteResponse(
        deleted_id=deleted_id,
        facility_id=facility_id,
        production_order_id=production_order_id,
    )
