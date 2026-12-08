from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from core.adapters.ocr import get_ocr_adapter
from core.exceptions import DomainError, ConflictError
from emergency_requests.models import EmergencyRequest, ReportArtifact, OCRField
from emergency_requests.validators import validate_report_upload
from hospitals.models import PatientReference
from inventory.models import InventoryItem
from notifications.models import Alert
from reservations.models import Reservation
from reservations.services import release_reservation
from audit.services import log_audit_event


def detect_duplicate_active_request(*, hospital, patient_ref_text: str, blood_group: str, component: str):
    """FR-014: Detect likely duplicate active request for same hospital/patient/group/component."""
    if not hospital or not patient_ref_text:
        return None
    return EmergencyRequest.objects.filter(
        hospital=hospital,
        patient_ref_text__iexact=patient_ref_text.strip(),
        blood_group=blood_group,
        component=component,
        status__in=[
            EmergencyRequest.Status.VERIFIED,
            EmergencyRequest.Status.SEARCHING,
            EmergencyRequest.Status.PARTIALLY_FULFILLED,
        ],
    ).first()


@transaction.atomic
def create_draft_request(
    *,
    hospital,
    actor,
    actor_role: str,
    patient_ref_text: str = "",
    blood_group: str = "",
    component: str = "",
    quantity_requested=None,
    unit: str = InventoryItem.Unit.UNITS,
    urgency: str = EmergencyRequest.Urgency.HIGH,
    required_by=None,
    clinical_notes: str = "",
    idempotency_key: str = None,
) -> EmergencyRequest:
    if not hospital.is_verified:
        raise DomainError("Unverified hospital cannot create operational emergency requests.", code="institution_unverified")

    if idempotency_key:
        existing = EmergencyRequest.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing

    patient_ref_obj = None
    if patient_ref_text.strip():
        patient_ref_obj, _ = PatientReference.objects.get_or_create(
            institution=hospital,
            external_encounter_ref=patient_ref_text.strip(),
            defaults={"is_synthetic": hospital.is_synthetic},
        )

    req = EmergencyRequest.objects.create(
        hospital=hospital,
        patient_reference=patient_ref_obj,
        patient_ref_text=patient_ref_text.strip(),
        created_by=actor,
        blood_group=blood_group or "",
        component=component or "",
        quantity_requested=quantity_requested,
        unit=unit or InventoryItem.Unit.UNITS,
        urgency=urgency or EmergencyRequest.Urgency.HIGH,
        required_by=required_by,
        clinical_notes=clinical_notes,
        status=EmergencyRequest.Status.DRAFT,
        idempotency_key=idempotency_key or None,
        is_synthetic=hospital.is_synthetic,
    )

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=hospital,
        action="REQUEST_DRAFT_CREATED",
        object_type="EmergencyRequest",
        object_id=req.id,
        metadata={"request_code": req.request_code},
    )
    return req


@transaction.atomic
def create_public_unverified_request(
    *,
    blood_group: str,
    component: str,
    quantity_requested: int,
    urgency: str,
    public_contact_ref: str,
    clinical_notes: str = "",
    hospital=None,
) -> EmergencyRequest:
    """
    FR-016 & T10:
    Public-submitted request remains PUBLIC_UNVERIFIED and CANNOT alert banks
    until an authorised hospital clinician verifies and confirms it.
    """
    req = EmergencyRequest.objects.create(
        hospital=hospital,
        patient_ref_text="PUBLIC-SUBMISSION",
        blood_group=blood_group,
        component=component,
        quantity_requested=quantity_requested,
        urgency=urgency,
        required_by=timezone.now() + timedelta(hours=2),
        status=EmergencyRequest.Status.PUBLIC_UNVERIFIED,
        is_public_submission=True,
        public_contact_ref=public_contact_ref.strip(),
        clinical_notes=clinical_notes.strip(),
        is_synthetic=True,
    )
    log_audit_event(
        actor=None,
        actor_role="PUBLIC_REQUESTER",
        institution=hospital,
        action="PUBLIC_REQUEST_SUBMITTED",
        object_type="EmergencyRequest",
        object_id=req.id,
        metadata={"request_code": req.request_code},
    )
    return req


def attach_report_and_run_ocr(
    *,
    emergency_request: EmergencyRequest,
    uploaded_file,
    actor,
    actor_role: str,
) -> ReportArtifact:
    """
    FR-020..FR-027:
    Upload clinical report to private storage, deduplicate by checksum if already attached,
    run OCR adapter, and create OCRField candidates. NEVER auto-verifies or sends alerts!
    """
    checksum, page_count = validate_report_upload(uploaded_file)

    # Checksum dedup on same request (FR-027)
    existing = ReportArtifact.objects.filter(
        emergency_request=emergency_request,
        checksum_sha256=checksum,
    ).first()
    if existing:
        return existing

    retention_days = settings.SAHAYAK_SETU.get("REPORT_RETENTION_DAYS", 30)
    artifact = ReportArtifact.objects.create(
        emergency_request=emergency_request,
        file=uploaded_file,
        original_filename=uploaded_file.name,
        content_type=getattr(uploaded_file, "content_type", "application/octet-stream"),
        file_size_bytes=uploaded_file.size,
        page_count=page_count,
        checksum_sha256=checksum,
        uploaded_by=actor,
        retention_until=timezone.now() + timedelta(days=retention_days),
        ocr_state=ReportArtifact.OCRState.PENDING,
    )

    adapter = get_ocr_adapter()
    ocr_res = adapter.extract(artifact.file.path, artifact.content_type)
    threshold = settings.SAHAYAK_SETU.get("OCR_CONFIDENCE_THRESHOLD", 0.75)

    artifact.ocr_engine_version = ocr_res.engine_version
    artifact.ocr_processed_at = timezone.now()
    if ocr_res.success:
        artifact.ocr_state = ReportArtifact.OCRState.COMPLETED
        artifact.save()
        for cand in ocr_res.candidates:
            status = (
                OCRField.VerificationStatus.CONFLICT
                if cand.has_conflict
                else OCRField.VerificationStatus.EXTRACTED
            )
            OCRField.objects.create(
                report_artifact=artifact,
                emergency_request=emergency_request,
                field_key=cand.field_key,
                extracted_value=cand.value,
                confidence=cand.confidence,
                is_low_confidence=cand.confidence < threshold,
                has_conflict=cand.has_conflict,
                conflict_values=cand.conflict_values,
                source_page=cand.source_page,
                source_region=cand.source_region,
                verification_status=status,
            )
    else:
        artifact.ocr_state = ReportArtifact.OCRState.FAILED
        artifact.ocr_error_message = ocr_res.error_message[:250]
        artifact.save()

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=emergency_request.hospital,
        action="REPORT_UPLOADED_OCR_PROCESSED",
        object_type="ReportArtifact",
        object_id=artifact.id,
        metadata={
            "request_code": emergency_request.request_code,
            "ocr_state": artifact.ocr_state,
            "page_count": page_count,
        },
    )
    return artifact


@transaction.atomic
def verify_and_submit_request(
    *,
    emergency_request: EmergencyRequest,
    clinician,
    actor_role: str,
    patient_ref_text: str,
    blood_group: str,
    component: str,
    quantity_requested: int,
    unit: str,
    urgency: str,
    required_by,
    clinical_notes: str = "",
    duplicate_override_reason: str = "",
    resolve_conflicts: bool = False,
    expected_version: int = None,
) -> EmergencyRequest:
    """
    FR-012, FR-013, FR-014, FR-026, T01, T02:
    Clinician confirms all required fields. Blocks if required fields are missing,
    if OCR conflicts are unresolved, or if duplicate exists without override reason.
    """
    req = EmergencyRequest.objects.select_for_update().get(id=emergency_request.id)

    if expected_version is not None and req.version != expected_version:
        raise ConflictError("Request was modified by another user. Please refresh.", code="version_conflict")

    if not req.hospital or not req.hospital.is_verified:
        raise DomainError("Unverified institution cannot submit verified blood requests.", code="institution_unverified")

    field_errors = {}
    if not (patient_ref_text or "").strip():
        field_errors["patient_ref_text"] = ["Patient / encounter reference is required."]
    if not blood_group:
        field_errors["blood_group"] = ["Confirmed blood group & Rh factor is required."]
    if not component:
        field_errors["component"] = ["Blood component is required."]
    if not quantity_requested or int(quantity_requested) <= 0:
        field_errors["quantity_requested"] = ["Quantity must be a positive number."]
    if not required_by:
        field_errors["required_by"] = ["Required-by deadline is required."]
    if field_errors:
        raise DomainError("Please complete all required clinical fields before verification.", code="validation_error", field_errors=field_errors)

    # Check unresolved OCR conflicts (T02)
    unresolved_conflicts = req.ocr_fields.filter(
        has_conflict=True,
        verification_status=OCRField.VerificationStatus.CONFLICT,
    )
    if unresolved_conflicts.exists() and not resolve_conflicts:
        raise DomainError(
            "Conflicting OCR values detected across report pages. Clinician must review and resolve conflicts before submitting.",
            code="ocr_conflict_unresolved",
            field_errors={"ocr_fields": ["Resolve conflicting OCR fields before verification."]},
        )

    # Duplicate active request check (FR-014)
    dup = detect_duplicate_active_request(
        hospital=req.hospital,
        patient_ref_text=patient_ref_text,
        blood_group=blood_group,
        component=component,
    )
    if dup and dup.id != req.id and not (duplicate_override_reason or "").strip():
        raise ConflictError(
            f"A duplicate active request ({dup.request_code}) already exists for this patient/group/component. Provide an override reason to proceed.",
            code="duplicate_request_detected",
            field_errors={"duplicate_override_reason": ["Provide a clinical reason to override duplicate warning."]},
        )

    now = timezone.now()
    patient_ref_obj, _ = PatientReference.objects.get_or_create(
        institution=req.hospital,
        external_encounter_ref=patient_ref_text.strip(),
        defaults={"is_synthetic": req.hospital.is_synthetic},
    )

    req.patient_reference = patient_ref_obj
    req.patient_ref_text = patient_ref_text.strip()
    req.blood_group = blood_group
    req.component = component
    req.quantity_requested = int(quantity_requested)
    req.unit = unit or InventoryItem.Unit.UNITS
    req.urgency = urgency
    req.required_by = required_by
    req.clinical_notes = clinical_notes or req.clinical_notes
    req.duplicate_override_reason = (duplicate_override_reason or "").strip()
    req.verified_by = clinician
    req.verified_at = now
    req.status = EmergencyRequest.Status.VERIFIED
    req.version += 1
    req.save()

    # Mark OCR fields reviewed by clinician (never silently overwrite verified values)
    for ocr_field in req.ocr_fields.all():
        submitted_map = {
            "blood_group": blood_group,
            "component": component,
            "quantity_requested": str(quantity_requested),
            "patient_ref_text": patient_ref_text.strip(),
        }
        if ocr_field.field_key in submitted_map:
            new_val = submitted_map[ocr_field.field_key]
            ocr_field.verification_status = (
                OCRField.VerificationStatus.CORRECTED
                if new_val != ocr_field.extracted_value
                else OCRField.VerificationStatus.CONFIRMED
            )
            ocr_field.reviewed_by = clinician
            ocr_field.reviewed_at = now
            ocr_field.save(update_fields=["verification_status", "reviewed_by", "reviewed_at", "updated_at"])

    log_audit_event(
        actor=clinician,
        actor_role=actor_role,
        institution=req.hospital,
        action="REQUEST_CLINICALLY_VERIFIED",
        object_type="EmergencyRequest",
        object_id=req.id,
        reason=req.duplicate_override_reason or "Clinician verified and submitted",
        metadata={
            "request_code": req.request_code,
            "blood_group": blood_group,
            "component": component,
            "quantity": quantity_requested,
            "urgency": urgency,
        },
    )
    return req


@transaction.atomic
def cancel_request(*, emergency_request: EmergencyRequest, actor, actor_role: str, reason: str) -> EmergencyRequest:
    """FR-015 & T12: Cancel request, invalidate active alert links, release active reservations, and audit."""
    if not reason or not reason.strip():
        raise DomainError("A cancellation reason is required.", code="reason_required", field_errors={"reason": ["Reason is required."]})

    req = EmergencyRequest.objects.select_for_update().get(id=emergency_request.id)
    if req.is_terminal:
        raise ConflictError("Request is already closed, cancelled, or expired.", code="already_terminal")

    req.status = EmergencyRequest.Status.CANCELLED
    req.cancellation_reason = reason.strip()
    req.version += 1
    req.save()

    # Invalidate active alerts
    Alert.objects.filter(emergency_request=req, is_active=True).update(
        is_active=False,
        state=Alert.State.CANCELLED,
    )

    # Release any active RESERVED allocations
    active_res = Reservation.objects.filter(emergency_request=req, status=Reservation.Status.RESERVED)
    for res in active_res:
        release_reservation(
            reservation=res,
            actor=actor,
            actor_role=actor_role,
            reason=f"Request cancelled: {reason.strip()}",
        )

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=req.hospital,
        action="REQUEST_CANCELLED",
        object_type="EmergencyRequest",
        object_id=req.id,
        reason=reason.strip(),
        metadata={"request_code": req.request_code},
    )
    return req


@transaction.atomic
def close_request(*, emergency_request: EmergencyRequest, actor, actor_role: str, reason: str) -> EmergencyRequest:
    if not reason or not reason.strip():
        raise DomainError("A closure reason is required.", code="reason_required", field_errors={"reason": ["Reason is required."]})

    req = EmergencyRequest.objects.select_for_update().get(id=emergency_request.id)
    if req.is_terminal:
        raise ConflictError("Request is already terminal.", code="already_terminal")

    req.status = EmergencyRequest.Status.CLOSED
    req.closure_reason = reason.strip()
    req.version += 1
    req.save()

    Alert.objects.filter(emergency_request=req, is_active=True).update(
        is_active=False,
        state=Alert.State.CLOSED,
    )

    log_audit_event(
        actor=actor,
        actor_role=actor_role,
        institution=req.hospital,
        action="REQUEST_CLOSED",
        object_type="EmergencyRequest",
        object_id=req.id,
        reason=reason.strip(),
        metadata={"request_code": req.request_code, "quantity_fulfilled": req.quantity_fulfilled},
    )
    return req
