from rest_framework.permissions import BasePermission
from accounts.models import (
    Membership,
    Role,
    HOSPITAL_ROLES,
    BLOOD_BANK_ROLES,
    EMS_ROLES,
)


def get_active_membership(request, allowed_roles=None):
    """
    Resolve the user's active Membership server-side.
    If session has `active_membership_id`, verify it belongs to the user and is ACTIVE.
    Never trust a frontend role selector without server-side Membership verification.
    """
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.is_active or user.is_suspended:
        return None

    qs = user.active_memberships()
    if allowed_roles:
        qs = qs.filter(role__in=allowed_roles)

    selected_id = request.session.get("active_membership_id") if hasattr(request, "session") else None
    if selected_id:
        match = qs.filter(id=selected_id).first()
        if match:
            return match

    return qs.order_by("-is_default", "created_at").first()


class IsActiveAccount(BasePermission):
    message = "Your account is inactive or suspended."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and not user.is_suspended)


class HasRolePermission(BasePermission):
    """Base DRF permission checking server-side Membership roles."""
    allowed_roles: set[str] = set()
    require_verified_institution: bool = False

    def has_permission(self, request, view):
        membership = get_active_membership(request, allowed_roles=self.allowed_roles)
        if not membership:
            return False
        if self.require_verified_institution:
            if not membership.institution or not membership.institution.is_verified:
                self.message = "Your institution is not verified for operational actions."
                return False
        request.active_membership = membership
        return True


class IsHospitalStaff(HasRolePermission):
    allowed_roles = HOSPITAL_ROLES


class IsVerifiedHospitalStaff(HasRolePermission):
    allowed_roles = HOSPITAL_ROLES
    require_verified_institution = True


class IsAuthorisedClinician(HasRolePermission):
    allowed_roles = {Role.CLINICIAN}
    require_verified_institution = True


class IsBloodBankStaff(HasRolePermission):
    allowed_roles = BLOOD_BANK_ROLES


class IsVerifiedBloodBankStaff(HasRolePermission):
    allowed_roles = BLOOD_BANK_ROLES
    require_verified_institution = True


class IsEMSDispatcher(HasRolePermission):
    allowed_roles = {Role.EMS_DISPATCHER}
    require_verified_institution = True


class IsAmbulanceCrew(HasRolePermission):
    allowed_roles = {Role.AMBULANCE_CREW}
    require_verified_institution = True


class IsEMSStaff(HasRolePermission):
    allowed_roles = EMS_ROLES
    require_verified_institution = True


class IsSystemAdmin(HasRolePermission):
    allowed_roles = {Role.SYSTEM_ADMIN}
    require_verified_institution = False
