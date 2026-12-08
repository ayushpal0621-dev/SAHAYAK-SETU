from django.utils import timezone
from django.db import transaction
from institutions.models import Institution
from audit.services import log_audit_event
from core.exceptions import DomainError


@transaction.atomic
def update_institution_verification(
    *,
    institution: Institution,
    new_status: str,
    reason: str,
    actor,
) -> Institution:
    """Approve, reject, or suspend an institution with mandatory reason and audit event."""
    if not reason or not reason.strip():
        raise DomainError("A verification decision reason is required.", code="reason_required")
    if new_status not in Institution.VerificationStatus.values:
        raise DomainError("Invalid verification status.", code="invalid_status")

    old_status = institution.verification_status
    institution.verification_status = new_status
    institution.verification_reason = reason.strip()
    institution.verified_by = actor
    institution.verified_at = timezone.now()
    if new_status == Institution.VerificationStatus.SUSPENDED:
        institution.is_active = False
    elif new_status == Institution.VerificationStatus.VERIFIED:
        institution.is_active = True
    institution.save()

    log_audit_event(
        actor=actor,
        actor_role="SYSTEM_ADMIN",
        institution=institution,
        action=f"INSTITUTION_{new_status}",
        object_type="Institution",
        object_id=institution.id,
        reason=reason.strip(),
        metadata={"old_status": old_status, "new_status": new_status},
        is_security_event=True,
    )
    return institution
