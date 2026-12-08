from django.db import connection
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.models import User
from accounts.permissions import IsSystemAdmin
from accounts.services import set_user_activation
from ambulances.models import Trip
from audit.models import AuditEvent
from core.adapters.maps import get_maps_adapter
from core.adapters.notifications import get_notification_adapter
from core.adapters.ocr import get_ocr_adapter
from emergency_requests.models import EmergencyRequest
from institutions.models import Institution
from institutions.services import update_institution_verification
from inventory.models import InventoryItem
from notifications.models import NotificationDelivery
from tracking.services import get_trip_tracking_state


class AdminOperationsAPIView(APIView):
    """FR-072: Operational health & monitoring dashboard (never exposes raw clinical reports)."""
    permission_classes = [IsSystemAdmin]

    def get(self, request):
        all_items = list(InventoryItem.objects.all())
        stale_count = sum(1 for i in all_items if not i.is_fresh)
        active_trips = Trip.objects.exclude(status__in=[Trip.Status.HANDOVER, Trip.Status.CANCELLED])
        stale_gps_count = sum(1 for t in active_trips if get_trip_tracking_state(t)["is_gps_stale"])

        db_ok = True
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            db_ok = False

        return Response(
            {
                "metrics": {
                    "total_institutions": Institution.objects.count(),
                    "pending_verification": Institution.objects.filter(
                        verification_status=Institution.VerificationStatus.PENDING
                    ).count(),
                    "active_emergency_requests": EmergencyRequest.objects.filter(
                        status__in=[
                            EmergencyRequest.Status.VERIFIED,
                            EmergencyRequest.Status.SEARCHING,
                            EmergencyRequest.Status.PARTIALLY_FULFILLED,
                        ]
                    ).count(),
                    "unresolved_shortages": EmergencyRequest.objects.filter(
                        shortage_escalated=True
                    ).exclude(status__in=[EmergencyRequest.Status.CLOSED, EmergencyRequest.Status.CANCELLED]).count(),
                    "stale_inventory_count": stale_count,
                    "active_trips_count": active_trips.count(),
                    "stale_gps_trips_count": stale_gps_count,
                    "failed_notifications_count": NotificationDelivery.objects.filter(
                        state=NotificationDelivery.State.FAILED
                    ).count(),
                },
                "health": {
                    "database": db_ok,
                    "ocr_adapter": get_ocr_adapter().health().__dict__,
                    "maps_adapter": get_maps_adapter().health().__dict__,
                    "notification_adapter": get_notification_adapter().health().__dict__,
                },
            }
        )


class AdminVerifyInstitutionAPIView(APIView):
    permission_classes = [IsSystemAdmin]

    def post(self, request, institution_id):
        inst = Institution.objects.filter(id=institution_id).first()
        if not inst:
            return Response({"code": "not_found", "message": "Institution not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = update_institution_verification(
            institution=inst,
            new_status=request.data.get("status"),
            reason=request.data.get("reason", ""),
            actor=request.user,
        )
        return Response(
            {
                "id": str(updated.id),
                "name": updated.name,
                "verification_status": updated.verification_status,
                "verification_reason": updated.verification_reason,
            }
        )


class AdminUserStatusAPIView(APIView):
    permission_classes = [IsSystemAdmin]

    def post(self, request, user_id):
        target = User.objects.filter(id=user_id).first()
        if not target:
            return Response({"code": "not_found", "message": "User not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = set_user_activation(
            target_user=target,
            is_active=bool(request.data.get("is_active", target.is_active)),
            is_suspended=bool(request.data.get("is_suspended", target.is_suspended)),
            reason=request.data.get("reason", ""),
            actor=request.user,
        )
        return Response(
            {
                "id": str(updated.id),
                "username": updated.username,
                "is_active": updated.is_active,
                "is_suspended": updated.is_suspended,
            }
        )


class AdminAuditListAPIView(APIView):
    permission_classes = [IsSystemAdmin]

    def get(self, request):
        events = AuditEvent.objects.select_related("actor", "institution").order_by("-created_at")[:100]
        return Response(
            {
                "results": [
                    {
                        "id": str(ev.id),
                        "action": ev.action,
                        "actor": ev.actor.username if ev.actor else "system",
                        "actor_role": ev.actor_role,
                        "institution": ev.institution.name if ev.institution else None,
                        "object_type": ev.object_type,
                        "object_id": ev.object_id,
                        "reason": ev.reason,
                        "is_security_event": ev.is_security_event,
                        "metadata": ev.metadata,
                        "created_at": ev.created_at.isoformat(),
                    }
                    for ev in events
                ]
            }
        )
