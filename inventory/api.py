from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.permissions import IsVerifiedBloodBankStaff
from inventory.models import InventoryItem
from inventory.services import (
    create_or_update_inventory_item,
    adjust_inventory_stock,
    verify_inventory_freshness,
)


def _serialize_item(item: InventoryItem) -> dict:
    return {
        "id": str(item.id),
        "blood_bank_id": str(item.blood_bank_id),
        "blood_group": item.blood_group,
        "component": item.component,
        "quantity_available": item.quantity_available,
        "quantity_reserved": item.quantity_reserved,
        "unit": item.unit,
        "batch_or_unit_id": item.batch_or_unit_id,
        "expiry_at": item.expiry_at.isoformat(),
        "status": item.status,
        "effective_status": item.effective_status,
        "is_fresh": item.is_fresh,
        "is_expired": item.is_expired,
        "source": item.source,
        "last_verified_at": item.last_verified_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
        "is_synthetic": item.is_synthetic,
    }


class BloodBankInventoryListCreateAPIView(APIView):
    permission_classes = [IsVerifiedBloodBankStaff]

    def get(self, request):
        m = request.active_membership
        items = InventoryItem.objects.filter(blood_bank=m.institution).order_by("expiry_at")
        return Response({"results": [_serialize_item(i) for i in items]})

    def post(self, request):
        m = request.active_membership
        expiry = parse_datetime(request.data.get("expiry_at", ""))
        if not expiry:
            return Response(
                {"code": "validation_error", "message": "Valid ISO expiry_at is required.", "field_errors": {"expiry_at": ["Invalid datetime."]}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        item = create_or_update_inventory_item(
            blood_bank=m.institution,
            actor=request.user,
            actor_role=m.role,
            blood_group=request.data.get("blood_group"),
            component=request.data.get("component"),
            quantity_available=int(request.data.get("quantity_available", 0)),
            unit=request.data.get("unit", InventoryItem.Unit.UNITS),
            batch_or_unit_id=request.data.get("batch_or_unit_id", ""),
            expiry_at=expiry,
            status=request.data.get("status", InventoryItem.Status.AVAILABLE),
            source=request.data.get("source", InventoryItem.Source.MANUAL),
            reason=request.data.get("reason", "Inventory update"),
        )
        return Response(_serialize_item(item), status=status.HTTP_201_CREATED)


class InventoryAdjustAPIView(APIView):
    permission_classes = [IsVerifiedBloodBankStaff]

    def post(self, request, item_id):
        m = request.active_membership
        item = InventoryItem.objects.filter(id=item_id, blood_bank=m.institution).first()
        if not item:
            return Response({"code": "not_found", "message": "Inventory item not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = adjust_inventory_stock(
            item=item,
            actor=request.user,
            actor_role=m.role,
            new_quantity_available=int(request.data.get("quantity_available", item.quantity_available)),
            new_status=request.data.get("status", item.status),
            reason=request.data.get("reason", ""),
        )
        return Response(_serialize_item(updated))


class InventoryVerifyFreshnessAPIView(APIView):
    permission_classes = [IsVerifiedBloodBankStaff]

    def post(self, request, item_id):
        m = request.active_membership
        item = InventoryItem.objects.filter(id=item_id, blood_bank=m.institution).first()
        if not item:
            return Response({"code": "not_found", "message": "Inventory item not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = verify_inventory_freshness(item=item, actor=request.user, actor_role=m.role)
        return Response(_serialize_item(updated))
