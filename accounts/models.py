from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.db.models import Q
from core.models import UUIDTimeStampedModel


class Role(models.TextChoices):
    HOSPITAL_ADMIN = "HOSPITAL_ADMIN", "Hospital Admin"
    CLINICIAN = "CLINICIAN", "Doctor / Authorised Clinician"
    NURSE_INTAKE = "NURSE_INTAKE", "Nurse / Intake Staff"
    HOSPITAL_COORDINATOR = "HOSPITAL_COORDINATOR", "Hospital Coordinator"
    BLOOD_BANK_OPERATOR = "BLOOD_BANK_OPERATOR", "Blood Bank Operator"
    BLOOD_BANK_SUPERVISOR = "BLOOD_BANK_SUPERVISOR", "Blood Bank Supervisor"
    EMS_DISPATCHER = "EMS_DISPATCHER", "EMS Dispatcher"
    AMBULANCE_CREW = "AMBULANCE_CREW", "Ambulance Crew"
    SYSTEM_ADMIN = "SYSTEM_ADMIN", "System Admin"
    PUBLIC_REQUESTER = "PUBLIC_REQUESTER", "Limited Public Requester"


HOSPITAL_ROLES = {
    Role.HOSPITAL_ADMIN,
    Role.CLINICIAN,
    Role.NURSE_INTAKE,
    Role.HOSPITAL_COORDINATOR,
}
BLOOD_BANK_ROLES = {
    Role.BLOOD_BANK_OPERATOR,
    Role.BLOOD_BANK_SUPERVISOR,
}
EMS_ROLES = {
    Role.EMS_DISPATCHER,
    Role.AMBULANCE_CREW,
}


class UserManager(BaseUserManager):
    def create_user(self, username: str, email: str = "", password: str = None, **extra_fields):
        if not username:
            raise ValueError("Username is required.")
        email = self.normalize_email(email) if email else f"{username}@sahayaksetu.local"
        user = self.model(username=username, email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, username: str, email: str = "", password: str = None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        return self.create_user(username=username, email=email, password=password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin, UUIDTimeStampedModel):
    """Custom platform user; roles are strictly governed by Membership records."""

    username = models.CharField(max_length=120, unique=True, db_index=True)
    email = models.EmailField(unique=True, db_index=True)
    full_name = models.CharField(max_length=255)
    phone = models.CharField(max_length=40, blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    is_staff = models.BooleanField(default=False)
    is_suspended = models.BooleanField(default=False, db_index=True)
    mfa_enabled = models.BooleanField(default=False)
    is_synthetic = models.BooleanField(default=False)

    objects = UserManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email", "full_name"]

    def active_memberships(self):
        return self.memberships.filter(status=Membership.Status.ACTIVE).select_related("institution")

    def has_role(self, roles, institution_id=None) -> bool:
        if not self.is_authenticated or not self.is_active or self.is_suspended:
            return False
        if isinstance(roles, str):
            roles = {roles}
        qs = self.memberships.filter(status=Membership.Status.ACTIVE, role__in=roles)
        if institution_id is not None:
            qs = qs.filter(institution_id=institution_id)
        return qs.exists()

    def get_primary_membership(self):
        return (
            self.active_memberships()
            .order_by("-is_default", "created_at")
            .first()
        )

    def __str__(self):
        return f"{self.full_name} ({self.username})"


class Membership(UUIDTimeStampedModel):
    """Links a User to an Institution (or platform-wide for SYSTEM_ADMIN) with a Role."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        SUSPENDED = "SUSPENDED", "Suspended"
        REVOKED = "REVOKED", "Revoked"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    institution = models.ForeignKey(
        "institutions.Institution",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    role = models.CharField(max_length=40, choices=Role.choices, db_index=True)
    permissions = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    granted_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="granted_memberships",
    )
    is_default = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "institution", "role"],
                condition=Q(status="ACTIVE"),
                name="unique_active_user_institution_role",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "status", "role"]),
        ]

    @property
    def portal_type(self) -> str:
        if self.role in HOSPITAL_ROLES:
            return "HOSPITAL"
        if self.role in BLOOD_BANK_ROLES:
            return "BLOOD_BANK"
        if self.role in EMS_ROLES:
            return "EMS"
        if self.role == Role.SYSTEM_ADMIN:
            return "ADMIN"
        return "PUBLIC"

    def __str__(self):
        inst = self.institution.name if self.institution else "Platform"
        return f"{self.user.username} -> {inst} [{self.role}] ({self.status})"
