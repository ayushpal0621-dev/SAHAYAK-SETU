from django.db import transaction
from django.utils import timezone
from ambulances.models import Vehicle, Trip
from core.adapters.maps import get_maps_adapter
from core.exceptions import DomainError, ConflictError
from audit.services import log_audit_event


ALLOWED_TRIP_TRANSITIONS = {
    Trip.Status.ASSIGNED: {Trip.Status.ACCEPTED, Trip.Status.CANCELLED},
    Trip.Status.ACCEPTED: {Trip.Status.AT_PICKUP, Trip.Status.EN_ROUTE, Trip.Status.CANCELLED},
    Trip.Status.AT_PICKUP: {Trip.Status.EN_ROUTE, Trip.Status.CANCELLED},
    Trip.Status.EN_ROUTE: {Trip.Status.AT_HOSPITAL, Trip.Status.CANCELLED},
    Trip.Status.AT_HOSPITAL: {Trip.Status.HANDOVER, Trip.Status.CANCELLED},
    Trip.Status.HANDOVER: set(),
    Trip.Status.CANCELLED: set(),
}


@transaction.atomic
def create_trip(
    *,
    ems_institution,
    vehicle_id,
    crew_user,
    dispatcher,
    destination_hospital,
    pickup_address: str,
    pickup_lat: float,
    pickup_lon: float,
    emergency_summary: str = "",
    emergency_request=None,
    simulated_gps_mode: bool = False,
) -> Trip:
    if not ems_institution.is_verified:
        raise DomainError("Unverified EMS institution cannot assign trips.", code="institution_unverified")

    vehicle = Vehicle.objects.select_for_update().get(id=vehicle_id, ems_institution=ems_institution)
    if not vehicle.is_approved:
        raise DomainError("Selected vehicle is not approved for dispatch.", code="vehicle_not_approved")
    if vehicle.status != Vehicle.VehicleStatus.AVAILABLE:
        raise ConflictError("Selected vehicle is not currently available.", code="vehicle_unavailable")

    dest_lat = destination_hospital.latitude if destination_hospital.latitude is not None else pickup_lat + 0.02
    dest_lon = destination_hospital.longitude if destination_hospital.longitude is not None else pickup_lon + 0.02

    maps = get_maps_adapter()
    route = maps.route(pickup_lat, pickup_lon, dest_lat, dest_lon)

    trip = Trip.objects.create(
        ems_institution=ems_institution,
        vehicle=vehicle,
        crew_user=crew_user,
        dispatcher=dispatcher,
        destination_hospital=destination_hospital,
        emergency_request=emergency_request,
        pickup_address=pickup_address.strip(),
        pickup_lat=pickup_lat,
        pickup_lon=pickup_lon,
        destination_lat=dest_lat,
        destination_lon=dest_lon,
        emergency_summary=emergency_summary.strip()[:255],
        status=Trip.Status.ASSIGNED,
        eta_minutes=route.eta_minutes,
        eta_source=route.eta_source,
        eta_updated_at=timezone.now(),
        route_geometry=route.geometry,
        simulated_gps_mode=simulated_gps_mode,
        is_synthetic=ems_institution.is_synthetic,
    )

    vehicle.status = Vehicle.VehicleStatus.ASSIGNED
    vehicle.save(update_fields=["status", "updated_at"])

    log_audit_event(
        actor=dispatcher,
        actor_role="EMS_DISPATCHER",
        institution=ems_institution,
        action="EMS_TRIP_ASSIGNED",
        object_type="Trip",
        object_id=trip.id,
        metadata={
            "trip_code": trip.trip_code,
            "vehicle": vehicle.call_sign,
            "destination": destination_hospital.name,
        },
    )
    return trip


@transaction.atomic
def update_trip_status(
    *,
    trip: Trip,
    new_status: str,
    actor,
    actor_role: str,
    reason: str = "",
) -> Trip:
    locked = Trip.objects.select_for_update().select_related("vehicle").get(id=trip.id)
    if new_status not in Trip.Status.values:
        raise DomainError("Invalid trip status.", code="invalid_status")

    allowed = ALLOWED_TRIP_TRANSITIONS.get(locked.status, set())
    if new_status not in allowed:
        raise ConflictError(
            f"Cannot transition trip from {locked.status} to {new_status}.",
            code="invalid_trip_transition",
        )

    now = timezone.now()
    locked.status = new_status
    if new_status == Trip.Status.ACCEPTED:
        locked.accepted_at = now
    elif new_status == Trip.Status.AT_PICKUP:
        locked.at_pickup_at = now
    elif new_status == Trip.Status.EN_ROUTE:
        locked.en_route_at = now
    elif new_status == Trip.Status.AT_HOSPITAL:
        locked.at_hospital_at = now
    elif new_status == Trip.Status.HANDOVER:
        locked.handover_at = now
        locked.gps_tracking_enabled = False
        locked.vehicle.status = Vehicle.VehicleStatus.AVAILABLE
        locked.vehicle.save(update_fields=["status", "updated_at"])
    elif new_status == Trip.Status.CANCELLED:
        locked.cancelled_at = now
        locked.cancellation_reason = reason.strip()
        locked.gps_tracking_enabled = False
        locked.vehicle.status = Vehicle.VehicleStatus.AVAILABLE
        locked.vehicle.save(update_fields=["status", "updated_at"])

    locked.save()

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=locked.ems_institution,
        action=f"EMS_TRIP_{new_status}",
        object_type="Trip",
        object_id=locked.id,
        reason=reason.strip(),
        metadata={"trip_code": locked.trip_code, "status": new_status},
    )
    return locked
