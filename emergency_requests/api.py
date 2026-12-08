import os
from django.http import FileResponse
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.models import Role, HOSPITAL_ROLES
from accounts.permissions import (
    get_active_membership,
    IsHospitalStaff,
    IsVerifiedHospitalStaff,
    IsAuthorisedClinician,
)
from audit.models import AuditEvent
from audit.services import log_audit_event
from emergency_requests.models import EmergencyRequest, ReportArtifact
from emergency_requests.services import (
    create_draft_request,
    create_public_unverified_request,
    attach_report_and_run_ocr,
    verify_and_submit_request,
    cancel_request,
    close_request,
)
from matching.services import start_progressive_matching, expand_search_tier


def _serialize_request(req: EmergencyRequest) -> dict:
    return {
        "id": str(req.id),
        "request_code": req.request_code,
        "hospital_id": str(req.hospital_id) if req.hospital_id else None,
        "hospital_name": req.hospital.name if req.hospital else None,
        "patient_ref_text": req.patient_ref_text,
        "blood_group": req.blood_group,
        "component": req.component,
        "quantity_requested": req.quantity_requested,
        "quantity_reserved": req.quantity_reserved,
        "quantity_fulfilled": req.quantity_fulfilled,
        "remaining_quantity": req.remaining_quantity,
        "unit": req.unit,
        "urgency": req.urgency,
        "required_by": req.required_by.isoformat() if req.required_by else None,
        "status": req.status,
        "current_tier": req.current_tier,
        "shortage_escalated": req.shortage_escalated,
        "version": req.version,
        "is_public_submission": req.is_public_submission,
        "verified_by": req.verified_by.full_name if req.verified_by else None,
        "verified_at": req.verified_at.isoformat() if req.verified_at else None,
        "is_synthetic": req.is_synthetic,
        "created_at": req.created_at.isoformat(),
    }


class HospitalDraftListCreateAPIView(APIView):
    permission_classes = [IsVerifiedHospitalStaff]

    def get(self, request):
        m = request.active_membership
        qs = EmergencyRequest.objects.filter(hospital=m.institution).order_by("-created_at")[:50]
        return Response({"results": [_serialize_request(r) for r in qs]})

    def post(self, request):
        m = request.active_membership
        req_by = parse_datetime(request.data.get("required_by")) if request.data.get("required_by") else None
        qty = request.data.get("quantity_requested")
        req = create_draft_request(
            hospital=m.institution,
            actor=request.user,
            actor_role=m.role,
            patient_ref_text=request.data.get("patient_ref_text", ""),
            blood_group=request.data.get("blood_group", ""),
            component=request.data.get("component", ""),
            quantity_requested=int(qty) if qty not in (None, "") else None,
            unit=request.data.get("unit", "UNITS"),
            urgency=request.data.get("urgency", EmergencyRequest.Urgency.HIGH),
            required_by=req_by,
            clinical_notes=request.data.get("clinical_notes", ""),
            idempotency_key=request.headers.get("Idempotency-Key") or request.data.get("idempotency_key"),
        )
        return Response(_serialize_request(req), status=status.HTTP_201_CREATED)


class RequestReportUploadAPIView(APIView):
    permission_classes = [IsVerifiedHospitalStaff]
    parser_classes = [MultiPartParser, FormParser]
    throttle_scope = "ocr"

    def post(self, request, request_id):
        m = request.active_membership
        req = EmergencyRequest.objects.filter(id=request_id, hospital=m.institution).first()
        if not req:
            return Response({"code": "not_found", "message": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        uploaded_file = request.FILES.get("file")
        if not uploaded_file:
            return Response(
                {"code": "validation_error", "message": "No file uploaded.", "field_errors": {"file": ["File is required."]}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        artifact = attach_report_and_run_ocr(
            emergency_request=req,
            uploaded_file=uploaded_file,
            actor=request.user,
            actor_role=m.role,
        )
        fields = [
            {
                "id": str(f.id),
                "field_key": f.field_key,
                "extracted_value": f.extracted_value,
                "confidence": f.confidence,
                "is_low_confidence": f.is_low_confidence,
                "has_conflict": f.has_conflict,
                "conflict_values": f.conflict_values,
                "source_page": f.source_page,
                "source_region": f.source_region,
                "verification_status": f.verification_status,
            }
            for f in req.ocr_fields.all()
        ]
        return Response(
            {
                "report_id": str(artifact.id),
                "ocr_state": artifact.ocr_state,
                "ocr_engine_version": artifact.ocr_engine_version,
                "ocr_error_message": artifact.ocr_error_message,
                "ocr_fields": fields,
            },
            status=status.HTTP_201_CREATED,
        )


class ReportDownloadAPIView(APIView):
    """
    FR-073, AC-013, T11:
    Strict object-level access control. System Admin does NOT have default report access;
    attempting to open a report without hospital clinical permission returns 403 and logs a security event.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, request_id, report_id):
        artifact = ReportArtifact.objects.select_related("emergency_request__hospital").filter(
            id=report_id, emergency_request_id=request_id
        ).first()
        if not artifact:
            return Response({"code": "not_found", "message": "Report not found."}, status=status.HTTP_404_NOT_FOUND)

        membership = get_active_membership(request, allowed_roles=HOSPITAL_ROLES)
        if not membership or membership.institution_id != artifact.emergency_request.hospital_id:
            active_any = get_active_membership(request)
            log_audit_event(
                actor=request.user,
                actor_role=active_any.role if active_any else "UNKNOWN",
                institution=artifact.emergency_request.hospital,
                action="UNAUTHORIZED_REPORT_ACCESS_DENIED",
                object_type="ReportArtifact",
                object_id=artifact.id,
                reason="User lacks hospital clinical membership for this report.",
                is_security_event=True,
            )
            return Response(
                {"code": "forbidden", "message": "Access denied. Report access is restricted to authorised hospital staff."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if not artifact.file or not os.path.exists(artifact.file.path):
            return Response({"code": "file_missing", "message": "Stored file not found."}, status=status.HTTP_404_NOT_FOUND)

        log_audit_event(
            actor=request.user,
            actor_role=membership.role,
            institution=membership.institution,
            action="REPORT_ACCESSED",
            object_type="ReportArtifact",
            object_id=artifact.id,
        )
        return FileResponse(open(artifact.file.path, "rb"), as_attachment=True, filename=artifact.original_filename)


class VerifyAndSubmitRequestAPIView(APIView):
    permission_classes = [IsAuthorisedClinician]

    def post(self, request, request_id):
        m = request.active_membership
        req = EmergencyRequest.objects.filter(id=request_id, hospital=m.institution).first()
        if not req:
            return Response({"code": "not_found", "message": "Request not found."}, status=status.HTTP_404_NOT_FOUND)

        req_by = parse_datetime(request.data.get("required_by")) if request.data.get("required_by") else None
        qty = request.data.get("quantity_requested")
        verified_req = verify_and_submit_request(
            emergency_request=req,
            clinician=request.user,
            actor_role=m.role,
            patient_ref_text=request.data.get("patient_ref_text", ""),
            blood_group=request.data.get("blood_group", ""),
            component=request.data.get("component", ""),
            quantity_requested=int(qty) if qty not in (None, "") else 0,
            unit=request.data.get("unit", "UNITS"),
            urgency=request.data.get("urgency", EmergencyRequest.Urgency.HIGH),
            required_by=req_by,
            clinical_notes=request.data.get("clinical_notes", ""),
            duplicate_override_reason=request.data.get("duplicate_override_reason", ""),
            resolve_conflicts=bool(request.data.get("resolve_conflicts", False)),
            expected_version=request.data.get("version"),
        )
        matching_result = start_progressive_matching(verified_req, actor=request.user)
        return Response({"request": _serialize_request(verified_req), "matching": matching_result})


class RequestDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, request_id):
        membership = get_active_membership(request)
        if not membership:
            return Response({"code": "forbidden", "message": "No active role."}, status=status.HTTP_403_FORBIDDEN)

        req = EmergencyRequest.objects.filter(id=request_id).first()
        if not req:
            return Response({"code": "not_found", "message": "Request not found."}, status=status.HTTP_404_NOT_FOUND)

        # Object-level access: own hospital, alerted blood bank, or system admin (metadata only)
        is_own_hospital = membership.institution_id == req.hospital_id
        is_alerted_bank = req.alerts.filter(target_institution_id=membership.institution_id).exists()
        is_admin = membership.role == Role.SYSTEM_ADMIN
        if not (is_own_hospital or is_alerted_bank or is_admin):
            return Response({"code": "forbidden", "message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        alerts = [
            {
                "id": str(a.id),
                "institution_name": a.target_institution.name,
                "tier": a.tier,
                "state": a.state,
                "eta_minutes": a.eta_minutes,
                "eta_source": a.eta_source,
                "is_straight_line_fallback": a.is_straight_line_fallback,
                "is_active": a.is_active,
                "responses": [
                    {
                        "id": str(r.id),
                        "response_type": r.response_type,
                        "offered_quantity": r.offered_quantity,
                        "notes": r.notes,
                        "created_at": r.created_at.isoformat(),
                    }
                    for r in a.responses.all()
                ],
            }
            for a in req.alerts.select_related("target_institution").prefetch_related("responses").all()
        ]
        reservations = [
            {
                "id": str(res.id),
                "blood_bank_name": res.blood_bank.name,
                "quantity": res.quantity,
                "status": res.status,
                "expires_at": res.expires_at.isoformat(),
                "transaction_ref": res.transaction_ref,
            }
            for res in req.reservations.select_related("blood_bank").all()
        ]
        timeline = [
            {
                "action": ev.action,
                "actor_role": ev.actor_role,
                "reason": ev.reason,
                "created_at": ev.created_at.isoformat(),
                "metadata": ev.metadata,
            }
            for ev in AuditEvent.objects.filter(object_id=str(req.id)).order_by("-created_at")[:30]
        ]
        return Response(
            {
                "request": _serialize_request(req),
                "alerts": alerts,
                "reservations": reservations,
                "timeline": timeline,
            }
        )


class CancelRequestAPIView(APIView):
    permission_classes = [IsVerifiedHospitalStaff]

    def post(self, request, request_id):
        m = request.active_membership
        req = EmergencyRequest.objects.filter(id=request_id, hospital=m.institution).first()
        if not req:
            return Response({"code": "not_found", "message": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = cancel_request(
            emergency_request=req,
            actor=request.user,
            actor_role=m.role,
            reason=request.data.get("reason", ""),
        )
        return Response(_serialize_request(updated))


class CloseRequestAPIView(APIView):
    permission_classes = [IsVerifiedHospitalStaff]

    def post(self, request, request_id):
        m = request.active_membership
        req = EmergencyRequest.objects.filter(id=request_id, hospital=m.institution).first()
        if not req:
            return Response({"code": "not_found", "message": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        updated = close_request(
            emergency_request=req,
            actor=request.user,
            actor_role=m.role,
            reason=request.data.get("reason", "Fulfilment completed"),
        )
        return Response(_serialize_request(updated))


class ExpandSearchAPIView(APIView):
    permission_classes = [IsVerifiedHospitalStaff]

    def post(self, request, request_id):
        m = request.active_membership
        req = EmergencyRequest.objects.filter(id=request_id, hospital=m.institution).first()
        if not req:
            return Response({"code": "not_found", "message": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        res = expand_search_tier(req, actor=request.user, reason=request.data.get("reason", "Manual coordinator expansion"))
        return Response(res)


class PublicEmergencyHelpAPIView(APIView):
    """FR-016 & T10: Public-submitted request remains PUBLIC_UNVERIFIED and sends NO bank alerts."""
    permission_classes = [AllowAny]
    throttle_scope = "public_request"

    def post(self, request):
        req = create_public_unverified_request(
            blood_group=request.data.get("blood_group", ""),
            component=request.data.get("component", "PRBC"),
            quantity_requested=int(request.data.get("quantity_requested") or 1),
            urgency=request.data.get("urgency", EmergencyRequest.Urgency.HIGH),
            public_contact_ref=request.data.get("public_contact_ref", ""),
            clinical_notes=request.data.get("clinical_notes", ""),
        )
        return Response(
            {
                "request_code": req.request_code,
                "status": req.status,
                "message": "Submitted as UNVERIFIED public request. No blood bank alerts are sent until an authorised hospital clinician verifies.",
            },
            status=status.HTTP_201_CREATED,
        )


class PublicRequestStatusAPIView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, request_code):
        req = EmergencyRequest.objects.filter(request_code=request_code, is_public_submission=True).first()
        if not req:
            return Response({"code": "not_found", "message": "Public request reference not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "request_code": req.request_code,
                "status": req.status,
                "blood_group": req.blood_group,
                "component": req.component,
                "quantity_requested": req.quantity_requested,
                "created_at": req.created_at.isoformat(),
            }
        )
