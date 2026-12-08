import uuid
from django.conf import settings
from django.db import models
from core.models import UUIDTimeStampedModel, make_point

if getattr(settings, "USE_POSTGIS", True):
    from django.contrib.gis.db import models as gis_models
else:
    gis_models = None


class Vehicle(UUIDTimeStampedModel):
    """Approved EMS ambulance vehicle."""

    class VehicleStatus(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        ASSIGNED = "ASSIGNED", "Assigned"
        MAINTENANCE = "MAINTENANCE", "Out of Service"

    ems_institution = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.CASCADE,
        related_name="vehicles",
    )
    call_sign = models.CharField(max_length=64, unique=True)
    registration_number = models.CharField(max_length=64, unique=True)
    vehicle_type = models.CharField(max_length=64, default="ALS Ambulance")
    is_approved = models.BooleanField(default=True, db_index=True)
    status = models.CharField(max_length=20, choices=VehicleStatus.choices, default=VehicleStatus.AVAILABLE, db_index=True)
    assigned_crew_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="default_vehicles",
    )
    is_synthetic = models.BooleanField(default=False)

    class Meta:
        ordering = ["call_sign"]

    def __str__(self):
        return f"{self.call_sign} ({self.registration_number}) [{self.status}]"


def generate_trip_code() -> str:
    return f"TRP-{uuid.uuid4().hex[:8].upper()}"


class Trip(UUIDTimeStampedModel):
    """Emergency ambulance transport trip with full timestamped lifecycle."""

    class Status(models.TextChoices):
        ASSIGNED = "ASSIGNED", "Assigned"
        ACCEPTED = "ACCEPTED", "Accepted by Crew"
        AT_PICKUP = "AT_PICKUP", "At Pickup"
        EN_ROUTE = "EN_ROUTE", "En Route to Hospital"
        AT_HOSPITAL = "AT_HOSPITAL", "Arrived at Hospital"
        HANDOVER = "HANDOVER", "Handover Complete"
        CANCELLED = "CANCELLED", "Cancelled"

    trip_code = models.CharField(max_length=24, unique=True, default=generate_trip_code, db_index=True)
    ems_institution = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.CASCADE,
        related_name="ems_trips",
    )
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="trips")
    crew_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assigned_trips",
    )
    dispatcher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="dispatched_trips",
    )
    destination_hospital = models.ForeignKey(
        "institutions.Institution",
        on_delete=models.PROTECT,
        related_name="incoming_trips",
    )
    emergency_request = models.ForeignKey(
        "emergency_requests.EmergencyRequest",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="ambulance_trips",
    )

    pickup_address = models.CharField(max_length=255)
    pickup_lat = models.FloatField()
    pickup_lon = models.FloatField()
    if gis_models is not None:
        pickup_point = gis_models.PointField(srid=4326, null=True, blank=True)
    else:
        pickup_point = models.JSONField(null=True, blank=True)

    destination_lat = models.FloatField()
    destination_lon = models.FloatField()
    if gis_models is not None:
        destination_point = gis_models.PointField(srid=4326, null=True, blank=True)
    else:
        destination_point = models.JSONField(null=True, blank=True)

    # Minimum authorised emergency summary (no full report)
    emergency_summary = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ASSIGNED, db_index=True)

    # Lifecycle timestamps
    assigned_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    at_pickup_at = models.DateTimeField(null=True, blank=True)
    en_route_at = models.DateTimeField(null=True, blank=True)
    at_hospital_at = models.DateTimeField(null=True, blank=True)
    handover_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True, default="")

    # Latest ETA & route cache
    eta_minutes = models.PositiveIntegerField(null=True, blank=True)
    eta_source = models.CharField(max_length=64, blank=True, default="")
    eta_updated_at = models.DateTimeField(null=True, blank=True)
    route_geometry = models.JSONField(default=list, blank=True)
    gps_tracking_enabled = models.BooleanField(default=True)
    simulated_gps_mode = models.BooleanField(default=False)
    is_synthetic = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "destination_hospital"]),
            models.Index(fields=["crew_user", "status"]),
        ]

    @property
    def is_active_trip(self) -> bool:
        return self.status not in {self.Status.HANDOVER, self.Status.CANCELLED}

    def save(self, *args, **kwargs):
        if gis_models is not None:
            self.pickup_point = make_point(self.pickup_lon, self.pickup_lat)
            self.destination_point = make_point(self.destination_lon, self.destination_lat)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.trip_code} -> {self.destination_hospital.name} [{self.status}]"
