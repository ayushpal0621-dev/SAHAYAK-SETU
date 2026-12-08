from django.contrib.auth import authenticate, login, logout
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.models import Membership
from accounts.permissions import get_active_membership
from audit.services import log_audit_event


class LoginAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        if not username or not password:
            return Response(
                {"code": "validation_error", "message": "Username and password are required.", "field_errors": {}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = authenticate(request, username=username, password=password)
        if not user:
            log_audit_event(
                action="LOGIN_FAILED",
                object_type="User",
                object_id=username,
                metadata={"username": username},
                is_security_event=True,
            )
            return Response(
                {"code": "invalid_credentials", "message": "Invalid username or password.", "field_errors": {}},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not user.is_active or user.is_suspended:
            return Response(
                {"code": "account_suspended", "message": "Your account is inactive or suspended.", "field_errors": {}},
                status=status.HTTP_403_FORBIDDEN,
            )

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
        return Response(_build_me_payload(user, primary))


class LogoutAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        log_audit_event(actor=request.user, action="USER_LOGGED_OUT", object_type="User", object_id=request.user.id)
        logout(request)
        return Response({"status": "logged_out"})


class MeAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        active = get_active_membership(request)
        return Response(_build_me_payload(request.user, active))


class SwitchRoleAPIView(APIView):
    """Switch active role strictly among the user's own ACTIVE Membership records."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        membership_id = request.data.get("membership_id")
        membership = request.user.active_memberships().filter(id=membership_id).first()
        if not membership:
            return Response(
                {"code": "forbidden_role", "message": "You do not hold that active role.", "field_errors": {}},
                status=status.HTTP_403_FORBIDDEN,
            )
        request.session["active_membership_id"] = str(membership.id)
        return Response(_build_me_payload(request.user, membership))


def _build_me_payload(user, active_membership: Membership | None) -> dict:
    memberships = [
        {
            "id": str(m.id),
            "role": m.role,
            "role_display": m.get_role_display(),
            "portal_type": m.portal_type,
            "institution_id": str(m.institution_id) if m.institution_id else None,
            "institution_name": m.institution.name if m.institution else "Platform Administration",
            "institution_verified": m.institution.is_verified if m.institution else True,
        }
        for m in user.active_memberships()
    ]
    return {
        "user": {
            "id": str(user.id),
            "username": user.username,
            "full_name": user.full_name,
            "email": user.email,
            "is_synthetic": user.is_synthetic,
        },
        "active_membership": {
            "id": str(active_membership.id),
            "role": active_membership.role,
            "portal_type": active_membership.portal_type,
            "institution_id": str(active_membership.institution_id) if active_membership.institution_id else None,
            "institution_name": active_membership.institution.name if active_membership.institution else "Platform Administration",
            "institution_verified": active_membership.institution.is_verified if active_membership.institution else True,
        } if active_membership else None,
        "memberships": memberships,
    }
