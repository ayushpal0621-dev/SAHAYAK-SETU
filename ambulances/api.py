from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.models import Role, User
from accounts.permissions import IsEMSDispatcher, IsEMSStaff, get_active_membership
from ambulances.models import Trip
from ambulances.services import create_trip, update_trip_status
from institutions.models import Institution
from tracking.services import (
    record_location_sample,
    get_trip_tracking_state,
    advance_simulated_gps,
    send_hospital_pre_alert,
)


def _serialize_trip(trip: Trip) -> dict:
    tracking = get_trip_tracking_state(trip)
    return {
        "id": str(trip.id),
        "trip_code": trip.trip_code,
        "vehicle_call_sign": trip.vehicle.call_sign,
        "crew_name": trip.crew_user.full_name,
        "destination_hospital_id": str(trip.destination_hospital_id),
        "destination_hospital_name": trip.destination_hospital.name,
        "pickup_address": trip.pickup_address,
        "pickup_lat": trip.pickup_lat,
        "pickup_lon": trip.pickup_lon,
        "destination_lat": trip.destination_lat,
        "destination_lon": trip.destination_lon,
        "emergency_summary": trip.emergency_summary,
        "status": trip.status,
        "simulated_gps_mode": trip.simulated_gps_mode,
        "tracking": tracking,
        "timestamps": {
            "assigned_at": trip.assigned_at.isoformat() if trip.assigned_at else None,
            "accepted_at": trip.accepted_at.isoformat() if trip.accepted_at else None,
            "at_pickup_at": trip.at_pickup_at.isoformat() if trip.at_pickup_at else None,
            "en_route_at": trip.en_route_at.isoformat() if trip.en_route_at else None,
            "at_hospital_at": trip.at_hospital_at.isoformat() if trip.at_hospital_at else None,
            "handover_at": trip.handover_at.isoformat() if trip.handover_at else None,
            "cancelled_at": trip.cancelled_at.isoformat() if trip.cancelled_at else None,
        },
    }


class EMSTripListCreateAPIView(APIView):
    permission_classes = [IsEMSStaff]

    def get(self, request):
        m = request.active_membership
        qs = Trip.objects.filter(ems_institution=m.institution).select_related(
            "vehicle", "crew_user", "destination_hospital"
        )
        # FR-061: Crew sees assigned trips only
        if m.role == Role.AMBULANCE_CREW:
            qs = qs.filter(crew_user=request.user)
        return Response({"results": [_serialize_trip(t) for t in qs.order_by("-created_at")[:50]]})

    def post(self, request):
        m = get_active_membership(request, allowed_roles={Role.EMS_DISPATCHER})
        if not m or not m.institution or not m.institution.is_verified:
            return Response({"code": "forbidden", "message": "Verified EMS dispatcher role required."}, status=status.HTTP_403_FORBIDDEN)

        crew = User.objects.filter(id=request.data.get("crew_user_id")).first()
        dest = Institution.objects.filter(
            id=request.data.get("destination_hospital_id"),
            institution_type=Institution.InstitutionType.HOSPITAL,
        ).first()
        if not crew or not dest:
            return Response(
                {"code": "validation_error", "message": "Valid crew_user_id and destination_hospital_id are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        trip = create_trip(
            ems_institution=m.institution,
            vehicle_id=request.data.get("vehicle_id"),
            crew_user=crew,
            dispatcher=request.user,
            destination_hospital=dest,
            pickup_address=request.data.get("pickup_address", "Emergency Pickup Point"),
            pickup_lat=float(request.data.get("pickup_lat")),
            pickup_lon=float(request.data.get("pickup_lon")),
            emergency_summary=request.data.get("emergency_summary", ""),
            simulated_gps_mode=bool(request.data.get("simulated_gps_mode", True)),
        )
        return Response(_serialize_trip(trip), status=status.HTTP_201_CREATED)


class EMSTripStatusAPIView(APIView):
    permission_classes = [IsEMSStaff]

    def post(self, request, trip_id):
        m = request.active_membership
        qs = Trip.objects.filter(id=trip_id, ems_institution=m.institution)
        if m.role == Role.AMBULANCE_CREW:
            qs = qs.filter(crew_user=request.user)
        trip = qs.first()
        if not trip:
            return Response({"code": "not_found", "message": "Trip not found."}, status=status.HTTP_404_NOT_FOUND)

        updated = update_trip_status(
            trip=trip,
            new_status=request.data.get("status"),
            actor=request.user,
            actor_role=m.role,
            reason=request.data.get("reason", ""),
        )
        return Response(_serialize_trip(updated))


class EMSTripLocationAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, trip_id):
        m = get_active_membership(request)
        if not m:
            return Response({"code": "forbidden", "message": "No active role."}, status=status.HTTP_403_FORBIDDEN)
        trip = Trip.objects.filter(id=trip_id).first()
        if not trip:
            return Response({"code": "not_found", "message": "Trip not found."}, status=status.HTTP_404_NOT_FOUND)
        if m.institution_id not in (trip.ems_institution_id, trip.destination_hospital_id) and m.role != Role.SYSTEM_ADMIN:
            return Response({"code": "forbidden", "message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        return Response(get_trip_tracking_state(trip))

    def post(self, request, trip_id):
        m = get_active_membership(request, allowed_roles={Role.AMBULANCE_CREW, Role.EMS_DISPATCHER})
        if not m:
            return Response({"code": "forbidden", "message": "EMS role required."}, status=status.HTTP_403_FORBIDDEN)
        trip = Trip.objects.filter(id=trip_id, ems_institution=m.institution).first()
        if not trip:
            return Response({"code": "not_found", "message": "Trip not found."}, status=status.HTTP_404_NOT_FOUND)
        if m.role == Role.AMBULANCE_CREW and trip.crew_user_id != request.user.id:
            return Response({"code": "forbidden", "message": "Not assigned to this trip."}, status=status.HTTP_403_FORBIDDEN)

        sample = record_location_sample(
            trip=trip,
            latitude=float(request.data.get("latitude")),
            longitude=float(request.data.get("longitude")),
            accuracy_meters=float(request.data.get("accuracy_meters", 15.0)),
            is_simulated=bool(request.data.get("is_simulated", False)),
            actor=request.user,
        )
        return Response(
            {
                "sample_id": str(sample.id),
                "tracking": get_trip_tracking_state(trip),
            },
            status=status.HTTP_201_CREATED,
        )


class EMSTripSimulateStepAPIView(APIView):
    permission_classes = [IsEMSStaff]

    def post(self, request, trip_id):
        m = request.active_membership
        trip = Trip.objects.filter(id=trip_id, ems_institution=m.institution).first()
        if not trip:
            return Response({"code": "not_found", "message": "Trip not found."}, status=status.HTTP_404_NOT_FOUND)
        advance_simulated_gps(trip, actor=request.user)
        trip.refresh_from_db()
        return Response(_serialize_trip(trip))


class EMSTripPreAlertAPIView(APIView):
    permission_classes = [IsEMSStaff]

    def post(self, request, trip_id):
        m = request.active_membership
        trip = Trip.objects.filter(id=trip_id, ems_institution=m.institution).first()
        if not trip:
            return Response({"code": "not_found", "message": "Trip not found."}, status=status.HTTP_404_NOT_FOUND)
        pre = send_hospital_pre_alert(trip=trip, triggered_by="DISPATCHER", actor=request.user)
        return Response({"pre_alert_id": str(pre.id), "summary": pre.summary}, status=status.HTTP_201_CREATED)
