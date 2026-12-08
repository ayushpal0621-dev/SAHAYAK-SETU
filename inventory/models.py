from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta
from core.models import UUIDTimeStampedModel


class BloodGroup(models.TextChoices):
    A_POS = "A+", "A+"
    A_NEG = "A-", "A-"
    B_POS = "B+", "B+"
    B_NEG = "B-", "B-"
    AB_POS = "AB+", "AB+"
    AB_NEG = "AB-", "AB-"
    O_POS = "O+", "O+"
    O_NEG = "O-", "O-"


class BloodComponent(models.TextChoices):
    PRBC = "PRBC", "Packed Red Blood Cells (PRBC)"
    WHOLE_BLOOD = "WHOLE_BLOOD", "Whole Blood"
    FFP = "FFP", "Fresh Frozen Plasma (FFP)"
    PLATELETS = "PLATELETS", "Platelets"
    CRYOPRECIPITATE = "CRYOPRECIPITATE", "Cryoprecipitate"


class InventoryItem(UUIDTimeStampedModel):
    """Blood bank inventory batch/stock record with non-negative constraints and freshness tracking."""

    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        RESERVED = "RESERVED", "Reserved"
        ISSUED = "ISSUED", "Issued"
        EXPIRED = "EXPIRED", "Expired"
        QUARANTINED = "QUARANTINED", "Quarantined / Blocked"
        STALE_UNVERIFIED = "STALE_UNVERIFIED", "Stale / Unverified"

    class Unit(models.TextChoices):
        UNITS = "UNITS", "Units"
        ML = "ML", "mL"

    class Source(models.TextChoices):
        MANUAL = "MANUAL", "Manual Entry"
        BANK_SYNC = "BANK_SYNC", "Bank System Sync"
        SEED = "SEED", "Synthetic Seed"

    blood_bank = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.CASCADE,
        related_name="inventory_items",
    )
    blood_group = models.CharField(max_length=5, choices=BloodGroup.choices, db_index=True)
    component = models.CharField(max_length=24, choices=BloodComponent.choices, db_index=True)
    quantity_available = models.PositiveIntegerField(default=0)
    quantity_reserved = models.PositiveIntegerField(default=0)
    unit = models.CharField(max_length=12, choices=Unit.choices, default=Unit.UNITS)
    batch_or_unit_id = models.CharField(max_length=120, db_index=True)
    expiry_at = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.AVAILABLE, db_index=True)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    last_verified_at = models.DateTimeField(default=timezone.now, db_index=True)
    last_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="updated_inventory_items",
    )
    is_synthetic = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["expiry_at", "blood_group"]
        constraints = [
            models.CheckConstraint(check=Q(quantity_available__gte=0), name="inventory_available_non_negative"),
            models.CheckConstraint(check=Q(quantity_reserved__gte=0), name="inventory_reserved_non_negative"),
            models.UniqueConstraint(fields=["blood_bank", "batch_or_unit_id"], name="unique_batch_per_bank"),
        ]
        indexes = [
            models.Index(fields=["blood_bank", "blood_group", "component", "status"]),
            models.Index(fields=["status", "expiry_at", "last_verified_at"]),
        ]

    @property
    def is_expired(self) -> bool:
        return self.expiry_at <= timezone.now()

    @property
    def is_fresh(self) -> bool:
        hours = settings.SAHAYAK_SETU.get("INVENTORY_FRESHNESS_HOURS", 24)
        return self.last_verified_at >= timezone.now() - timedelta(hours=hours)

    @property
    def effective_status(self) -> str:
        if self.status in (self.Status.QUARANTINED, self.Status.ISSUED, self.Status.EXPIRED):
            return self.status
        if self.is_expired:
            return self.Status.EXPIRED
        if not self.is_fresh or self.status == self.Status.STALE_UNVERIFIED:
            return self.Status.STALE_UNVERIFIED
        if self.quantity_available == 0 and self.quantity_reserved > 0:
            return self.Status.RESERVED
        return self.status

    @property
    def is_eligible_for_confirmed_match(self) -> bool:
        return (
            self.effective_status == self.Status.AVAILABLE
            and self.quantity_available > 0
            and not self.is_expired
            and self.is_fresh
        )

    def __str__(self):
        return f"{self.blood_bank.name} | {self.blood_group} {self.component} ({self.quantity_available} avail)"
