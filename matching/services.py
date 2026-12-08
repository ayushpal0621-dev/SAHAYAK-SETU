from dataclasses import dataclass
from datetime import timedelta
from typing import List, Optional
from django.db import transaction
from django.utils import timezone
from core.adapters.maps import get_maps_adapter
from core.exceptions import DomainError
from institutions.models import Institution
from inventory.models import InventoryItem
from matching.models import CompatibilityRuleSet, SearchPolicy
from notifications.models import Alert
from notifications.services import build_privacy_minimized_bank_payload, create_and_send_alert_notification
from emergency_requests.models import EmergencyRequest
from audit.services import log_audit_event


@dataclass
class CandidateBank:
    blood_bank: Institution
    compatible_available_qty: int
    freshest_verified_at: object
    eta_minutes: Optional[int]
    distance_km: float
    eta_source: str
    is_straight_line_fallback: bool
    has_sufficient_qty: bool


def get_active_compatibility_rules() -> CompatibilityRuleSet:
    """
    FR-041: Compatibility rules are versioned, configurable, and clinically approved.
    Never invent compatibility if none is configured.
    """
    ruleset = (
        CompatibilityRuleSet.objects.filter(is_approved=True, is_active=True)
        .order_by("-approved_at", "-created_at")
        .first()
    )
    if not ruleset:
        raise DomainError(
            "No clinically approved blood compatibility rules are configured. Automatic matching is blocked.",
            code="compatibility_rules_missing",
        )
    return ruleset


def get_compatible_donor_groups(blood_group: str, component: str) -> List[str]:
    ruleset = get_active_compatibility_rules()
    comp_map = ruleset.rules_json.get(component) or ruleset.rules_json.get("DEFAULT") or {}
    groups = comp_map.get(blood_group)
    if not groups:
        raise DomainError(
            f"No approved compatibility rule found for {blood_group} / {component}.",
            code="compatibility_rule_undefined",
        )
    return list(groups)


def find_matching_candidates(
    emergency_request: EmergencyRequest,
    max_eta_minutes: Optional[int] = None,
    region_scope: Optional[str] = None,
) -> List[CandidateBank]:
    """
    Deterministic MVP matching (FR-040..FR-043):
    Filters verified blood banks with compatible, available, non-expired, fresh inventory.
    Ranks deterministically by:
      1) sufficient quantity
      2) freshness (most recently verified)
      3) road ETA (or straight-line distance fallback if routing unavailable)
      4) institution name
    """
    compatible_groups = get_compatible_donor_groups(
        emergency_request.blood_group,
        emergency_request.component,
    )
    remaining = emergency_request.remaining_quantity
    if remaining <= 0:
        return []

    banks_qs = Institution.objects.filter(
        institution_type=Institution.InstitutionType.BLOOD_BANK,
        verification_status=Institution.VerificationStatus.VERIFIED,
        is_active=True,
    )
    if region_scope == "CITY" and emergency_request.hospital:
        banks_qs = banks_qs.filter(city=emergency_request.hospital.city)
    elif region_scope == "REGIONAL" and emergency_request.hospital:
        banks_qs = banks_qs.filter(region=emergency_request.hospital.region)

    maps = get_maps_adapter()
    hosp = emergency_request.hospital
    candidates: List[CandidateBank] = []

    for bank in banks_qs:
        items = InventoryItem.objects.filter(
            blood_bank=bank,
            blood_group__in=compatible_groups,
            component=emergency_request.component,
            status=InventoryItem.Status.AVAILABLE,
            quantity_available__gt=0,
        )
        eligible = [item for item in items if item.is_eligible_for_confirmed_match]
        if not eligible:
            continue

        total_qty = sum(i.quantity_available for i in eligible)
        freshest = max(i.last_verified_at for i in eligible)

        if hosp and hosp.latitude is not None and hosp.longitude is not None and bank.latitude is not None and bank.longitude is not None:
            route = maps.route(bank.latitude, bank.longitude, hosp.latitude, hosp.longitude)
            eta_min = route.eta_minutes
            dist_km = route.distance_km
            eta_source = route.eta_source
            is_fallback = route.is_straight_line_fallback
        else:
            eta_min = None
            dist_km = 0.0
            eta_source = "LOCATION_UNAVAILABLE"
            is_fallback = True

        if max_eta_minutes is not None and eta_min is not None and eta_min > max_eta_minutes:
            continue

        candidates.append(
            CandidateBank(
                blood_bank=bank,
                compatible_available_qty=total_qty,
                freshest_verified_at=freshest,
                eta_minutes=eta_min,
                distance_km=dist_km,
                eta_source=eta_source,
                is_straight_line_fallback=is_fallback,
                has_sufficient_qty=total_qty >= remaining,
            )
        )

    candidates.sort(
        key=lambda c: (
            0 if c.has_sufficient_qty else 1,
            -c.freshest_verified_at.timestamp(),
            c.eta_minutes if c.eta_minutes is not None else 99999,
            c.distance_km,
            c.blood_bank.name,
        )
    )
    return candidates


def _create_tier_alerts(emergency_request: EmergencyRequest, tier_policy: SearchPolicy, candidates: List[CandidateBank]) -> int:
    created_count = 0
    now = timezone.now()
    expires_at = now + timedelta(minutes=tier_policy.response_window_minutes)

    for cand in candidates:
        # Duplicate suppression: at most one active alert per request/facility/version
        existing_active = Alert.objects.filter(
            emergency_request=emergency_request,
            target_institution=cand.blood_bank,
            request_version=emergency_request.version,
            is_active=True,
        ).exists()
        if existing_active:
            continue

        idempotency_key = f"alert:{emergency_request.id}:{cand.blood_bank.id}:t{tier_policy.tier}:v{emergency_request.version}"
        if Alert.objects.filter(idempotency_key=idempotency_key).exists():
            continue

        payload = build_privacy_minimized_bank_payload(
            emergency_request,
            eta_minutes=cand.eta_minutes,
            eta_source=cand.eta_source,
            is_fallback=cand.is_straight_line_fallback,
        )
        alert = Alert.objects.create(
            emergency_request=emergency_request,
            target_institution=cand.blood_bank,
            target_role="BLOOD_BANK_OPERATOR",
            tier=tier_policy.tier,
            request_version=emergency_request.version,
            channel="IN_APP",
            state=Alert.State.CREATED,
            title=f"{emergency_request.urgency}: {emergency_request.quantity_requested} {emergency_request.unit} {emergency_request.blood_group} {emergency_request.component}",
            summary_payload=payload,
            eta_minutes=cand.eta_minutes,
            eta_source=cand.eta_source,
            distance_km=cand.distance_km,
            is_straight_line_fallback=cand.is_straight_line_fallback,
            idempotency_key=idempotency_key,
            expires_at=expires_at,
        )
        create_and_send_alert_notification(alert)
        created_count += 1

    return created_count


@transaction.atomic
def start_progressive_matching(emergency_request: EmergencyRequest, actor=None) -> dict:
    """
    Initiate deterministic matching for a VERIFIED EmergencyRequest.
    Supports urgent/short-deadline parallel wider search (FR-045, T06).
    """
    if emergency_request.status not in {
        EmergencyRequest.Status.VERIFIED,
        EmergencyRequest.Status.SEARCHING,
        EmergencyRequest.Status.PARTIALLY_FULFILLED,
    }:
        raise DomainError("Matching can only run for clinically VERIFIED requests.", code="request_not_verified")

    if emergency_request.remaining_quantity <= 0:
        return {"alerts_created": 0, "tier": emergency_request.current_tier, "escalated": False}

    # Verify compatibility rules exist before proceeding
    get_active_compatibility_rules()

    policies = list(SearchPolicy.objects.filter(is_active=True).order_by("tier"))
    if not policies:
        raise DomainError("No active SearchPolicy tiers configured.", code="search_policy_missing")

    # Determine if deadline is shorter than normal tier sequence (T06 / FR-045)
    now = timezone.now()
    minutes_until_deadline = None
    if emergency_request.required_by:
        minutes_until_deadline = (emergency_request.required_by - now).total_seconds() / 60.0

    tier1 = policies[0]
    parallel_wider = (
        emergency_request.urgency == EmergencyRequest.Urgency.CRITICAL
        or (minutes_until_deadline is not None and minutes_until_deadline <= tier1.urgent_deadline_threshold_minutes)
    )

    tiers_to_run = [p for p in policies if p.tier in (1, 2)] if (parallel_wider and len(policies) > 1) else [tier1]
    total_alerts = 0
    highest_tier = emergency_request.current_tier

    for policy in tiers_to_run:
        scope = "CITY" if policy.tier <= 2 else "REGIONAL"
        cands = find_matching_candidates(
            emergency_request,
            max_eta_minutes=policy.max_eta_minutes if policy.tier == 1 else None,
            region_scope=scope if policy.tier > 1 else None,
        )
        total_alerts += _create_tier_alerts(emergency_request, policy, cands)
        highest_tier = max(highest_tier, policy.tier)

    emergency_request.status = EmergencyRequest.Status.SEARCHING
    emergency_request.current_tier = highest_tier
    if parallel_wider and total_alerts == 0:
        emergency_request.shortage_escalated = True
    emergency_request.save(update_fields=["status", "current_tier", "shortage_escalated", "updated_at"])

    if parallel_wider:
        escalate_shortage_to_coordinator(
            emergency_request,
            reason="Parallel wider search triggered due to critical urgency or tight deadline.",
            actor=actor,
        )

    log_audit_event(
        actor=actor,
        institution=emergency_request.hospital,
        action="MATCHING_EXECUTED",
        object_type="EmergencyRequest",
        object_id=emergency_request.id,
        metadata={
            "request_code": emergency_request.request_code,
            "tier": highest_tier,
            "parallel_wider": parallel_wider,
            "alerts_created": total_alerts,
        },
    )
    return {"alerts_created": total_alerts, "tier": highest_tier, "parallel_wider": parallel_wider}


@transaction.atomic
def expand_search_tier(emergency_request: EmergencyRequest, actor=None, reason: str = "Response window expired or insufficient quantity") -> dict:
    """Expand search to the next tier or escalate to Tier 4 hospital coordinator."""
    if emergency_request.is_terminal or emergency_request.remaining_quantity <= 0:
        return {"expanded": False, "tier": emergency_request.current_tier, "alerts_created": 0}

    next_tier = emergency_request.current_tier + 1
    policy = SearchPolicy.objects.filter(is_active=True, tier=next_tier).order_by("-created_at").first()
    if not policy or next_tier >= 4:
        escalate_shortage_to_coordinator(emergency_request, reason=reason, actor=actor)
        return {"expanded": True, "tier": 4, "escalated": True, "alerts_created": 0}

    scope = "REGIONAL" if next_tier >= 3 else "CITY"
    cands = find_matching_candidates(emergency_request, region_scope=scope)
    created = _create_tier_alerts(emergency_request, policy, cands)
    emergency_request.current_tier = next_tier
    emergency_request.save(update_fields=["current_tier", "updated_at"])

    log_audit_event(
        actor=actor,
        institution=emergency_request.hospital,
        action="MATCHING_TIER_EXPANDED",
        object_type="EmergencyRequest",
        object_id=emergency_request.id,
        reason=reason,
        metadata={"new_tier": next_tier, "alerts_created": created},
    )
    return {"expanded": True, "tier": next_tier, "escalated": False, "alerts_created": created}


def escalate_shortage_to_coordinator(emergency_request: EmergencyRequest, reason: str, actor=None) -> Optional[Alert]:
    """Tier 4 escalation to authorised hospital coordination staff (FR-047)."""
    if not emergency_request.hospital:
        return None
    emergency_request.shortage_escalated = True
    emergency_request.save(update_fields=["shortage_escalated", "updated_at"])

    idem_key = f"escalation:{emergency_request.id}:v{emergency_request.version}"
    existing = Alert.objects.filter(idempotency_key=idem_key).first()
    if existing:
        return existing

    alert = Alert.objects.create(
        emergency_request=emergency_request,
        target_institution=emergency_request.hospital,
        target_role="HOSPITAL_COORDINATOR",
        tier=4,
        request_version=emergency_request.version,
        channel="IN_APP",
        state=Alert.State.CREATED,
        title=f"SHORTAGE ESCALATION: {emergency_request.request_code} ({emergency_request.remaining_quantity} {emergency_request.unit} remaining)",
        summary_payload=build_privacy_minimized_bank_payload(emergency_request),
        idempotency_key=idem_key,
    )
    create_and_send_alert_notification(alert)
    log_audit_event(
        actor=actor,
        institution=emergency_request.hospital,
        action="SHORTAGE_ESCALATED",
        object_type="EmergencyRequest",
        object_id=emergency_request.id,
        reason=reason,
    )
    return alert
