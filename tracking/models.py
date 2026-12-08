from django.conf import settings
from django.db import models
from core.models import UUIDTimeStampedModel, make_point

if getattr(settings, "USE_POSTGIS", True):
    from django.contrib.gis.db import models as gis_models
else:
    gis_models = None


class LocationSample(UUIDTimeStampedModel):
    """GPS telemetry sample for an active Trip."""

    trip = models.ForeignKey("ambulances.Trip", on_delete=models.CASCADE, related_name="location_samples")
    latitude = models.FloatField()
    longitude = models.FloatField()
    if gis_models is not None:
        point = gis_models.PointField(srid=4326, null=True, blank=True, spatial_index=True)
    else:
        point = models.JSONField(null=True, blank=True)
    accuracy_meters = models.FloatField(default=15.0)
    recorded_at = models.DateTimeField(db_index=True)
    is_simulated = models.BooleanField(default=False)
    access_class = models.CharField(max_length=40, default="EMS_AND_DESTINATION_HOSPITAL")

    class Meta:
        ordering = ["-recorded_at"]
        indexes = [
            models.Index(fields=["trip", "recorded_at"]),
        ]

    def save(self, *args, **kwargs):
        if gis_models is not None:
            self.point = make_point(self.longitude, self.latitude)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.trip.trip_code} @ ({self.latitude:.4f}, {self.longitude:.4f})"


class PreAlert(UUIDTimeStampedModel):
    """Hospital pre-arrival alert sent when ETA threshold is reached or dispatcher triggers it."""

    trip = models.ForeignKey("ambulances.Trip", on_delete=models.CASCADE, related_name="pre_alerts")
    destination_hospital = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.CASCADE,
        related_name="pre_alerts",
    )
    eta_minutes = models.PositiveIntegerField(null=True, blank=True)
    eta_source = models.CharField(max_length=64, blank=True, default="")
    summary = models.CharField(max_length=255)
    triggered_by = models.CharField(max_length=40, default="ETA_THRESHOLD")  # ETA_THRESHOLD | DISPATCHER | ETA_CHANGE
    is_acknowledged = models.BooleanField(default=False)
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"PreAlert {self.trip.trip_code} -> {self.destination_hospital.name} (ETA {self.eta_minutes}m)"
