from django.conf import settings
from django.db import models
from django.db.models import Q
from core.models import UUIDTimeStampedModel


class Alert(UUIDTimeStampedModel):
    """
    Emergency alert sent to a participating blood bank (or coordinator/hospital).
    Idempotency & duplicate suppression: at most one active alert per request/facility/tier/version.
    """

    class State(models.TextChoices):
        CREATED = "CREATED", "Created"
        QUEUED = "QUEUED", "Queued"
        SENT = "SENT", "Sent"
        DELIVERED = "DELIVERED", "Delivered"
        FAILED = "FAILED", "Failed"
        RESPONDED = "RESPONDED", "Responded"
        CONFIRMED = "CONFIRMED", "Confirmed"
        RESERVED = "RESERVED", "Reserved"
        DISPATCHED = "DISPATCHED", "Dispatched"
        RECEIVED = "RECEIVED", "Received"
        CLOSED = "CLOSED", "Closed"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"
        RELEASED = "RELEASED", "Released"

    emergency_request = models.ForeignKey(
        "emergency_requests.EmergencyRequest",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="alerts",
    )
    target_institution = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.CASCADE,
        related_name="received_alerts",
    )
    target_role = models.CharField(max_length=40, blank=True, default="")
    tier = models.PositiveSmallIntegerField(default=1)
    request_version = models.PositiveIntegerField(default=1)
    channel = models.CharField(max_length=32, default="IN_APP")
    state = models.CharField(max_length=24, choices=State.choices, default=State.CREATED, db_index=True)

    # Concise, privacy-minimized payload (no full report, no patient name/phone)
    title = models.CharField(max_length=180)
    summary_payload = models.JSONField(default=dict)
    eta_minutes = models.PositiveIntegerField(null=True, blank=True)
    eta_source = models.CharField(max_length=40, blank=True, default="")
    distance_km = models.FloatField(null=True, blank=True)
    is_straight_line_fallback = models.BooleanField(default=False)

    idempotency_key = models.CharField(max_length=180, unique=True)
    is_active = models.BooleanField(default=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["target_institution", "state", "is_active"]),
            models.Index(fields=["emergency_request", "tier", "request_version"]),
        ]

    def __str__(self):
        return f"Alert to {self.target_institution.name} [{self.state}]"


class BankResponse(UUIDTimeStampedModel):
    """Structured blood bank response to an Alert. Not a reservation by itself."""

    class ResponseType(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        PARTIAL = "PARTIAL", "Partial Availability"
        UNAVAILABLE = "UNAVAILABLE", "Unavailable"
        CLARIFICATION = "CLARIFICATION", "Needs Clarification"

    alert = models.ForeignKey(Alert, on_delete=models.CASCADE, related_name="responses")
    responder = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="bank_responses",
    )
    response_type = models.CharField(max_length=24, choices=ResponseType.choices, db_index=True)
    offered_quantity = models.PositiveIntegerField(default=0)
    note_code = models.CharField(max_length=64, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    idempotency_key = models.CharField(max_length=180, null=True, blank=True, unique=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(check=Q(offered_quantity__gte=0), name="bank_response_qty_non_negative"),
        ]

    def __str__(self):
        return f"{self.response_type} ({self.offered_quantity}) for {self.alert_id}"


class NotificationDelivery(UUIDTimeStampedModel):
    """Tracks provider dispatch attempts, bounded retries, and delivery evidence."""

    class State(models.TextChoices):
        CREATED = "CREATED", "Created"
        QUEUED = "QUEUED", "Queued"
        SENT = "SENT", "Sent (Provider Accepted)"
        DELIVERED = "DELIVERED", "Delivered (Confirmed)"
        FAILED = "FAILED", "Failed"

    alert = models.ForeignKey(Alert, on_delete=models.CASCADE, related_name="deliveries")
    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="notification_deliveries",
    )
    channel = models.CharField(max_length=32, default="IN_APP")
    provider_name = models.CharField(max_length=64, default="simulated")
    provider_message_id = models.CharField(max_length=128, blank=True, default="")
    state = models.CharField(max_length=24, choices=State.choices, default=State.CREATED, db_index=True)
    retry_count = models.PositiveSmallIntegerField(default=0)
    max_retries = models.PositiveSmallIntegerField(default=3)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Delivery {self.provider_name} [{self.state}] (retries={self.retry_count})"
