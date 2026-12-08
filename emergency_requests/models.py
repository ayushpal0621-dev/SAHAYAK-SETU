import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q
from core.models import UUIDTimeStampedModel
from inventory.models import BloodGroup, BloodComponent, InventoryItem


def generate_request_code() -> str:
    return f"REQ-{uuid.uuid4().hex[:8].upper()}"


class EmergencyRequest(UUIDTimeStampedModel):
    """Emergency blood coordination request with strict draft -> verified lifecycle."""

    class Urgency(models.TextChoices):
        CRITICAL = "CRITICAL", "Critical (Immediate)"
        HIGH = "HIGH", "High (< 2 hours)"
        ROUTINE = "ROUTINE", "Routine"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft (Unverified)"
        PUBLIC_UNVERIFIED = "PUBLIC_UNVERIFIED", "Public Unverified"
        VERIFIED = "VERIFIED", "Clinically Verified"
        SEARCHING = "SEARCHING", "Searching Blood Banks"
        PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED", "Partially Fulfilled"
        FULFILLED = "FULFILLED", "Fulfilled / Reserved"
        CLOSED = "CLOSED", "Closed"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"

    request_code = models.CharField(max_length=24, unique=True, default=generate_request_code, db_index=True)
    hospital = models.ForeignKey(
        "institutions.Institution",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="emergency_requests",
    )
    patient_reference = models.ForeignKey(
        "hospitals.PatientReference",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="emergency_requests",
    )
    patient_ref_text = models.CharField(max_length=120, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_requests",
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="verified_requests",
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    blood_group = models.CharField(max_length=5, choices=BloodGroup.choices, blank=True, default="", db_index=True)
    component = models.CharField(max_length=24, choices=BloodComponent.choices, blank=True, default="", db_index=True)
    quantity_requested = models.PositiveIntegerField(null=True, blank=True)
    quantity_reserved = models.PositiveIntegerField(default=0)
    quantity_fulfilled = models.PositiveIntegerField(default=0)
    unit = models.CharField(max_length=12, choices=InventoryItem.Unit.choices, default=InventoryItem.Unit.UNITS)
    urgency = models.CharField(max_length=16, choices=Urgency.choices, default=Urgency.HIGH, db_index=True)
    required_by = models.DateTimeField(null=True, blank=True, db_index=True)

    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT, db_index=True)
    current_tier = models.PositiveSmallIntegerField(default=0)
    shortage_escalated = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)

    is_public_submission = models.BooleanField(default=False, db_index=True)
    public_contact_ref = models.CharField(max_length=120, blank=True, default="")
    clinical_notes = models.TextField(blank=True, default="")
    duplicate_override_reason = models.TextField(blank=True, default="")
    cancellation_reason = models.TextField(blank=True, default="")
    closure_reason = models.TextField(blank=True, default="")
    idempotency_key = models.CharField(max_length=128, null=True, blank=True, unique=True)
    is_synthetic = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity_requested__isnull=True) | Q(quantity_requested__gt=0),
                name="request_quantity_positive",
            ),
            models.CheckConstraint(check=Q(quantity_reserved__gte=0), name="request_reserved_non_negative"),
            models.CheckConstraint(check=Q(quantity_fulfilled__gte=0), name="request_fulfilled_non_negative"),
        ]
        indexes = [
            models.Index(fields=["hospital", "status", "blood_group", "component"]),
            models.Index(fields=["status", "required_by"]),
        ]

    @property
    def remaining_quantity(self) -> int:
        req = self.quantity_requested or 0
        return max(0, req - self.quantity_reserved)

    @property
    def is_terminal(self) -> bool:
        return self.status in {self.Status.CLOSED, self.Status.CANCELLED, self.Status.EXPIRED}

    def __str__(self):
        return f"{self.request_code} | {self.blood_group or '?'} {self.component or '?'} [{self.status}]"


class ReportArtifact(UUIDTimeStampedModel):
    """Uploaded PDF/image clinical report stored in private storage with retention & checksum."""

    class OCRState(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"
        SKIPPED = "SKIPPED", "Skipped"

    emergency_request = models.ForeignKey(
        EmergencyRequest,
        on_delete=models.CASCADE,
        related_name="reports",
    )
    file = models.FileField(upload_to="reports/%Y/%m/%d/")
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    file_size_bytes = models.PositiveIntegerField()
    page_count = models.PositiveSmallIntegerField(default=1)
    checksum_sha256 = models.CharField(max_length=64, db_index=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="uploaded_reports",
    )
    retention_until = models.DateTimeField(db_index=True)
    ocr_state = models.CharField(max_length=20, choices=OCRState.choices, default=OCRState.PENDING)
    ocr_engine_version = models.CharField(max_length=120, blank=True, default="")
    ocr_processed_at = models.DateTimeField(null=True, blank=True)
    ocr_error_message = models.CharField(max_length=255, blank=True, default="")
    access_class = models.CharField(max_length=40, default="HOSPITAL_CLINICAL_ONLY")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Report {self.original_filename} for {self.emergency_request.request_code}"


class OCRField(UUIDTimeStampedModel):
    """Candidate field extracted from a ReportArtifact; never auto-verifies a request."""

    class VerificationStatus(models.TextChoices):
        EXTRACTED = "EXTRACTED", "Extracted (Unverified)"
        MANUALLY_ENTERED = "MANUALLY_ENTERED", "Manually Entered"
        CORRECTED = "CORRECTED", "Corrected by Clinician"
        CONFIRMED = "CONFIRMED", "Confirmed by Clinician"
        UNVERIFIED = "UNVERIFIED", "Unverified"
        CONFLICT = "CONFLICT", "Conflicting Values Detected"

    report_artifact = models.ForeignKey(
        ReportArtifact,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="ocr_fields",
    )
    emergency_request = models.ForeignKey(
        EmergencyRequest,
        on_delete=models.CASCADE,
        related_name="ocr_fields",
    )
    field_key = models.CharField(max_length=64, db_index=True)
    extracted_value = models.CharField(max_length=255, blank=True, default="")
    confidence = models.FloatField(default=0.0)
    is_low_confidence = models.BooleanField(default=False)
    has_conflict = models.BooleanField(default=False)
    conflict_values = models.JSONField(default=list, blank=True)
    source_page = models.PositiveSmallIntegerField(default=1)
    source_region = models.CharField(max_length=120, blank=True, default="")
    verification_status = models.CharField(
        max_length=24,
        choices=VerificationStatus.choices,
        default=VerificationStatus.EXTRACTED,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_ocr_fields",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["field_key", "source_page"]

    def __str__(self):
        return f"{self.field_key}={self.extracted_value} ({self.verification_status})"
