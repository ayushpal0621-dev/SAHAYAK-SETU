import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q
from core.models import UUIDTimeStampedModel


class Reservation(UUIDTimeStampedModel):
    """
    Authorised temporary allocation of confirmed blood stock.
    Created ONLY inside an atomic DB transaction with select_for_update().
    """

    class Status(models.TextChoices):
        RESERVED = "RESERVED", "Reserved"
        DISPATCHED = "DISPATCHED", "Dispatched"
        RECEIVED = "RECEIVED", "Received by Hospital"
        DISCREPANCY = "DISCREPANCY", "Receipt Discrepancy"
        RELEASED = "RELEASED", "Released"
        EXPIRED = "EXPIRED", "Expired"

    emergency_request = models.ForeignKey(
        "emergency_requests.EmergencyRequest",
        on_delete=models.CASCADE,
        related_name="reservations",
    )
    inventory_item = models.ForeignKey(
        "inventory.InventoryItem",
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    blood_bank = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.CASCADE,
        related_name="reservations",
    )
    alert = models.ForeignKey(
        "notifications.Alert",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reservations",
    )
    quantity = models.PositiveIntegerField()
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="confirmed_reservations",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RESERVED, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    transaction_ref = models.CharField(max_length=64, unique=True, default=uuid.uuid4)
    idempotency_key = models.CharField(max_length=180, null=True, blank=True, unique=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="received_reservations",
    )
    release_reason = models.TextField(blank=True, default="")
    discrepancy_notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name="reservation_quantity_positive"),
        ]
        indexes = [
            models.Index(fields=["emergency_request", "status"]),
            models.Index(fields=["blood_bank", "status"]),
            models.Index(fields=["status", "expires_at"]),
        ]

    def __str__(self):
        return f"Reservation {self.quantity} units for {self.emergency_request.request_code} [{self.status}]"
