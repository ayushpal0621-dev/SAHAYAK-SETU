from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from core.adapters.notifications import get_notification_adapter
from notifications.models import Alert, BankResponse, NotificationDelivery
from audit.services import log_audit_event
from core.exceptions import DomainError, ConflictError


def build_privacy_minimized_bank_payload(emergency_request, eta_minutes=None, eta_source="", is_fallback=False) -> dict:
    """
    SRS 10.1 & FR-052:
    Show urgency, blood group/component, quantity, required-by time, verified facility, ETA.
    Never include full medical report, patient name, or phone number.
    """
    return {
        "request_code": emergency_request.request_code,
        "urgency": emergency_request.urgency,
        "blood_group": emergency_request.blood_group,
        "component": emergency_request.component,
        "quantity_requested": emergency_request.quantity_requested,
        "remaining_quantity": emergency_request.remaining_quantity,
        "unit": emergency_request.unit,
        "required_by": emergency_request.required_by.isoformat() if emergency_request.required_by else None,
        "hospital_name": emergency_request.hospital.name if emergency_request.hospital else "Verified Hospital",
        "eta_minutes": eta_minutes,
        "eta_source": eta_source,
        "is_straight_line_fallback": is_fallback,
    }


def dispatch_delivery(delivery: NotificationDelivery, simulate_failure: bool = False) -> NotificationDelivery:
    """Attempt delivery via provider adapter; record evidence or schedule bounded retry."""
    adapter = get_notification_adapter()
    alert = delivery.alert
    receipt = adapter.send(
        recipient=str(alert.target_institution_id),
        title=alert.title,
        payload=alert.summary_payload,
        simulate_failure=simulate_failure,
    )
    now = timezone.now()
    if receipt.accepted:
        delivery.provider_name = receipt.provider_name
        delivery.provider_message_id = receipt.provider_message_id
        delivery.sent_at = now
        if receipt.delivered:
            delivery.state = NotificationDelivery.State.DELIVERED
            delivery.delivered_at = now
            if alert.state in (Alert.State.CREATED, Alert.State.QUEUED, Alert.State.FAILED):
                alert.state = Alert.State.DELIVERED
                alert.sent_at = now
                alert.delivered_at = now
                alert.save(update_fields=["state", "sent_at", "delivered_at", "updated_at"])
        else:
            delivery.state = NotificationDelivery.State.SENT
            if alert.state in (Alert.State.CREATED, Alert.State.QUEUED, Alert.State.FAILED):
                alert.state = Alert.State.SENT
                alert.sent_at = now
                alert.save(update_fields=["state", "sent_at", "updated_at"])
        delivery.error_code = ""
        delivery.error_message = ""
        delivery.next_retry_at = None
    else:
        delivery.provider_name = receipt.provider_name
        delivery.state = NotificationDelivery.State.FAILED
        delivery.error_code = receipt.error_code
        delivery.error_message = receipt.error_message
        if delivery.retry_count < delivery.max_retries:
            backoff_seconds = 30 * (2 ** delivery.retry_count)
            delivery.next_retry_at = now + timedelta(seconds=backoff_seconds)
        else:
            delivery.next_retry_at = None
        if alert.state in (Alert.State.CREATED, Alert.State.QUEUED):
            alert.state = Alert.State.FAILED
            alert.save(update_fields=["state", "updated_at"])

    delivery.save()
    return delivery


def create_and_send_alert_notification(alert: Alert, simulate_failure: bool = False) -> NotificationDelivery:
    max_retries = settings.SAHAYAK_SETU.get("NOTIFICATION_MAX_RETRIES", 3)
    delivery = NotificationDelivery.objects.create(
        alert=alert,
        channel=alert.channel,
        state=NotificationDelivery.State.QUEUED,
        max_retries=max_retries,
    )
    return dispatch_delivery(delivery, simulate_failure=simulate_failure)


def retry_failed_delivery(delivery: NotificationDelivery, simulate_failure: bool = False) -> NotificationDelivery:
    if delivery.retry_count >= delivery.max_retries:
        raise DomainError("Maximum retry limit reached for this notification.", code="max_retries_exceeded")
    delivery.retry_count += 1
    delivery.state = NotificationDelivery.State.QUEUED
    delivery.save(update_fields=["retry_count", "state", "updated_at"])
    return dispatch_delivery(delivery, simulate_failure=simulate_failure)


@transaction.atomic
def record_bank_response(
    *,
    alert: Alert,
    responder,
    actor_role: str,
    response_type: str,
    offered_quantity: int = 0,
    note_code: str = "",
    notes: str = "",
    idempotency_key: str = None,
) -> BankResponse:
    """
    Record a blood bank's structured response (AVAILABLE / PARTIAL / UNAVAILABLE / CLARIFICATION).
    Note: A response is NOT a reservation (FR-035).
    """
    if idempotency_key:
        existing = BankResponse.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing

    locked_alert = Alert.objects.select_for_update(of=("self",)).select_related("emergency_request", "target_institution").get(id=alert.id)
    req = locked_alert.emergency_request

    if not locked_alert.is_active or (req and req.is_terminal):
        raise ConflictError(
            "This alert is no longer active because the request was cancelled, expired, or closed.",
            code="alert_inactive",
        )

    if response_type in (BankResponse.ResponseType.AVAILABLE, BankResponse.ResponseType.PARTIAL) and offered_quantity <= 0:
        raise DomainError(
            "Offered quantity must be greater than 0 for AVAILABLE or PARTIAL responses.",
            code="invalid_quantity",
            field_errors={"offered_quantity": ["Must be > 0."]},
        )

    resp = BankResponse.objects.create(
        alert=locked_alert,
        responder=responder,
        response_type=response_type,
        offered_quantity=offered_quantity if response_type in (BankResponse.ResponseType.AVAILABLE, BankResponse.ResponseType.PARTIAL) else 0,
        note_code=note_code,
        notes=notes,
        idempotency_key=idempotency_key or None,
    )

    locked_alert.responded_at = timezone.now()
    if response_type in (BankResponse.ResponseType.AVAILABLE, BankResponse.ResponseType.PARTIAL):
        locked_alert.state = Alert.State.CONFIRMED
    else:
        locked_alert.state = Alert.State.RESPONDED
    locked_alert.save(update_fields=["state", "responded_at", "updated_at"])

    log_audit_event(
        actor=responder,
        actor_role=actor_role,
        institution=locked_alert.target_institution,
        action="BANK_ALERT_RESPONDED",
        object_type="BankResponse",
        object_id=resp.id,
        metadata={
            "request_code": req.request_code if req else None,
            "response_type": response_type,
            "offered_quantity": resp.offered_quantity,
        },
    )
    return resp
