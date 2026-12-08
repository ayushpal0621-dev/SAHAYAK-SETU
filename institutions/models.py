from django.conf import settings
from django.db import models
from core.models import UUIDTimeStampedModel, make_point

if getattr(settings, "USE_POSTGIS", True):
    from django.contrib.gis.db import models as gis_models
else:
    gis_models = None


class Institution(UUIDTimeStampedModel):
    """Hospital, Blood Bank, or EMS Operator institution."""

    class InstitutionType(models.TextChoices):
        HOSPITAL = "HOSPITAL", "Hospital"
        BLOOD_BANK = "BLOOD_BANK", "Blood Bank"
        EMS = "EMS", "Ambulance / EMS"

    class VerificationStatus(models.TextChoices):
        PENDING = "PENDING", "Pending Verification"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Rejected"
        SUSPENDED = "SUSPENDED", "Suspended"

    name = models.CharField(max_length=255)
    institution_type = models.CharField(max_length=20, choices=InstitutionType.choices, db_index=True)
    registration_ref = models.CharField(max_length=120, unique=True)
    address = models.TextField()
    city = models.CharField(max_length=120, db_index=True)
    region = models.CharField(max_length=120, db_index=True, default="Central")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    if gis_models is not None:
        location = gis_models.PointField(srid=4326, null=True, blank=True, spatial_index=True)
    else:
        location = models.JSONField(null=True, blank=True)

    verification_status = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.PENDING,
        db_index=True,
    )
    verification_reason = models.TextField(blank=True, default="")
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="verified_institutions",
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    contact_phone = models.CharField(max_length=40, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    is_synthetic = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["institution_type", "verification_status", "is_active"]),
            models.Index(fields=["city", "region"]),
        ]

    @property
    def is_verified(self) -> bool:
        return self.verification_status == self.VerificationStatus.VERIFIED and self.is_active

    def save(self, *args, **kwargs):
        if self.latitude is not None and self.longitude is not None and gis_models is not None:
            self.location = make_point(self.longitude, self.latitude)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.get_institution_type_display()})"
