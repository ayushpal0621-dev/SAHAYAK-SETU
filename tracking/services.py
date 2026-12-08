from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from ambulances.models import Trip
from core.adapters.maps import get_maps_adapter
from core.exceptions import ConflictError
from tracking.models import LocationSample, PreAlert
from notifications.models import Alert
from notifications.services import create_and_send_alert_notification
from audit.services import log_audit_event


def send_hospital_pre_alert(*, trip: Trip, triggered_by: str = "ETA_THRESHOLD", actor=None) -> PreAlert:
    summary = (
        f"Incoming Ambulance {trip.vehicle.call_sign} ({trip.trip_code}) | "
        f"ETA: {trip.eta_minutes if trip.eta_minutes is not None else 'Unavailable'} min "
        f"({trip.eta_source or 'ESTIMATE'}) | {trip.emergency_summary or 'Emergency medical transport'}"
    )
    pre_alert = PreAlert.objects.create(
        trip=trip,
        destination_hospital=trip.destination_hospital,
        eta_minutes=trip.eta_minutes,
        eta_source=trip.eta_source,
        summary=summary[:255],
        triggered_by=triggered_by,
    )

    idem_key = f"prealert:{trip.id}:{pre_alert.id}"
    alert = Alert.objects.create(
        emergency_request=trip.emergency_request,
        target_institution=trip.destination_hospital,
        target_role="HOSPITAL_COORDINATOR",
        tier=1,
        request_version=1,
        channel="IN_APP",
        state=Alert.State.CREATED,
        title=f"PRE-ARRIVAL ALERT: {trip.trip_code} (ETA {trip.eta_minutes or '?'} min)",
        summary_payload={
            "trip_code": trip.trip_code,
            "vehicle_call_sign": trip.vehicle.call_sign,
            "destination": trip.destination_hospital.name,
            "eta_minutes": trip.eta_minutes,
            "eta_source": trip.eta_source,
            "emergency_summary": trip.emergency_summary,
        },
        eta_minutes=trip.eta_minutes,
        eta_source=trip.eta_source,
        idempotency_key=idem_key,
    )
    create_and_send_alert_notification(alert)

    log_audit_event(
        actor=actor,
        institution=trip.destination_hospital,
        action="HOSPITAL_PRE_ALERT_SENT",
        object_type="PreAlert",
        object_id=pre_alert.id,
        metadata={"trip_code": trip.trip_code, "eta_minutes": trip.eta_minutes, "triggered_by": triggered_by},
    )
    return pre_alert


@transaction.atomic
def record_location_sample(
    *,
    trip: Trip,
    latitude: float,
    longitude: float,
    accuracy_meters: float = 15.0,
    is_simulated: bool = False,
    actor=None,
) -> LocationSample:
    """FR-062..FR-066: Record GPS sample if trip is active; update route/ETA and send pre-alert on threshold."""
    locked = Trip.objects.select_for_update().select_related("destination_hospital", "vehicle").get(id=trip.id)
    if not locked.is_active_trip or not locked.gps_tracking_enabled:
        raise ConflictError("GPS tracking is stopped because the trip is completed or cancelled.", code="tracking_stopped")

    now = timezone.now()
    sample = LocationSample.objects.create(
        trip=locked,
        latitude=latitude,
        longitude=longitude,
        accuracy_meters=accuracy_meters,
        recorded_at=now,
        is_simulated=is_simulated,
    )

    old_eta = locked.eta_minutes
    maps = get_maps_adapter()
    route = maps.route(latitude, longitude, locked.destination_lat, locked.destination_lon)
    locked.eta_minutes = route.eta_minutes
    locked.eta_source = route.eta_source
    locked.eta_updated_at = now
    locked.route_geometry = route.geometry
    locked.save(update_fields=["eta_minutes", "eta_source", "eta_updated_at", "route_geometry", "updated_at"])

    # Trigger hospital pre-alert if within threshold or material ETA change (>= 3 min)
    threshold = settings.SAHAYAK_SETU.get("PRE_ALERT_ETA_MINUTES", 10)
    if route.eta_minutes is not None:
        has_existing = PreAlert.objects.filter(trip=locked).exists()
        if not has_existing and route.eta_minutes <= threshold:
            send_hospital_pre_alert(trip=locked, triggered_by="ETA_THRESHOLD", actor=actor)
        elif has_existing and old_eta is not None and abs(old_eta - route.eta_minutes) >= 3:
            send_hospital_pre_alert(trip=locked, triggered_by="ETA_CHANGE", actor=actor)

    return sample


def get_trip_tracking_state(trip: Trip) -> dict:
    """Return latest GPS, stale status (FR-065, T09), ETA estimate, and elapsed time."""
    latest = trip.location_samples.order_by("-recorded_at").first()
    stale_minutes = settings.SAHAYAK_SETU.get("GPS_STALE_MINUTES", 5)
    now = timezone.now()

    if latest:
        is_gps_stale = latest.recorded_at < (now - timedelta(minutes=stale_minutes))
        last_lat = latest.latitude
        last_lon = latest.longitude
        last_accuracy = latest.accuracy_meters
        last_recorded_at = latest.recorded_at.isoformat()
    else:
        is_gps_stale = True
        last_lat = trip.pickup_lat
        last_lon = trip.pickup_lon
        last_accuracy = None
        last_recorded_at = None

    start_ref = trip.accepted_at or trip.assigned_at
    end_ref = trip.handover_at or trip.cancelled_at or now
    elapsed_seconds = max(0, int((end_ref - start_ref).total_seconds()))

    return {
        "trip_id": str(trip.id),
        "trip_code": trip.trip_code,
        "status": trip.status,
        "gps_tracking_enabled": trip.gps_tracking_enabled,
        "is_gps_stale": is_gps_stale,
        "last_position": {
            "latitude": last_lat,
            "longitude": last_lon,
            "accuracy_meters": last_accuracy,
            "recorded_at": last_recorded_at,
        },
        "eta_minutes": None if is_gps_stale and trip.is_active_trip else trip.eta_minutes,
        "eta_is_estimate": True,
        "eta_source": "STALE_GPS_UNAVAILABLE" if is_gps_stale else trip.eta_source,
        "eta_updated_at": trip.eta_updated_at.isoformat() if trip.eta_updated_at else None,
        "route_geometry": trip.route_geometry,
        "elapsed_seconds": elapsed_seconds,
    }


def advance_simulated_gps(trip: Trip, actor=None) -> LocationSample:
    """Move simulated ambulance marker ~25% closer to destination along route_geometry."""
    latest = trip.location_samples.order_by("-recorded_at").first()
    cur_lat = latest.latitude if latest else trip.pickup_lat
    cur_lon = latest.longitude if latest else trip.pickup_lon

    next_lat = cur_lat + (trip.destination_lat - cur_lat) * 0.35
    next_lon = cur_lon + (trip.destination_lon - cur_lon) * 0.35
    return record_location_sample(
        trip=trip,
        latitude=round(next_lat, 6),
        longitude=round(next_lon, 6),
        accuracy_meters=8.0,
        is_simulated=True,
        actor=actor,
    )
