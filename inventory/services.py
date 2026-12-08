from django.db import transaction
from django.utils import timezone
from inventory.models import InventoryItem
from audit.services import log_audit_event
from core.exceptions import DomainError


@transaction.atomic
def create_or_update_inventory_item(
    *,
    blood_bank,
    actor,
    actor_role: str,
    blood_group: str,
    component: str,
    quantity_available: int,
    unit: str,
    batch_or_unit_id: str,
    expiry_at,
    status: str = InventoryItem.Status.AVAILABLE,
    source: str = InventoryItem.Source.MANUAL,
    reason: str = "Inventory created/updated",
) -> InventoryItem:
    if not blood_bank.is_verified:
        raise DomainError("Unverified blood banks cannot edit operational inventory.", code="institution_unverified")
    if quantity_available < 0:
        raise DomainError("Quantity cannot be negative.", code="invalid_quantity", field_errors={"quantity_available": ["Must be >= 0."]})

    item, created = InventoryItem.objects.select_for_update().get_or_create(
        blood_bank=blood_bank,
        batch_or_unit_id=batch_or_unit_id.strip(),
        defaults={
            "blood_group": blood_group,
            "component": component,
            "quantity_available": quantity_available,
            "unit": unit,
            "expiry_at": expiry_at,
            "status": status,
            "source": source,
            "last_verified_at": timezone.now(),
            "last_updated_by": actor,
            "is_synthetic": blood_bank.is_synthetic,
        },
    )
    if not created:
        old_qty = item.quantity_available
        old_status = item.status
        item.blood_group = blood_group
        item.component = component
        item.quantity_available = quantity_available
        item.unit = unit
        item.expiry_at = expiry_at
        item.status = status
        item.source = source
        item.last_verified_at = timezone.now()
        item.last_updated_by = actor
        item.save()
        log_audit_event(
            actor=actor,
            actor_role=actor_role,
            institution=blood_bank,
            action="INVENTORY_UPDATED",
            object_type="InventoryItem",
            object_id=item.id,
            reason=reason,
            metadata={"old_qty": old_qty, "new_qty": quantity_available, "old_status": old_status, "new_status": status},
        )
    else:
        log_audit_event(
            actor=actor,
            actor_role=actor_role,
            institution=blood_bank,
            action="INVENTORY_CREATED",
            object_type="InventoryItem",
            object_id=item.id,
            reason=reason,
            metadata={"blood_group": blood_group, "component": component, "quantity": quantity_available},
        )
    return item


@transaction.atomic
def adjust_inventory_stock(
    *,
    item: InventoryItem,
    actor,
    actor_role: str,
    new_quantity_available: int,
    new_status: str,
    reason: str,
) -> InventoryItem:
    if not item.blood_bank.is_verified:
        raise DomainError("Unverified blood banks cannot adjust operational inventory.", code="institution_unverified")
    if not reason or not reason.strip():
        raise DomainError("A reason is required for stock adjustments.", code="reason_required", field_errors={"reason": ["Reason is required."]})
    if new_quantity_available < 0:
        raise DomainError("Quantity cannot be negative.", code="invalid_quantity", field_errors={"quantity_available": ["Must be >= 0."]})

    locked = InventoryItem.objects.select_for_update().get(id=item.id)
    old_qty = locked.quantity_available
    old_status = locked.status
    locked.quantity_available = new_quantity_available
    locked.status = new_status
    locked.last_verified_at = timezone.now()
    locked.last_updated_by = actor
    locked.save()

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=locked.blood_bank,
        action="INVENTORY_ADJUSTED",
        object_type="InventoryItem",
        object_id=locked.id,
        reason=reason.strip(),
        metadata={"old_qty": old_qty, "new_qty": new_quantity_available, "old_status": old_status, "new_status": new_status},
    )
    return locked


@transaction.atomic
def verify_inventory_freshness(*, item: InventoryItem, actor, actor_role: str) -> InventoryItem:
    if not item.blood_bank.is_verified:
        raise DomainError("Unverified blood banks cannot verify operational inventory.", code="institution_unverified")
    locked = InventoryItem.objects.select_for_update().get(id=item.id)
    locked.last_verified_at = timezone.now()
    locked.last_updated_by = actor
    if locked.status == InventoryItem.Status.STALE_UNVERIFIED and not locked.is_expired:
        locked.status = InventoryItem.Status.AVAILABLE
    locked.save()
    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=locked.blood_bank,
        action="INVENTORY_FRESHNESS_VERIFIED",
        object_type="InventoryItem",
        object_id=locked.id,
        reason="Stock verified by blood bank staff",
    )
    return locked
