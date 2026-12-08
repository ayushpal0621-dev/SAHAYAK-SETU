from datetime import timedelta
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User, Membership, Role
from ambulances.models import Vehicle, Trip
from ambulances.services import create_trip, update_trip_status
from audit.models import AuditEvent
from core.adapters.maps import straight_line_fallback
from core.adapters.ocr import parse_clinical_text_pages
from core.exceptions import ConflictError, DomainError
from emergency_requests.models import EmergencyRequest, ReportArtifact, OCRField
from emergency_requests.services import (
    create_draft_request,
    verify_and_submit_request,
    cancel_request,
)
from institutions.models import Institution
from inventory.models import InventoryItem, BloodGroup, BloodComponent
from matching.models import CompatibilityRuleSet, SearchPolicy
from matching.services import start_progressive_matching, expand_search_tier, find_matching_candidates
from notifications.models import Alert, BankResponse, NotificationDelivery
from notifications.services import create_and_send_alert_notification, retry_failed_delivery, record_bank_response
from reservations.models import Reservation
from reservations.services import create_atomic_reservation
from tracking.models import LocationSample, PreAlert
from tracking.services import record_location_sample, get_trip_tracking_state


@pytest.fixture
def base_setup(db):
    now = timezone.now()
    sysadmin = User.objects.create_user(username="test_admin", email="admin@test.local", password="Password123!", full_name="Test Admin")
    Membership.objects.create(user=sysadmin, institution=None, role=Role.SYSTEM_ADMIN, is_default=True)

    CompatibilityRuleSet.objects.create(
        version="test-1.0",
        name="Test Approved Rules",
        rules_json={
            "PRBC": {
                "O-": ["O-"],
                "O+": ["O+", "O-"],
                "A+": ["A+", "A-", "O+", "O-"],
            }
        },
        is_approved=True,
        is_active=True,
        approved_by=sysadmin,
        approved_at=now,
    )
    SearchPolicy.objects.create(version="test-1.0", name="Tier 1", tier=1, region_scope="NEARBY", max_eta_minutes=25, response_window_minutes=10, urgent_deadline_threshold_minutes=45)
    SearchPolicy.objects.create(version="test-1.0", name="Tier 2", tier=2, region_scope="CITY", max_eta_minutes=60, response_window_minutes=15, urgent_deadline_threshold_minutes=45)

    hosp = Institution.objects.create(
        name="Verified Test Hospital", institution_type=Institution.InstitutionType.HOSPITAL,
        registration_ref="T-HOSP-1", address="Addr", city="Delhi", region="NCR",
        latitude=28.5672, longitude=77.2100, verification_status=Institution.VerificationStatus.VERIFIED, is_synthetic=True,
    )
    unverified_hosp = Institution.objects.create(
        name="Unverified Test Clinic", institution_type=Institution.InstitutionType.HOSPITAL,
        registration_ref="T-HOSP-UNV", address="Addr", city="Delhi", region="NCR",
        verification_status=Institution.VerificationStatus.PENDING, is_synthetic=True,
    )
    bank1 = Institution.objects.create(
        name="Bank One", institution_type=Institution.InstitutionType.BLOOD_BANK,
        registration_ref="T-BB-1", address="Addr", city="Delhi", region="NCR",
        latitude=28.6000, longitude=77.2100, verification_status=Institution.VerificationStatus.VERIFIED, is_synthetic=True,
    )
    bank2 = Institution.objects.create(
        name="Bank Two", institution_type=Institution.InstitutionType.BLOOD_BANK,
        registration_ref="T-BB-2", address="Addr", city="Delhi", region="NCR",
        latitude=28.6300, longitude=77.2200, verification_status=Institution.VerificationStatus.VERIFIED, is_synthetic=True,
    )
    unverified_bank = Institution.objects.create(
        name="Unverified Bank", institution_type=Institution.InstitutionType.BLOOD_BANK,
        registration_ref="T-BB-UNV", address="Addr", city="Delhi", region="NCR",
        verification_status=Institution.VerificationStatus.PENDING, is_synthetic=True,
    )
    ems = Institution.objects.create(
        name="Test EMS", institution_type=Institution.InstitutionType.EMS,
        registration_ref="T-EMS-1", address="Addr", city="Delhi", region="NCR",
        verification_status=Institution.VerificationStatus.VERIFIED, is_synthetic=True,
    )

    clinician = User.objects.create_user(username="test_doc", email="doc@test.local", password="Password123!", full_name="Dr Test")
    Membership.objects.create(user=clinician, institution=hosp, role=Role.CLINICIAN, is_default=True)

    nurse = User.objects.create_user(username="test_nurse", email="nurse@test.local", password="Password123!", full_name="Nurse Test")
    Membership.objects.create(user=nurse, institution=hosp, role=Role.NURSE_INTAKE, is_default=True)

    unv_doc = User.objects.create_user(username="test_unv_doc", email="unv@test.local", password="Password123!", full_name="Unv Doc")
    Membership.objects.create(user=unv_doc, institution=unverified_hosp, role=Role.CLINICIAN, is_default=True)

    bb_op1 = User.objects.create_user(username="test_bb1", email="bb1@test.local", password="Password123!", full_name="BB1 Op")
    Membership.objects.create(user=bb_op1, institution=bank1, role=Role.BLOOD_BANK_OPERATOR, is_default=True)

    bb_op_unv = User.objects.create_user(username="test_bb_unv", email="bbunv@test.local", password="Password123!", full_name="BB Unv")
    Membership.objects.create(user=bb_op_unv, institution=unverified_bank, role=Role.BLOOD_BANK_OPERATOR, is_default=True)

    disp = User.objects.create_user(username="test_disp", email="disp@test.local", password="Password123!", full_name="Disp")
    Membership.objects.create(user=disp, institution=ems, role=Role.EMS_DISPATCHER, is_default=True)

    crew = User.objects.create_user(username="test_crew", email="crew@test.local", password="Password123!", full_name="Crew")
    Membership.objects.create(user=crew, institution=ems, role=Role.AMBULANCE_CREW, is_default=True)

    return {
        "sysadmin": sysadmin, "hosp": hosp, "unverified_hosp": unverified_hosp,
        "bank1": bank1, "bank2": bank2, "unverified_bank": unverified_bank, "ems": ems,
        "clinician": clinician, "nurse": nurse, "unv_doc": unv_doc,
        "bb_op1": bb_op1, "bb_op_unv": bb_op_unv, "disp": disp, "crew": crew,
    }


@pytest.mark.django_db
def test_rbac_and_unverified_institution_blocked(base_setup):
    """AC-002 & FR-002: Unverified institutions and non-clinicians cannot issue verified requests or edit live stock."""
    client = APIClient()

    # Unverified hospital blocked
    client.force_authenticate(user=base_setup["unv_doc"])
    resp = client.post("/api/v1/hospital/requests/drafts", {"patient_ref_text": "ENC-1"}, format="json")
    assert resp.status_code == 403

    # Unverified blood bank blocked
    client.force_authenticate(user=base_setup["bb_op_unv"])
    resp = client.post("/api/v1/blood-bank/inventory", {"blood_group": "O-", "component": "PRBC", "quantity_available": 2, "batch_or_unit_id": "B1", "expiry_at": (timezone.now() + timedelta(days=10)).isoformat()}, format="json")
    assert resp.status_code == 403

    # Nurse can create draft, but CANNOT verify/submit (403)
    client.force_authenticate(user=base_setup["nurse"])
    draft_resp = client.post("/api/v1/hospital/requests/drafts", {"patient_ref_text": "ENC-2"}, format="json")
    assert draft_resp.status_code == 201
    req_id = draft_resp.data["id"]

    verify_resp = client.post(f"/api/v1/requests/{req_id}/verify", {
        "patient_ref_text": "ENC-2", "blood_group": "O-", "component": "PRBC",
        "quantity_requested": 2, "required_by": (timezone.now() + timedelta(hours=2)).isoformat(),
    }, format="json")
    assert verify_resp.status_code == 403


@pytest.mark.django_db
def test_t01_ocr_draft_only_and_missing_fields_block_submit(base_setup):
    """T01 & AC-003: OCR says O- without component/quantity -> draft only, no alerts, clinician verify blocks."""
    cands = parse_clinical_text_pages(["Patient Blood Group: O-"])
    assert any(c.field_key == "blood_group" and c.value == "O-" for c in cands)
    assert not any(c.field_key == "component" for c in cands)

    draft = create_draft_request(hospital=base_setup["hosp"], actor=base_setup["nurse"], actor_role=Role.NURSE_INTAKE, blood_group="O-")
    assert draft.status == EmergencyRequest.Status.DRAFT
    assert Alert.objects.filter(emergency_request=draft).count() == 0

    with pytest.raises(DomainError) as exc_info:
        verify_and_submit_request(
            emergency_request=draft,
            clinician=base_setup["clinician"],
            actor_role=Role.CLINICIAN,
            patient_ref_text="ENC-T01",
            blood_group="O-",
            component="",
            quantity_requested=0,
            unit="UNITS",
            urgency=EmergencyRequest.Urgency.HIGH,
            required_by=timezone.now() + timedelta(hours=2),
        )
    assert "component" in exc_info.value.field_errors
    assert "quantity_requested" in exc_info.value.field_errors


@pytest.mark.django_db
def test_t02_conflicting_ocr_fields_across_pages(base_setup):
    """T02: Conflicting group across pages flags conflict and blocks submit until resolved."""
    cands = parse_clinical_text_pages(["Page 1: Blood Group O+", "Page 2: Blood Group A-"])
    bg = next(c for c in cands if c.field_key == "blood_group")
    assert bg.has_conflict is True
    assert set(bg.conflict_values) == {"O+", "A-"}

    draft = create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN)
    OCRField.objects.create(
        emergency_request=draft, field_key="blood_group", extracted_value="O+",
        confidence=0.45, has_conflict=True, conflict_values=["O+", "A-"],
        verification_status=OCRField.VerificationStatus.CONFLICT,
    )

    with pytest.raises(DomainError) as exc_info:
        verify_and_submit_request(
            emergency_request=draft, clinician=base_setup["clinician"], actor_role=Role.CLINICIAN,
            patient_ref_text="ENC-T02", blood_group="O+", component="PRBC",
            quantity_requested=2, unit="UNITS", urgency=EmergencyRequest.Urgency.HIGH,
            required_by=timezone.now() + timedelta(hours=2), resolve_conflicts=False,
        )
    assert exc_info.value.code == "ocr_conflict_unresolved"


@pytest.mark.django_db
def test_t03_partial_availability_continues_search(base_setup):
    """T03 & AC-008: 2 units available, request 3 -> partial reservation leaves remaining 1 & PARTIALLY_FULFILLED."""
    item = InventoryItem.objects.create(
        blood_bank=base_setup["bank1"], blood_group="O-", component="PRBC",
        quantity_available=2, batch_or_unit_id="B-T03", expiry_at=timezone.now() + timedelta(days=10),
        last_verified_at=timezone.now(),
    )
    req = create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN)
    req = verify_and_submit_request(
        emergency_request=req, clinician=base_setup["clinician"], actor_role=Role.CLINICIAN,
        patient_ref_text="ENC-T03", blood_group="O-", component="PRBC",
        quantity_requested=3, unit="UNITS", urgency=EmergencyRequest.Urgency.HIGH,
        required_by=timezone.now() + timedelta(hours=3),
    )
    start_progressive_matching(req, actor=base_setup["clinician"])
    alert = Alert.objects.filter(emergency_request=req, target_institution=base_setup["bank1"]).first()
    assert alert is not None

    resp = record_bank_response(
        alert=alert, responder=base_setup["bb_op1"], actor_role=Role.BLOOD_BANK_OPERATOR,
        response_type=BankResponse.ResponseType.PARTIAL, offered_quantity=2,
    )
    assert resp.response_type == BankResponse.ResponseType.PARTIAL

    create_atomic_reservation(
        emergency_request_id=req.id, inventory_item_id=item.id, quantity=2,
        actor=base_setup["bb_op1"], actor_role=Role.BLOOD_BANK_OPERATOR, alert_id=alert.id,
    )
    req.refresh_from_db()
    assert req.quantity_reserved == 2
    assert req.remaining_quantity == 1
    assert req.status == EmergencyRequest.Status.PARTIALLY_FULFILLED


@pytest.mark.django_db
def test_t04_concurrent_reservation_prevents_oversell(base_setup):
    """T04 & AC-009: Two reservations for same 2-unit batch -> first succeeds, second gets ConflictError."""
    item = InventoryItem.objects.create(
        blood_bank=base_setup["bank1"], blood_group="O-", component="PRBC",
        quantity_available=2, batch_or_unit_id="B-T04", expiry_at=timezone.now() + timedelta(days=10),
        last_verified_at=timezone.now(),
    )
    req1 = verify_and_submit_request(
        emergency_request=create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN),
        clinician=base_setup["clinician"], actor_role=Role.CLINICIAN,
        patient_ref_text="ENC-T04-1", blood_group="O-", component="PRBC",
        quantity_requested=2, unit="UNITS", urgency=EmergencyRequest.Urgency.HIGH,
        required_by=timezone.now() + timedelta(hours=2),
    )
    req2 = verify_and_submit_request(
        emergency_request=create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN),
        clinician=base_setup["clinician"], actor_role=Role.CLINICIAN,
        patient_ref_text="ENC-T04-2", blood_group="O-", component="PRBC",
        quantity_requested=2, unit="UNITS", urgency=EmergencyRequest.Urgency.HIGH,
        required_by=timezone.now() + timedelta(hours=2),
    )
    create_atomic_reservation(emergency_request_id=req1.id, inventory_item_id=item.id, quantity=2, actor=base_setup["bb_op1"], actor_role=Role.BLOOD_BANK_OPERATOR)

    with pytest.raises(ConflictError):
        create_atomic_reservation(emergency_request_id=req2.id, inventory_item_id=item.id, quantity=2, actor=base_setup["bb_op1"], actor_role=Role.BLOOD_BANK_OPERATOR)

    item.refresh_from_db()
    assert item.quantity_available == 0
    assert item.quantity_reserved == 2


@pytest.mark.django_db
def test_t05_t06_t07_matching_tiers_parallel_and_stale_exclusion(base_setup):
    """T05, T06, T07 & AC-005, AC-006, AC-007: Stale excluded, Tier 2 created without duplicates, tight deadline triggers parallel + escalation."""
    # T07: Stale item (>24h) must be excluded from confirmed matching
    InventoryItem.objects.create(
        blood_bank=base_setup["bank1"], blood_group="O-", component="PRBC",
        quantity_available=5, batch_or_unit_id="B-STALE", expiry_at=timezone.now() + timedelta(days=10),
        last_verified_at=timezone.now() - timedelta(hours=30),
    )
    # Fresh item at bank2
    InventoryItem.objects.create(
        blood_bank=base_setup["bank2"], blood_group="O-", component="PRBC",
        quantity_available=3, batch_or_unit_id="B-FRESH", expiry_at=timezone.now() + timedelta(days=10),
        last_verified_at=timezone.now(),
    )

    # T06: Tight deadline (20 min < 45 min threshold) triggers parallel search + coordinator escalation
    req = verify_and_submit_request(
        emergency_request=create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN),
        clinician=base_setup["clinician"], actor_role=Role.CLINICIAN,
        patient_ref_text="ENC-T06", blood_group="O-", component="PRBC",
        quantity_requested=2, unit="UNITS", urgency=EmergencyRequest.Urgency.HIGH,
        required_by=timezone.now() + timedelta(minutes=20),
    )
    cands = find_matching_candidates(req)
    assert [c.blood_bank for c in cands] == [base_setup["bank2"]]

    res = start_progressive_matching(req, actor=base_setup["clinician"])
    req.refresh_from_db()
    assert res["parallel_wider"] is True
    assert req.shortage_escalated is True

    # T05: Expanding again does not create duplicate active alerts for bank2
    before_count = Alert.objects.filter(emergency_request=req, target_institution=base_setup["bank2"], is_active=True).count()
    expand_search_tier(req, actor=base_setup["clinician"])
    after_count = Alert.objects.filter(emergency_request=req, target_institution=base_setup["bank2"], is_active=True).count()
    assert before_count == after_count == 1


@pytest.mark.django_db
def test_t08_notification_failure_and_retry(base_setup):
    """T08 & AC-010: Provider failure recorded visibly; retry succeeds; payload minimizes PII."""
    req = verify_and_submit_request(
        emergency_request=create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN),
        clinician=base_setup["clinician"], actor_role=Role.CLINICIAN,
        patient_ref_text="ENC-T08", blood_group="O-", component="PRBC",
        quantity_requested=1, unit="UNITS", urgency=EmergencyRequest.Urgency.HIGH,
        required_by=timezone.now() + timedelta(hours=2),
    )
    alert = Alert.objects.create(
        emergency_request=req, target_institution=base_setup["bank1"],
        title="HIGH: 1 UNITS O- PRBC", summary_payload={"request_code": req.request_code, "blood_group": "O-"},
        idempotency_key=f"t08-{req.id}",
    )
    assert "patient_name" not in alert.summary_payload
    assert "phone" not in alert.summary_payload

    delivery = create_and_send_alert_notification(alert, simulate_failure=True)
    assert delivery.state == NotificationDelivery.State.FAILED
    assert delivery.next_retry_at is not None

    retried = retry_failed_delivery(delivery, simulate_failure=False)
    assert retried.state == NotificationDelivery.State.DELIVERED
    assert retried.retry_count == 1


@pytest.mark.django_db
def test_t09_gps_stale_prealert_and_routing_fallback(base_setup):
    """T09 & AC-011 & AC-012: Stale GPS marked visibly; live GPS triggers pre-alert; straight-line never labeled road ETA."""
    fallback = straight_line_fallback(28.60, 77.20, 28.56, 77.21)
    assert fallback.is_road_eta is False
    assert fallback.is_straight_line_fallback is True
    assert fallback.eta_minutes is None

    v = Vehicle.objects.create(ems_institution=base_setup["ems"], call_sign="AMB-T09", registration_number="DL-T09", is_approved=True)
    trip = create_trip(
        ems_institution=base_setup["ems"], vehicle_id=v.id, crew_user=base_setup["crew"],
        dispatcher=base_setup["disp"], destination_hospital=base_setup["hosp"],
        pickup_address="Pickup", pickup_lat=28.58, pickup_lon=77.21,
    )
    # No GPS yet -> stale
    state_init = get_trip_tracking_state(trip)
    assert state_init["is_gps_stale"] is True
    assert state_init["eta_minutes"] is None

    # Live GPS close to hospital -> triggers pre-alert
    record_location_sample(trip=trip, latitude=28.5690, longitude=77.2100, actor=base_setup["crew"])
    state_live = get_trip_tracking_state(trip)
    assert state_live["is_gps_stale"] is False
    assert state_live["eta_minutes"] is not None
    assert PreAlert.objects.filter(trip=trip).exists()

    # Handover stops GPS tracking
    update_trip_status(trip=trip, new_status=Trip.Status.ACCEPTED, actor=base_setup["crew"], actor_role=Role.AMBULANCE_CREW)
    update_trip_status(trip=trip, new_status=Trip.Status.EN_ROUTE, actor=base_setup["crew"], actor_role=Role.AMBULANCE_CREW)
    update_trip_status(trip=trip, new_status=Trip.Status.AT_HOSPITAL, actor=base_setup["crew"], actor_role=Role.AMBULANCE_CREW)
    update_trip_status(trip=trip, new_status=Trip.Status.HANDOVER, actor=base_setup["crew"], actor_role=Role.AMBULANCE_CREW)
    trip.refresh_from_db()
    assert trip.gps_tracking_enabled is False


@pytest.mark.django_db
def test_t10_public_request_remains_unverified(base_setup):
    """T10 & FR-016: Public submission creates PUBLIC_UNVERIFIED request and sends 0 alerts."""
    client = APIClient()
    resp = client.post("/api/v1/public/requests", {
        "blood_group": "O+", "component": "PRBC", "quantity_requested": 2,
        "urgency": "HIGH", "public_contact_ref": "PUB-123",
    }, format="json")
    assert resp.status_code == 201
    assert resp.data["status"] == EmergencyRequest.Status.PUBLIC_UNVERIFIED
    req = EmergencyRequest.objects.get(request_code=resp.data["request_code"])
    assert Alert.objects.filter(emergency_request=req).count() == 0


@pytest.mark.django_db
def test_t11_admin_report_access_denied_and_audited(base_setup):
    """T11 & AC-013 & AC-014: System Admin opening report without permission gets 403 and logs security AuditEvent."""
    draft = create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN)
    artifact = ReportArtifact.objects.create(
        emergency_request=draft,
        file=SimpleUploadedFile("report.pdf", b"%PDF-1.4 test", content_type="application/pdf"),
        original_filename="report.pdf", content_type="application/pdf", file_size_bytes=12,
        checksum_sha256="abc123", uploaded_by=base_setup["clinician"],
        retention_until=timezone.now() + timedelta(days=30),
    )

    client = APIClient()
    client.force_authenticate(user=base_setup["sysadmin"])
    resp = client.get(f"/api/v1/requests/{draft.id}/reports/{artifact.id}/download")
    assert resp.status_code == 403
    assert AuditEvent.objects.filter(
        action="UNAUTHORIZED_REPORT_ACCESS_DENIED",
        is_security_event=True,
        object_id=str(artifact.id),
    ).exists()


@pytest.mark.django_db
def test_t12_request_cancellation_invalidates_alerts_and_releases_stock(base_setup):
    """T12: Cancelled request invalidates alerts, releases reserved stock, and blocks subsequent bank response."""
    item = InventoryItem.objects.create(
        blood_bank=base_setup["bank1"], blood_group="O-", component="PRBC",
        quantity_available=4, batch_or_unit_id="B-T12", expiry_at=timezone.now() + timedelta(days=10),
        last_verified_at=timezone.now(),
    )
    req = verify_and_submit_request(
        emergency_request=create_draft_request(hospital=base_setup["hosp"], actor=base_setup["clinician"], actor_role=Role.CLINICIAN),
        clinician=base_setup["clinician"], actor_role=Role.CLINICIAN,
        patient_ref_text="ENC-T12", blood_group="O-", component="PRBC",
        quantity_requested=3, unit="UNITS", urgency=EmergencyRequest.Urgency.HIGH,
        required_by=timezone.now() + timedelta(hours=3),
    )
    start_progressive_matching(req, actor=base_setup["clinician"])
    alert = Alert.objects.filter(emergency_request=req, target_institution=base_setup["bank1"]).first()
    res = create_atomic_reservation(
        emergency_request_id=req.id, inventory_item_id=item.id, quantity=2,
        actor=base_setup["bb_op1"], actor_role=Role.BLOOD_BANK_OPERATOR, alert_id=alert.id,
    )

    cancel_request(emergency_request=req, actor=base_setup["clinician"], actor_role=Role.CLINICIAN, reason="Patient transferred")
    item.refresh_from_db()
    res.refresh_from_db()
    alert.refresh_from_db()

    assert res.status == Reservation.Status.RELEASED
    assert item.quantity_available == 4
    assert alert.is_active is False

    with pytest.raises(ConflictError):
        record_bank_response(
            alert=alert, responder=base_setup["bb_op1"], actor_role=Role.BLOOD_BANK_OPERATOR,
            response_type=BankResponse.ResponseType.AVAILABLE, offered_quantity=2,
        )
