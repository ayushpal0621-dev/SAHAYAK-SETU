from datetime import timedelta
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from accounts.models import User, Membership, Role
from ambulances.models import Vehicle, Trip
from emergency_requests.models import EmergencyRequest
from institutions.models import Institution
from inventory.models import InventoryItem, BloodGroup, BloodComponent
from matching.models import CompatibilityRuleSet, SearchPolicy


STANDARD_COMPATIBILITY_RULES = {
    "PRBC": {
        "O-": ["O-"],
        "O+": ["O+", "O-"],
        "A-": ["A-", "O-"],
        "A+": ["A+", "A-", "O+", "O-"],
        "B-": ["B-", "O-"],
        "B+": ["B+", "B-", "O+", "O-"],
        "AB-": ["AB-", "A-", "B-", "O-"],
        "AB+": ["AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"],
    },
    "WHOLE_BLOOD": {
        "O-": ["O-"],
        "O+": ["O+"],
        "A-": ["A-"],
        "A+": ["A+"],
        "B-": ["B-"],
        "B+": ["B+"],
        "AB-": ["AB-"],
        "AB+": ["AB+"],
    },
    "FFP": {
        "O-": ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"],
        "O+": ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"],
        "A-": ["A-", "A+", "AB-", "AB+"],
        "A+": ["A+", "A-", "AB+", "AB-"],
        "B-": ["B-", "B+", "AB-", "AB+"],
        "B+": ["B+", "B-", "AB+", "AB-"],
        "AB-": ["AB-", "AB+"],
        "AB+": ["AB+", "AB-"],
    },
    "DEFAULT": {
        "O-": ["O-"],
        "O+": ["O+", "O-"],
        "A-": ["A-", "O-"],
        "A+": ["A+", "A-", "O+", "O-"],
        "B-": ["B-", "O-"],
        "B+": ["B+", "B-", "O+", "O-"],
        "AB-": ["AB-", "A-", "B-", "O-"],
        "AB+": ["AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"],
    },
}


class Command(BaseCommand):
    help = "Seed synthetic demo institutions, users, compatibility rules, search policies, inventory, vehicles and sample flows."

    @transaction.atomic
    def handle(self, *args, **options):
        now = timezone.now()
        demo_pw = "SahayakDemo@2026"

        # 1. System Admin
        sysadmin, _ = User.objects.get_or_create(
            username="sysadmin",
            defaults={"email": "sysadmin@sahayaksetu.demo", "full_name": "Aarav Mehta (System Admin)", "is_staff": True, "is_synthetic": True},
        )
        sysadmin.set_password(demo_pw)
        sysadmin.save()
        Membership.objects.get_or_create(
            user=sysadmin, institution=None, role=Role.SYSTEM_ADMIN,
            defaults={"status": Membership.Status.ACTIVE, "is_default": True},
        )

        # 2. Compatibility Rules & Search Policies
        CompatibilityRuleSet.objects.get_or_create(
            version="1.0",
            defaults={
                "name": "National Clinical Transfusion Compatibility Baseline",
                "rules_json": STANDARD_COMPATIBILITY_RULES,
                "is_approved": True,
                "is_active": True,
                "approved_by": sysadmin,
                "approved_at": now,
            },
        )
        for tier, scope, eta_max, win_min in [
            (1, "NEARBY", 20, 10),
            (2, "CITY", 45, 15),
            (3, "REGIONAL", 120, 20),
            (4, "ESCALATION", 240, 30),
        ]:
            SearchPolicy.objects.get_or_create(
                version="1.0",
                tier=tier,
                defaults={
                    "name": f"Pilot Policy Tier {tier}",
                    "region_scope": scope,
                    "max_eta_minutes": eta_max,
                    "response_window_minutes": win_min,
                    "parallel_urgent_enabled": True,
                    "urgent_deadline_threshold_minutes": 45,
                    "is_active": True,
                },
            )

        # 3. Synthetic Institutions
        def _inst(name, itype, reg, city, region, lat, lon, vstatus):
            obj, _ = Institution.objects.get_or_create(
                registration_ref=reg,
                defaults={
                    "name": name,
                    "institution_type": itype,
                    "address": f"{name}, {city}",
                    "city": city,
                    "region": region,
                    "latitude": lat,
                    "longitude": lon,
                    "verification_status": vstatus,
                    "verified_by": sysadmin if vstatus == Institution.VerificationStatus.VERIFIED else None,
                    "verified_at": now if vstatus == Institution.VerificationStatus.VERIFIED else None,
                    "is_synthetic": True,
                },
            )
            return obj

        h_city = _inst("City General Hospital (Simulated)", Institution.InstitutionType.HOSPITAL, "REG-HOSP-001", "New Delhi", "NCR", 28.5672, 77.2100, Institution.VerificationStatus.VERIFIED)
        _inst("Metro Trauma & Heart Centre (Simulated)", Institution.InstitutionType.HOSPITAL, "REG-HOSP-002", "New Delhi", "NCR", 28.6353, 77.2250, Institution.VerificationStatus.VERIFIED)
        _inst("Eastside Medical Institute (Simulated)", Institution.InstitutionType.HOSPITAL, "REG-HOSP-003", "Noida", "NCR", 28.5855, 77.3100, Institution.VerificationStatus.VERIFIED)
        h_pending = _inst("Pending Community Clinic (Simulated)", Institution.InstitutionType.HOSPITAL, "REG-HOSP-PEND", "New Delhi", "NCR", 28.6000, 77.2000, Institution.VerificationStatus.PENDING)

        bb_redcross = _inst("Central Red Cross Blood Bank (Simulated)", Institution.InstitutionType.BLOOD_BANK, "REG-BB-001", "New Delhi", "NCR", 28.6289, 77.2065, Institution.VerificationStatus.VERIFIED)
        bb_north = _inst("North Zone Blood Centre (Simulated)", Institution.InstitutionType.BLOOD_BANK, "REG-BB-002", "New Delhi", "NCR", 28.6863, 77.2217, Institution.VerificationStatus.VERIFIED)
        bb_regional = _inst("Regional Lifeline Blood Bank (Simulated)", Institution.InstitutionType.BLOOD_BANK, "REG-BB-003", "Gurugram", "NCR", 28.4595, 77.0266, Institution.VerificationStatus.VERIFIED)
        _inst("Unverified Blood Depot (Simulated)", Institution.InstitutionType.BLOOD_BANK, "REG-BB-PEND", "New Delhi", "NCR", 28.5500, 77.1800, Institution.VerificationStatus.PENDING)

        ems_metro = _inst("Metro EMS Fleet (Simulated)", Institution.InstitutionType.EMS, "REG-EMS-001", "New Delhi", "NCR", 28.6139, 77.2090, Institution.VerificationStatus.VERIFIED)
        _inst("Rapid Care EMS (Simulated)", Institution.InstitutionType.EMS, "REG-EMS-002", "Noida", "NCR", 28.5700, 77.3200, Institution.VerificationStatus.VERIFIED)

        # 4. Demo Users & Memberships
        def _user(uname, fname, inst, role):
            u, _ = User.objects.get_or_create(
                username=uname,
                defaults={"email": f"{uname}@sahayaksetu.demo", "full_name": fname, "is_synthetic": True},
            )
            u.set_password(demo_pw)
            u.save()
            Membership.objects.get_or_create(
                user=u, institution=inst, role=role,
                defaults={"status": Membership.Status.ACTIVE, "granted_by": sysadmin, "is_default": True},
            )
            return u

        doc = _user("doc_aiims", "Dr. Kavita Sharma (Clinician)", h_city, Role.CLINICIAN)
        _user("nurse_aiims", "Nurse Priya Nair (Intake)", h_city, Role.NURSE_INTAKE)
        _user("coord_aiims", "Rohan Verma (Coordinator)", h_city, Role.HOSPITAL_COORDINATOR)
        _user("hadmin_aiims", "Dr. S. Kapoor (Hospital Admin)", h_city, Role.HOSPITAL_ADMIN)
        _user("unverified_hosp", "Pending Clinic Staff", h_pending, Role.CLINICIAN)

        _user("bb_op_redcross", "Anil Kumar (BB Operator)", bb_redcross, Role.BLOOD_BANK_OPERATOR)
        _user("bb_sup_redcross", "Meera Joshi (BB Supervisor)", bb_redcross, Role.BLOOD_BANK_SUPERVISOR)
        _user("bb_op_north", "Vikram Singh (North BB Operator)", bb_north, Role.BLOOD_BANK_OPERATOR)
        _user("bb_op_regional", "Neha Gupta (Regional BB Operator)", bb_regional, Role.BLOOD_BANK_OPERATOR)

        disp = _user("ems_disp_1", "Sanjay Rao (EMS Dispatcher)", ems_metro, Role.EMS_DISPATCHER)
        crew = _user("ems_crew_1", "Rajesh Patel (Ambulance Crew)", ems_metro, Role.AMBULANCE_CREW)

        # 5. Inventory Items
        inv_specs = [
            (bb_redcross, "O-", "PRBC", 4, "RC-ON-101", 20, 1),
            (bb_redcross, "O+", "PRBC", 8, "RC-OP-102", 25, 2),
            (bb_redcross, "A+", "PRBC", 6, "RC-AP-103", 18, 3),
            (bb_redcross, "B+", "FFP", 5, "RC-BP-104", 90, 2),
            (bb_redcross, "O-", "PRBC", 3, "RC-STALE-999", 15, 48),  # Stale (>24h)
            (bb_north, "O-", "PRBC", 2, "NZ-ON-201", 22, 1),
            (bb_north, "A-", "PRBC", 5, "NZ-AN-202", 20, 4),
            (bb_regional, "O-", "PRBC", 6, "RG-ON-301", 28, 2),
        ]
        for bank, bg, comp, qty, batch, exp_days, age_hours in inv_specs:
            InventoryItem.objects.get_or_create(
                blood_bank=bank,
                batch_or_unit_id=batch,
                defaults={
                    "blood_group": bg,
                    "component": comp,
                    "quantity_available": qty,
                    "unit": InventoryItem.Unit.UNITS,
                    "expiry_at": now + timedelta(days=exp_days),
                    "status": InventoryItem.Status.AVAILABLE,
                    "source": InventoryItem.Source.SEED,
                    "last_verified_at": now - timedelta(hours=age_hours),
                    "is_synthetic": True,
                },
            )

        # 6. Vehicles & Sample Trip
        v1, _ = Vehicle.objects.get_or_create(
            call_sign="AMB-DEL-01",
            defaults={"ems_institution": ems_metro, "registration_number": "DL-01-AMB-1001", "is_approved": True, "status": Vehicle.VehicleStatus.AVAILABLE, "assigned_crew_user": crew, "is_synthetic": True},
        )
        Vehicle.objects.get_or_create(
            call_sign="AMB-DEL-02",
            defaults={"ems_institution": ems_metro, "registration_number": "DL-01-AMB-1002", "is_approved": True, "status": Vehicle.VehicleStatus.AVAILABLE, "is_synthetic": True},
        )

        # Sample Draft Request
        EmergencyRequest.objects.get_or_create(
            idempotency_key="demo-sample-draft-1",
            defaults={
                "hospital": h_city,
                "patient_ref_text": "ENC-DEMO-2026-01",
                "created_by": doc,
                "blood_group": BloodGroup.O_NEG,
                "component": BloodComponent.PRBC,
                "quantity_requested": 2,
                "urgency": EmergencyRequest.Urgency.HIGH,
                "required_by": now + timedelta(hours=3),
                "status": EmergencyRequest.Status.DRAFT,
                "is_synthetic": True,
            },
        )

        if not Trip.objects.exists():
            from ambulances.services import create_trip
            create_trip(
                ems_institution=ems_metro,
                vehicle_id=v1.id,
                crew_user=crew,
                dispatcher=disp,
                destination_hospital=h_city,
                pickup_address="Central Red Cross Blood Bank (Simulated)",
                pickup_lat=bb_redcross.latitude,
                pickup_lon=bb_redcross.longitude,
                emergency_summary="Demo PRBC Blood Unit Transport",
                simulated_gps_mode=True,
            )

        self.stdout.write(self.style.SUCCESS("Sahayak Setu synthetic demo data seeded successfully!"))
