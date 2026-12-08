from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.permissions import IsVerifiedBloodBankStaff, get_active_membership
from notifications.models import Alert, NotificationDelivery
from notifications.services import record_bank_response, retry_failed_delivery


class AlertListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        m = get_active_membership(request)
        if not m:
            return Response({"results": []})
        qs = Alert.objects.select_related("target_institution", "emergency_request").prefetch_related("responses", "deliveries")
        if m.role != "SYSTEM_ADMIN":
            qs = qs.filter(target_institution=m.institution)
        alerts = []
        for a in qs.order_by("-created_at")[:50]:
            latest_del = a.deliveries.first()
            alerts.append(
                {
                    "id": str(a.id),
                    "title": a.title,
                    "state": a.state,
                    "tier": a.tier,
                    "is_active": a.is_active,
                    "eta_minutes": a.eta_minutes,
                    "eta_source": a.eta_source,
                    "distance_km": a.distance_km,
                    "is_straight_line_fallback": a.is_straight_line_fallback,
                    "summary_payload": a.summary_payload,
                    "emergency_request_id": str(a.emergency_request_id) if a.emergency_request_id else None,
                    "delivery_state": latest_del.state if latest_del else None,
                    "delivery_error": latest_del.error_message if latest_del else "",
                    "retry_count": latest_del.retry_count if latest_del else 0,
                    "created_at": a.created_at.isoformat(),
                }
            )
        return Response({"results": alerts})


class AlertRespondAPIView(APIView):
    permission_classes = [IsVerifiedBloodBankStaff]
    throttle_scope = "alert"

    def post(self, request, alert_id):
        m = request.active_membership
        alert = Alert.objects.filter(id=alert_id, target_institution=m.institution).first()
        if not alert:
            return Response({"code": "not_found", "message": "Alert not found."}, status=status.HTTP_404_NOT_FOUND)
        resp = record_bank_response(
            alert=alert,
            responder=request.user,
            actor_role=m.role,
            response_type=request.data.get("response_type"),
            offered_quantity=int(request.data.get("offered_quantity") or 0),
            note_code=request.data.get("note_code", ""),
            notes=request.data.get("notes", ""),
            idempotency_key=request.headers.get("Idempotency-Key") or request.data.get("idempotency_key"),
        )
        return Response(
            {
                "id": str(resp.id),
                "alert_id": str(alert.id),
                "response_type": resp.response_type,
                "offered_quantity": resp.offered_quantity,
                "created_at": resp.created_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class NotificationRetryAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, delivery_id):
        delivery = NotificationDelivery.objects.filter(id=delivery_id).first()
        if not delivery:
            return Response({"code": "not_found", "message": "Delivery not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = retry_failed_delivery(delivery)
        return Response({"id": str(updated.id), "state": updated.state, "retry_count": updated.retry_count})
