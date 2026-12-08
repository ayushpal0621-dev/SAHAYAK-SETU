from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.permissions import IsVerifiedBloodBankStaff, IsVerifiedHospitalStaff, get_active_membership
from reservations.models import Reservation
from reservations.services import (
    create_atomic_reservation,
    dispatch_reservation,
    confirm_receipt_reservation,
    release_reservation,
)


def _serialize_reservation(r: Reservation) -> dict:
    return {
        "id": str(r.id),
        "emergency_request_id": str(r.emergency_request_id),
        "request_code": r.emergency_request.request_code,
        "blood_bank_id": str(r.blood_bank_id),
        "blood_bank_name": r.blood_bank.name,
        "inventory_item_id": str(r.inventory_item_id),
        "batch_or_unit_id": r.inventory_item.batch_or_unit_id,
        "blood_group": r.inventory_item.blood_group,
        "component": r.inventory_item.component,
        "quantity": r.quantity,
        "status": r.status,
        "expires_at": r.expires_at.isoformat(),
        "transaction_ref": r.transaction_ref,
        "created_at": r.created_at.isoformat(),
    }


class ReservationListCreateAPIView(APIView):
    permission_classes = [IsVerifiedBloodBankStaff]

    def get(self, request):
        m = request.active_membership
        qs = Reservation.objects.filter(blood_bank=m.institution).select_related(
            "emergency_request", "blood_bank", "inventory_item"
        ).order_by("-created_at")[:50]
        return Response({"results": [_serialize_reservation(r) for r in qs]})

    def post(self, request):
        m = request.active_membership
        res = create_atomic_reservation(
            emergency_request_id=request.data.get("emergency_request_id"),
            inventory_item_id=request.data.get("inventory_item_id"),
            quantity=int(request.data.get("quantity", 0)),
            actor=request.user,
            actor_role=m.role,
            alert_id=request.data.get("alert_id"),
            idempotency_key=request.headers.get("Idempotency-Key") or request.data.get("idempotency_key"),
        )
        return Response(_serialize_reservation(res), status=status.HTTP_201_CREATED)


class ReservationDispatchAPIView(APIView):
    permission_classes = [IsVerifiedBloodBankStaff]

    def post(self, request, reservation_id):
        m = request.active_membership
        res = Reservation.objects.filter(id=reservation_id, blood_bank=m.institution).first()
        if not res:
            return Response({"code": "not_found", "message": "Reservation not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = dispatch_reservation(reservation=res, actor=request.user, actor_role=m.role)
        return Response(_serialize_reservation(updated))


class ReservationReceiveAPIView(APIView):
    permission_classes = [IsVerifiedHospitalStaff]

    def post(self, request, reservation_id):
        m = request.active_membership
        res = Reservation.objects.select_related("emergency_request").filter(
            id=reservation_id, emergency_request__hospital=m.institution
        ).first()
        if not res:
            return Response({"code": "not_found", "message": "Reservation not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = confirm_receipt_reservation(
            reservation=res,
            actor=request.user,
            actor_role=m.role,
            has_discrepancy=bool(request.data.get("has_discrepancy", False)),
            discrepancy_notes=request.data.get("discrepancy_notes", ""),
        )
        return Response(_serialize_reservation(updated))


class ReservationReleaseAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, reservation_id):
        m = get_active_membership(request)
        if not m:
            return Response({"code": "forbidden", "message": "No active role."}, status=status.HTTP_403_FORBIDDEN)
        res = Reservation.objects.select_related("emergency_request").filter(id=reservation_id).first()
        if not res:
            return Response({"code": "not_found", "message": "Reservation not found."}, status=status.HTTP_404_NOT_FOUND)
        if m.institution_id not in (res.blood_bank_id, res.emergency_request.hospital_id):
            return Response({"code": "forbidden", "message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        updated = release_reservation(
            reservation=res,
            actor=request.user,
            actor_role=m.role,
            reason=request.data.get("reason", "Released by authorised user"),
        )
        return Response(_serialize_reservation(updated))
