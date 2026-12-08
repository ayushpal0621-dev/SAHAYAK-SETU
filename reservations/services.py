from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from inventory.models import InventoryItem
from emergency_requests.models import EmergencyRequest
from notifications.models import Alert
from reservations.models import Reservation
from audit.services import log_audit_event
from core.exceptions import DomainError, ConflictError


@transaction.atomic
def create_atomic_reservation(
    *,
    emergency_request_id,
    inventory_item_id,
    quantity: int,
    actor,
    actor_role: str,
    alert_id=None,
    idempotency_key: str = None,
) -> Reservation:
    """
    SRS 14.2 Atomic Reservation Algorithm:
    Within one DB transaction, lock eligible inventory rows with select_for_update(),
    re-check status & available quantity, create reservation, update reserved/available
    quantity, and commit. Return 409 Conflict if insufficient or changed.
    """
    if quantity <= 0:
        raise DomainError("Reservation quantity must be positive.", code="invalid_quantity")

    if idempotency_key:
        existing = Reservation.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing

    # Lock inventory item and request in deterministic order to avoid deadlocks
    req = EmergencyRequest.objects.select_for_update().get(id=emergency_request_id)
    item = InventoryItem.objects.select_for_update().select_related("blood_bank").get(id=inventory_item_id)

    if req.is_terminal or req.status in {EmergencyRequest.Status.DRAFT, EmergencyRequest.Status.PUBLIC_UNVERIFIED}:
        raise ConflictError("Cannot reserve stock for an unverified, cancelled, expired, or closed request.", code="request_not_reservable")

    if not item.blood_bank.is_verified:
        raise DomainError("Unverified blood bank cannot reserve stock.", code="institution_unverified")

    if not item.is_eligible_for_confirmed_match:
        raise ConflictError(
            f"Inventory item is not eligible for reservation (effective status: {item.effective_status}).",
            code="inventory_ineligible",
        )

    if item.quantity_available < quantity:
        raise ConflictError(
            f"Insufficient available stock: requested {quantity}, available {item.quantity_available}.",
            code="insufficient_stock",
        )

    # Atomic stock deduction & reservation increment
    item.quantity_available -= quantity
    item.quantity_reserved += quantity
    if item.quantity_available == 0:
        item.status = InventoryItem.Status.RESERVED
    item.last_updated_by = actor
    item.save()

    expiry_minutes = settings.SAHAYAK_SETU.get("RESERVATION_EXPIRY_MINUTES", 45)
    alert = None
    if alert_id:
        alert = Alert.objects.filter(id=alert_id, emergency_request=req).first()
        if alert:
            alert.state = Alert.State.RESERVED
            alert.save(update_fields=["state", "updated_at"])

    reservation = Reservation.objects.create(
        emergency_request=req,
        inventory_item=item,
        blood_bank=item.blood_bank,
        alert=alert,
        quantity=quantity,
        confirmed_by=actor,
        status=Reservation.Status.RESERVED,
        expires_at=timezone.now() + timedelta(minutes=expiry_minutes),
        idempotency_key=idempotency_key or None,
    )

    req.quantity_reserved += quantity
    if req.remaining_quantity == 0:
        req.status = EmergencyRequest.Status.FULFILLED
        # Stop active alerts for this request once required quantity is reserved (FR-046)
        Alert.objects.filter(
            emergency_request=req,
            is_active=True,
        ).exclude(state__in=[Alert.State.RESERVED, Alert.State.DISPATCHED, Alert.State.RECEIVED]).update(
            is_active=False,
            state=Alert.State.CLOSED,
        )
    else:
        req.status = EmergencyRequest.Status.PARTIALLY_FULFILLED
    req.version += 1
    req.save()

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=item.blood_bank,
        action="RESERVATION_CREATED",
        object_type="Reservation",
        object_id=reservation.id,
        reason="Authorised blood bank stock reservation",
        metadata={
            "request_code": req.request_code,
            "quantity": quantity,
            "batch": item.batch_or_unit_id,
            "remaining_required": req.remaining_quantity,
        },
    )
    return reservation


@transaction.atomic
def dispatch_reservation(*, reservation: Reservation, actor, actor_role: str) -> Reservation:
    res = Reservation.objects.select_for_update().select_related("inventory_item", "emergency_request").get(id=reservation.id)
    if res.status != Reservation.Status.RESERVED:
        raise ConflictError("Only RESERVED allocations can be dispatched.", code="invalid_state")
    item = InventoryItem.objects.select_for_update().get(id=res.inventory_item_id)
    item.quantity_reserved = max(0, item.quantity_reserved - res.quantity)
    if item.quantity_available == 0 and item.quantity_reserved == 0:
        item.status = InventoryItem.Status.ISSUED
    item.save()

    res.status = Reservation.Status.DISPATCHED
    res.dispatched_at = timezone.now()
    res.save()

    if res.alert:
        res.alert.state = Alert.State.DISPATCHED
        res.alert.save(update_fields=["state", "updated_at"])

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=res.blood_bank,
        action="RESERVATION_DISPATCHED",
        object_type="Reservation",
        object_id=res.id,
        metadata={"request_code": res.emergency_request.request_code, "quantity": res.quantity},
    )
    return res


@transaction.atomic
def confirm_receipt_reservation(
    *,
    reservation: Reservation,
    actor,
    actor_role: str,
    has_discrepancy: bool = False,
    discrepancy_notes: str = "",
) -> Reservation:
    res = Reservation.objects.select_for_update().select_related("emergency_request").get(id=reservation.id)
    if res.status != Reservation.Status.DISPATCHED:
        raise ConflictError("Only DISPATCHED allocations can be confirmed as received.", code="invalid_state")

    res.status = Reservation.Status.DISCREPANCY if has_discrepancy else Reservation.Status.RECEIVED
    res.received_at = timezone.now()
    res.received_by = actor
    res.discrepancy_notes = discrepancy_notes.strip()
    res.save()

    if res.alert:
        res.alert.state = Alert.State.RECEIVED
        res.alert.is_active = False
        res.alert.save(update_fields=["state", "is_active", "updated_at"])

    req = EmergencyRequest.objects.select_for_update().get(id=res.emergency_request_id)
    if not has_discrepancy:
        req.quantity_fulfilled += res.quantity
        req.save(update_fields=["quantity_fulfilled", "updated_at"])

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=req.hospital,
        action="RESERVATION_RECEIPT_CONFIRMED" if not has_discrepancy else "RESERVATION_RECEIPT_DISCREPANCY",
        object_type="Reservation",
        object_id=res.id,
        reason=discrepancy_notes or "Hospital receipt confirmed",
        metadata={"request_code": req.request_code, "quantity": res.quantity},
    )
    return res


@transaction.atomic
def release_reservation(
    *,
    reservation: Reservation,
    actor=None,
    actor_role: str = "SYSTEM",
    reason: str = "Released",
    expired: bool = False,
) -> Reservation:
    res = Reservation.objects.select_for_update().select_related("inventory_item", "emergency_request").get(id=reservation.id)
    if res.status != Reservation.Status.RESERVED:
        raise ConflictError("Only active RESERVED allocations can be released.", code="invalid_state")

    item = InventoryItem.objects.select_for_update().get(id=res.inventory_item_id)
    item.quantity_reserved = max(0, item.quantity_reserved - res.quantity)
    item.quantity_available += res.quantity
    if not item.is_expired and item.status == InventoryItem.Status.RESERVED:
        item.status = InventoryItem.Status.AVAILABLE
    item.save()

    req = EmergencyRequest.objects.select_for_update().get(id=res.emergency_request_id)
    req.quantity_reserved = max(0, req.quantity_reserved - res.quantity)
    if not req.is_terminal:
        req.status = (
            EmergencyRequest.Status.PARTIALLY_FULFILLED
            if req.quantity_reserved > 0
            else EmergencyRequest.Status.SEARCHING
        )
        req.version += 1
    req.save()

    res.status = Reservation.Status.EXPIRED if expired else Reservation.Status.RELEASED
    res.release_reason = reason
    res.save()

    if res.alert:
        res.alert.state = Alert.State.EXPIRED if expired else Alert.State.RELEASED
        res.alert.is_active = False
        res.alert.save(update_fields=["state", "is_active", "updated_at"])

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=res.blood_bank,
        action="RESERVATION_EXPIRED" if expired else "RESERVATION_RELEASED",
        object_type="Reservation",
        object_id=res.id,
        reason=reason,
        metadata={"request_code": req.request_code, "quantity": res.quantity},
    )
    return res


def release_expired_reservations() -> int:
    now = timezone.now()
    expired_ids = list(
        Reservation.objects.filter(status=Reservation.Status.RESERVED, expires_at__lte=now).values_list("id", flat=True)
    )
    count = 0
    for res_id in expired_ids:
        try:
            res = Reservation.objects.get(id=res_id)
            release_reservation(reservation=res, reason="Reservation expiry policy reached", expired=True)
            count += 1
        except ConflictError:
            continue
    return count
