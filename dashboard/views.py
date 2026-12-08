from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from accounts.models import Role, HOSPITAL_ROLES, BLOOD_BANK_ROLES, EMS_ROLES, User
from accounts.permissions import get_active_membership
from accounts.services import set_user_activation
from ambulances.models import Trip, Vehicle
from ambulances.services import create_trip, update_trip_status
from audit.models import AuditEvent
from audit.services import log_audit_event
from core.exceptions import DomainError, ConflictError
from emergency_requests.models import EmergencyRequest, OCRField
from emergency_requests.services import (
    create_draft_request,
    create_public_unverified_request,
    attach_report_and_run_ocr,
    verify_and_submit_request,
    cancel_request,
    close_request,
)
from institutions.models import Institution
from institutions.services import update_institution_verification
from inventory.models import InventoryItem, BloodGroup, BloodComponent
from inventory.services import create_or_update_inventory_item, adjust_inventory_stock, verify_inventory_freshness
from matching.services import start_progressive_matching, expand_search_tier
from notifications.models import Alert, BankResponse, NotificationDelivery
from notifications.services import record_bank_response, retry_failed_delivery
from reservations.models import Reservation
from reservations.services import (
    create_atomic_reservation,
    dispatch_reservation,
    confirm_receipt_reservation,
    release_reservation,
)
from tracking.models import PreAlert
from tracking.services import get_trip_tracking_state, advance_simulated_gps, send_hospital_pre_alert


def login_view(request):
    if request.user.is_authenticated:
        return redirect("portal_redirect")
    error = ""
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=username, password=password)
        if user and user.is_active and not user.is_suspended:
            login(request, user)
            primary = user.get_primary_membership()
            if primary:
                request.session["active_membership_id"] = str(primary.id)
            log_audit_event(
                actor=user,
                actor_role=primary.role if primary else "",
                institution=primary.institution if primary else None,
                action="USER_LOGGED_IN",
                object_type="User",
                object_id=user.id,
            )
            return redirect("portal_redirect")
        error = "Invalid credentials or account suspended."
    return render(request, "login.html", {"error": error})


def logout_view(request):
    if request.user.is_authenticated:
        log_audit_event(actor=request.user, action="USER_LOGGED_OUT", object_type="User", object_id=request.user.id)
    logout(request)
    return redirect("login")


@login_required
def portal_redirect_view(request):
    m = get_active_membership(request)
    if not m:
        return redirect("role_select")
    if m.portal_type == "HOSPITAL":
        return redirect("hospital_dashboard")
    if m.portal_type == "BLOOD_BANK":
        return redirect("blood_bank_dashboard")
    if m.portal_type == "EMS":
        return redirect("ems_portal")
    if m.portal_type == "ADMIN":
        return redirect("admin_portal")
    return redirect("public_help")


@login_required
def role_select_view(request):
    memberships = request.user.active_memberships()
    if request.method == "POST":
        mid = request.POST.get("membership_id")
        match = memberships.filter(id=mid).first()
        if match:
            request.session["active_membership_id"] = str(match.id)
            return redirect("portal_redirect")
        messages.error(request, "Invalid role selection.")
    return render(request, "role_select.html", {"memberships": memberships})


def public_help_view(request):
    created_req = None
    lookup_req = None
    if request.method == "POST":
        try:
            created_req = create_public_unverified_request(
                blood_group=request.POST.get("blood_group", "O+"),
                component=request.POST.get("component", "PRBC"),
                quantity_requested=int(request.POST.get("quantity_requested") or 1),
                urgency=request.POST.get("urgency", EmergencyRequest.Urgency.HIGH),
                public_contact_ref=request.POST.get("public_contact_ref", ""),
                clinical_notes=request.POST.get("clinical_notes", ""),
            )
            messages.success(request, f"Unverified public request {created_req.request_code} created.")
        except Exception as exc:
            messages.error(request, str(exc))
    elif request.GET.get("code"):
        lookup_req = EmergencyRequest.objects.filter(
            request_code=request.GET.get("code").strip().upper(),
            is_public_submission=True,
        ).first()
    return render(
        request,
        "public_help.html",
        {
            "created_req": created_req,
            "lookup_req": lookup_req,
            "blood_groups": BloodGroup.choices,
            "components": BloodComponent.choices,
            "urgencies": EmergencyRequest.Urgency.choices,
        },
    )


@login_required
def hospital_dashboard_view(request):
    m = get_active_membership(request, allowed_roles=HOSPITAL_ROLES)
    if not m:
        messages.error(request, "Hospital role required.")
        return redirect("portal_redirect")

    reqs = EmergencyRequest.objects.filter(hospital=m.institution).order_by("-created_at")
    active_requests = reqs.filter(
        status__in=[
            EmergencyRequest.Status.VERIFIED,
            EmergencyRequest.Status.SEARCHING,
            EmergencyRequest.Status.PARTIALLY_FULFILLED,
            EmergencyRequest.Status.FULFILLED,
        ]
    )
    pending_verification = reqs.filter(
        status__in=[EmergencyRequest.Status.DRAFT, EmergencyRequest.Status.PUBLIC_UNVERIFIED]
    )
    shortages = reqs.filter(shortage_escalated=True).exclude(
        status__in=[EmergencyRequest.Status.CLOSED, EmergencyRequest.Status.CANCELLED]
    )
    incoming_trips = Trip.objects.filter(destination_hospital=m.institution).exclude(
        status__in=[Trip.Status.HANDOVER, Trip.Status.CANCELLED]
    ).select_related("vehicle", "crew_user")
    pre_alerts = PreAlert.objects.filter(destination_hospital=m.institution).order_by("-created_at")[:10]
    alerts = Alert.objects.filter(target_institution=m.institution).order_by("-created_at")[:15]
    reservations = Reservation.objects.filter(emergency_request__hospital=m.institution).select_related(
        "blood_bank", "emergency_request", "inventory_item"
    ).order_by("-created_at")[:20]

    return render(
        request,
        "hospital_dashboard.html",
        {
            "membership": m,
            "active_requests": active_requests,
            "pending_verification": pending_verification,
            "shortages": shortages,
            "incoming_trips": incoming_trips,
            "pre_alerts": pre_alerts,
            "alerts": alerts,
            "reservations": reservations,
            "all_requests": reqs[:25],
        },
    )


@login_required
def hospital_request_create_view(request):
    m = get_active_membership(request, allowed_roles=HOSPITAL_ROLES)
    if not m:
        messages.error(request, "Hospital role required.")
        return redirect("portal_redirect")
    if not m.institution.is_verified:
        messages.error(request, "Your hospital is not verified yet and cannot issue operational requests.")
        return redirect("hospital_dashboard")

    if request.method == "POST":
        try:
            req_by = parse_datetime(request.POST.get("required_by", "")) if request.POST.get("required_by") else None
            qty_raw = request.POST.get("quantity_requested")
            draft = create_draft_request(
                hospital=m.institution,
                actor=request.user,
                actor_role=m.role,
                patient_ref_text=request.POST.get("patient_ref_text", ""),
                blood_group=request.POST.get("blood_group", ""),
                component=request.POST.get("component", ""),
                quantity_requested=int(qty_raw) if qty_raw else None,
                unit=request.POST.get("unit", "UNITS"),
                urgency=request.POST.get("urgency", EmergencyRequest.Urgency.HIGH),
                required_by=req_by,
                clinical_notes=request.POST.get("clinical_notes", ""),
            )
            uploaded = request.FILES.get("report_file")
            if uploaded:
                artifact = attach_report_and_run_ocr(
                    emergency_request=draft,
                    uploaded_file=uploaded,
                    actor=request.user,
                    actor_role=m.role,
                )
                if artifact.ocr_state == "FAILED":
                    messages.warning(request, "OCR failed to extract fields; please complete manual entry below.")
                else:
                    messages.info(request, "Report uploaded & OCR draft extracted. Clinician verification is required before alerts are sent.")
            else:
                messages.success(request, f"Draft {draft.request_code} created. Clinician verification required to submit.")
            return redirect("hospital_request_detail", request_id=draft.id)
        except (DomainError, ConflictError) as exc:
            messages.error(request, exc.message)
        except Exception as exc:
            messages.error(request, str(exc))

    default_deadline = (timezone.now() + timezone.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    return render(
        request,
        "request_create.html",
        {
            "membership": m,
            "blood_groups": BloodGroup.choices,
            "components": BloodComponent.choices,
            "urgencies": EmergencyRequest.Urgency.choices,
            "default_deadline": default_deadline,
        },
    )


@login_required
def hospital_request_detail_view(request, request_id):
    m = get_active_membership(request, allowed_roles=HOSPITAL_ROLES)
    if not m:
        messages.error(request, "Hospital role required.")
        return redirect("portal_redirect")

    req = get_object_or_404(EmergencyRequest, id=request_id, hospital=m.institution)

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "upload_report":
                uploaded = request.FILES.get("report_file")
                if not uploaded:
                    raise DomainError("Please select a PDF or image file.")
                artifact = attach_report_and_run_ocr(
                    emergency_request=req, uploaded_file=uploaded, actor=request.user, actor_role=m.role
                )
                if artifact.ocr_state == "FAILED":
                    messages.warning(request, "OCR failed; manual entry remains available.")
                else:
                    messages.success(request, "Report processed. Review extracted fields before clinical confirmation.")

            elif action == "verify_submit":
                if m.role != Role.CLINICIAN:
                    raise DomainError("Only an Authorised Clinician can verify and submit emergency blood requests.")
                req_by = parse_datetime(request.POST.get("required_by", ""))
                qty_raw = request.POST.get("quantity_requested")
                verified = verify_and_submit_request(
                    emergency_request=req,
                    clinician=request.user,
                    actor_role=m.role,
                    patient_ref_text=request.POST.get("patient_ref_text", ""),
                    blood_group=request.POST.get("blood_group", ""),
                    component=request.POST.get("component", ""),
                    quantity_requested=int(qty_raw) if qty_raw else 0,
                    unit=request.POST.get("unit", "UNITS"),
                    urgency=request.POST.get("urgency", EmergencyRequest.Urgency.HIGH),
                    required_by=req_by,
                    clinical_notes=request.POST.get("clinical_notes", ""),
                    duplicate_override_reason=request.POST.get("duplicate_override_reason", ""),
                    resolve_conflicts=bool(request.POST.get("resolve_conflicts")),
                )
                match_res = start_progressive_matching(verified, actor=request.user)
                messages.success(
                    request,
                    f"Request {verified.request_code} clinically verified! Tier {match_res['tier']} matching sent {match_res['alerts_created']} bank alert(s).",
                )

            elif action == "expand_search":
                res = expand_search_tier(req, actor=request.user, reason="Manual coordinator tier expansion")
                messages.info(request, f"Search expanded to Tier {res['tier']} ({res['alerts_created']} new alerts).")

            elif action == "cancel_request":
                cancel_request(
                    emergency_request=req,
                    actor=request.user,
                    actor_role=m.role,
                    reason=request.POST.get("reason", ""),
                )
                messages.warning(request, f"Request {req.request_code} cancelled and active alerts invalidated.")

            elif action == "close_request":
                close_request(
                    emergency_request=req,
                    actor=request.user,
                    actor_role=m.role,
                    reason=request.POST.get("reason", "Fulfilment completed"),
                )
                messages.success(request, f"Request {req.request_code} closed.")

            elif action == "confirm_receipt":
                res_obj = get_object_or_404(Reservation, id=request.POST.get("reservation_id"), emergency_request=req)
                confirm_receipt_reservation(
                    reservation=res_obj,
                    actor=request.user,
                    actor_role=m.role,
                    has_discrepancy=bool(request.POST.get("has_discrepancy")),
                    discrepancy_notes=request.POST.get("discrepancy_notes", ""),
                )
                messages.success(request, "Hospital receipt recorded.")

            return redirect("hospital_request_detail", request_id=req.id)
        except (DomainError, ConflictError) as exc:
            messages.error(request, exc.message)

    ocr_fields = req.ocr_fields.all()
    ocr_prefill = {f.field_key: f.extracted_value for f in ocr_fields}
    alerts = req.alerts.select_related("target_institution").prefetch_related("responses").all()
    reservations = req.reservations.select_related("blood_bank", "inventory_item").all()
    timeline = AuditEvent.objects.filter(object_id=str(req.id)).order_by("-created_at")[:30]

    return render(
        request,
        "request_detail.html",
        {
            "membership": m,
            "req": req,
            "reports": req.reports.all(),
            "ocr_fields": ocr_fields,
            "ocr_prefill": ocr_prefill,
            "has_ocr_conflict": ocr_fields.filter(has_conflict=True, verification_status=OCRField.VerificationStatus.CONFLICT).exists(),
            "alerts": alerts,
            "reservations": reservations,
            "timeline": timeline,
            "blood_groups": BloodGroup.choices,
            "components": BloodComponent.choices,
            "urgencies": EmergencyRequest.Urgency.choices,
            "default_deadline": (req.required_by or (timezone.now() + timezone.timedelta(hours=2))).strftime("%Y-%m-%dT%H:%M"),
        },
    )


@login_required
def blood_bank_dashboard_view(request):
    m = get_active_membership(request, allowed_roles=BLOOD_BANK_ROLES)
    if not m:
        messages.error(request, "Blood bank role required.")
        return redirect("portal_redirect")

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "add_inventory":
                create_or_update_inventory_item(
                    blood_bank=m.institution,
                    actor=request.user,
                    actor_role=m.role,
                    blood_group=request.POST.get("blood_group"),
                    component=request.POST.get("component"),
                    quantity_available=int(request.POST.get("quantity_available") or 0),
                    unit=request.POST.get("unit", "UNITS"),
                    batch_or_unit_id=request.POST.get("batch_or_unit_id", ""),
                    expiry_at=parse_datetime(request.POST.get("expiry_at")),
                    reason="Added via Blood Bank portal",
                )
                messages.success(request, "Inventory batch saved.")

            elif action == "verify_freshness":
                item = get_object_or_404(InventoryItem, id=request.POST.get("item_id"), blood_bank=m.institution)
                verify_inventory_freshness(item=item, actor=request.user, actor_role=m.role)
                messages.success(request, f"Batch {item.batch_or_unit_id} verified fresh.")

            elif action == "adjust_stock":
                item = get_object_or_404(InventoryItem, id=request.POST.get("item_id"), blood_bank=m.institution)
                adjust_inventory_stock(
                    item=item,
                    actor=request.user,
                    actor_role=m.role,
                    new_quantity_available=int(request.POST.get("quantity_available")),
                    new_status=request.POST.get("status"),
                    reason=request.POST.get("reason", ""),
                )
                messages.success(request, f"Batch {item.batch_or_unit_id} adjusted and audited.")

            elif action == "respond_alert":
                alert = get_object_or_404(Alert, id=request.POST.get("alert_id"), target_institution=m.institution)
                record_bank_response(
                    alert=alert,
                    responder=request.user,
                    actor_role=m.role,
                    response_type=request.POST.get("response_type"),
                    offered_quantity=int(request.POST.get("offered_quantity") or 0),
                    notes=request.POST.get("notes", ""),
                )
                messages.success(request, "Response recorded. Note: availability response is not a reservation until stock is reserved.")

            elif action == "reserve_stock":
                create_atomic_reservation(
                    emergency_request_id=request.POST.get("emergency_request_id"),
                    inventory_item_id=request.POST.get("inventory_item_id"),
                    quantity=int(request.POST.get("quantity") or 0),
                    actor=request.user,
                    actor_role=m.role,
                    alert_id=request.POST.get("alert_id"),
                )
                messages.success(request, "Stock reserved atomically!")

            elif action == "dispatch_reservation":
                res_obj = get_object_or_404(Reservation, id=request.POST.get("reservation_id"), blood_bank=m.institution)
                dispatch_reservation(reservation=res_obj, actor=request.user, actor_role=m.role)
                messages.success(request, "Reservation marked DISPATCHED.")

            elif action == "release_reservation":
                res_obj = get_object_or_404(Reservation, id=request.POST.get("reservation_id"), blood_bank=m.institution)
                release_reservation(
                    reservation=res_obj,
                    actor=request.user,
                    actor_role=m.role,
                    reason=request.POST.get("reason", "Released by blood bank"),
                )
                messages.info(request, "Reservation released back to available stock.")

            return redirect("blood_bank_dashboard")
        except (DomainError, ConflictError) as exc:
            messages.error(request, exc.message)

    inventory_items = InventoryItem.objects.filter(blood_bank=m.institution).order_by("expiry_at")
    alerts = Alert.objects.filter(target_institution=m.institution).select_related("emergency_request").prefetch_related("responses").order_by("-created_at")
    reservations = Reservation.objects.filter(blood_bank=m.institution).select_related(
        "emergency_request", "inventory_item"
    ).order_by("-created_at")

    return render(
        request,
        "blood_bank_dashboard.html",
        {
            "membership": m,
            "inventory_items": inventory_items,
            "stale_count": sum(1 for i in inventory_items if not i.is_fresh),
            "alerts": alerts[:25],
            "reservations": reservations[:25],
            "blood_groups": BloodGroup.choices,
            "components": BloodComponent.choices,
            "status_choices": InventoryItem.Status.choices,
            "default_expiry": (timezone.now() + timezone.timedelta(days=25)).strftime("%Y-%m-%dT%H:%M"),
        },
    )


@login_required
def ems_portal_view(request):
    m = get_active_membership(request, allowed_roles=EMS_ROLES)
    if not m:
        messages.error(request, "EMS Dispatcher or Ambulance Crew role required.")
        return redirect("portal_redirect")

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "create_trip" and m.role == Role.EMS_DISPATCHER:
                dest = get_object_or_404(Institution, id=request.POST.get("destination_hospital_id"))
                crew = get_object_or_404(User, id=request.POST.get("crew_user_id"))
                create_trip(
                    ems_institution=m.institution,
                    vehicle_id=request.POST.get("vehicle_id"),
                    crew_user=crew,
                    dispatcher=request.user,
                    destination_hospital=dest,
                    pickup_address=request.POST.get("pickup_address", "Emergency Pickup"),
                    pickup_lat=float(request.POST.get("pickup_lat") or 28.6289),
                    pickup_lon=float(request.POST.get("pickup_lon") or 77.2065),
                    emergency_summary=request.POST.get("emergency_summary", "Blood / Emergency Medical Transport"),
                    simulated_gps_mode=True,
                )
                messages.success(request, "Ambulance trip assigned.")

            elif action == "update_status":
                trip = get_object_or_404(Trip, id=request.POST.get("trip_id"), ems_institution=m.institution)
                update_trip_status(
                    trip=trip,
                    new_status=request.POST.get("status"),
                    actor=request.user,
                    actor_role=m.role,
                    reason=request.POST.get("reason", ""),
                )
                messages.success(request, f"Trip {trip.trip_code} updated to {request.POST.get('status')}.")

            elif action == "simulate_step":
                trip = get_object_or_404(Trip, id=request.POST.get("trip_id"), ems_institution=m.institution)
                advance_simulated_gps(trip, actor=request.user)
                messages.info(request, f"Simulated GPS stepped for {trip.trip_code}.")

            elif action == "send_pre_alert":
                trip = get_object_or_404(Trip, id=request.POST.get("trip_id"), ems_institution=m.institution)
                send_hospital_pre_alert(trip=trip, triggered_by="DISPATCHER", actor=request.user)
                messages.success(request, f"Pre-arrival alert sent to {trip.destination_hospital.name}.")

            return redirect("ems_portal")
        except (DomainError, ConflictError) as exc:
            messages.error(request, exc.message)

    trips_qs = Trip.objects.filter(ems_institution=m.institution).select_related("vehicle", "crew_user", "destination_hospital")
    if m.role == Role.AMBULANCE_CREW:
        trips_qs = trips_qs.filter(crew_user=request.user)

    trips = list(trips_qs.order_by("-created_at")[:20])
    active_trip = next((t for t in trips if t.is_active_trip), trips[0] if trips else None)
    active_tracking = get_trip_tracking_state(active_trip) if active_trip else None

    vehicles = Vehicle.objects.filter(ems_institution=m.institution, is_approved=True)
    hospitals = Institution.objects.filter(institution_type=Institution.InstitutionType.HOSPITAL, verification_status=Institution.VerificationStatus.VERIFIED)
    crew_users = User.objects.filter(memberships__institution=m.institution, memberships__role=Role.AMBULANCE_CREW, memberships__status="ACTIVE").distinct()

    return render(
        request,
        "ems_portal.html",
        {
            "membership": m,
            "trips": trips,
            "active_trip": active_trip,
            "active_tracking": active_tracking,
            "vehicles": vehicles,
            "hospitals": hospitals,
            "crew_users": crew_users,
        },
    )


@login_required
def admin_portal_view(request):
    m = get_active_membership(request, allowed_roles={Role.SYSTEM_ADMIN})
    if not m:
        messages.error(request, "System Admin role required.")
        return redirect("portal_redirect")

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "verify_institution":
                inst = get_object_or_404(Institution, id=request.POST.get("institution_id"))
                update_institution_verification(
                    institution=inst,
                    new_status=request.POST.get("status"),
                    reason=request.POST.get("reason", ""),
                    actor=request.user,
                )
                messages.success(request, f"{inst.name} updated to {request.POST.get('status')}.")
            elif action == "toggle_user":
                target = get_object_or_404(User, id=request.POST.get("user_id"))
                set_user_activation(
                    target_user=target,
                    is_active=request.POST.get("is_active") == "true",
                    is_suspended=request.POST.get("is_suspended") == "true",
                    reason=request.POST.get("reason", ""),
                    actor=request.user,
                )
                messages.success(request, f"User {target.username} updated.")
            elif action == "retry_notification":
                delivery = get_object_or_404(NotificationDelivery, id=request.POST.get("delivery_id"))
                retry_failed_delivery(delivery)
                messages.info(request, "Notification retried.")
            return redirect("admin_portal")
        except (DomainError, ConflictError) as exc:
            messages.error(request, exc.message)

    institutions = Institution.objects.all().order_by("verification_status", "name")
    users = User.objects.all().order_by("username")[:50]
    failed_deliveries = NotificationDelivery.objects.filter(state=NotificationDelivery.State.FAILED).select_related("alert")[:20]
    audit_events = AuditEvent.objects.select_related("actor", "institution").order_by("-created_at")[:40]
    active_requests = EmergencyRequest.objects.filter(
        status__in=[EmergencyRequest.Status.VERIFIED, EmergencyRequest.Status.SEARCHING, EmergencyRequest.Status.PARTIALLY_FULFILLED]
    )

    return render(
        request,
        "admin_portal.html",
        {
            "membership": m,
            "institutions": institutions,
            "users": users,
            "failed_deliveries": failed_deliveries,
            "audit_events": audit_events,
            "active_requests_count": active_requests.count(),
            "stale_inventory_count": sum(1 for i in InventoryItem.objects.all() if not i.is_fresh),
            "active_trips_count": Trip.objects.exclude(status__in=[Trip.Status.HANDOVER, Trip.Status.CANCELLED]).count(),
        },
    )


@login_required
def notifications_centre_view(request):
    m = get_active_membership(request)
    qs = Alert.objects.select_related("target_institution", "emergency_request").prefetch_related("deliveries")
    if m and m.role != Role.SYSTEM_ADMIN:
        qs = qs.filter(target_institution=m.institution)
    return render(request, "notifications_centre.html", {"membership": m, "alerts": qs.order_by("-created_at")[:50]})


@login_required
def profile_view(request):
    m = get_active_membership(request)
    return render(request, "profile.html", {"membership": m, "memberships": request.user.active_memberships()})
