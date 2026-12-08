from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone
from accounts.models import User, Membership
from audit.services import log_audit_event
from core.exceptions import DomainError


def revoke_user_sessions(user: User) -> int:
    """Revoke all active Django sessions for a user (FR-004)."""
    revoked = 0
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        data = session.get_decoded()
        if str(data.get("_auth_user_id")) == str(user.id):
            session.delete()
            revoked += 1
    return revoked


@transaction.atomic
def set_user_activation(*, target_user: User, is_active: bool, is_suspended: bool, reason: str, actor: User) -> User:
    if not reason or not reason.strip():
        raise DomainError("A reason is required for account status changes.", code="reason_required")
    old_state = {"is_active": target_user.is_active, "is_suspended": target_user.is_suspended}
    target_user.is_active = is_active
    target_user.is_suspended = is_suspended
    target_user.save(update_fields=["is_active", "is_suspended", "updated_at"])

    revoked_sessions = 0
    if not is_active or is_suspended:
        revoked_sessions = revoke_user_sessions(target_user)

    log_audit_event(
        actor=actor,
        actor_role="SYSTEM_ADMIN",
        action="USER_STATUS_CHANGED",
        object_type="User",
        object_id=target_user.id,
        reason=reason.strip(),
        metadata={
            "old": old_state,
            "new": {"is_active": is_active, "is_suspended": is_suspended},
            "revoked_sessions": revoked_sessions,
        },
        is_security_event=True,
    )
    return target_user


@transaction.atomic
def assign_membership(*, user: User, institution, role: str, granted_by: User, reason: str = "") -> Membership:
    existing = Membership.objects.filter(user=user, institution=institution, role=role, status=Membership.Status.ACTIVE).first()
    if existing:
        return existing

    membership = Membership.objects.create(
        user=user,
        institution=institution,
        role=role,
        status=Membership.Status.ACTIVE,
        granted_by=granted_by,
        is_default=not user.memberships.filter(status=Membership.Status.ACTIVE).exists(),
    )
    log_audit_event(
        actor=granted_by,
        actor_role="SYSTEM_ADMIN",
        institution=institution,
        action="MEMBERSHIP_GRANTED",
        object_type="Membership",
        object_id=membership.id,
        reason=reason or "Role granted",
        metadata={"target_user": str(user.id), "role": role},
        is_security_event=True,
    )
    return membership


@transaction.atomic
def revoke_membership(*, membership: Membership, actor: User, reason: str) -> Membership:
    if not reason or not reason.strip():
        raise DomainError("A reason is required to revoke a role.", code="reason_required")
    membership.status = Membership.Status.REVOKED
    membership.save(update_fields=["status", "updated_at"])
    revoke_user_sessions(membership.user)
    log_audit_event(
        actor=actor,
        actor_role="SYSTEM_ADMIN",
        institution=membership.institution,
        action="MEMBERSHIP_REVOKED",
        object_type="Membership",
        object_id=membership.id,
        reason=reason.strip(),
        metadata={"target_user": str(membership.user_id), "role": membership.role},
        is_security_event=True,
    )
    return membership
