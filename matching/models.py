from django.conf import settings
from django.db import models
from core.models import UUIDTimeStampedModel


class CompatibilityRuleSet(UUIDTimeStampedModel):
    """
    Versioned, clinically approved blood compatibility rules.
    The system NEVER invents compatibility; if no active approved rule set exists,
    matching is blocked and requests authorised configuration.
    """

    version = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    rules_json = models.JSONField(
        help_text="Mapping of component -> recipient_blood_group -> ordered list of compatible donor blood groups."
    )
    is_approved = models.BooleanField(default=False, db_index=True)
    is_active = models.BooleanField(default=False, db_index=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_compatibility_rules",
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} v{self.version} ({'Active' if self.is_active else 'Inactive'})"


class SearchPolicy(UUIDTimeStampedModel):
    """
    Configurable progressive search tiers (not hardcoded 500m/1km or arbitrary waits).
    """

    version = models.CharField(max_length=40, db_index=True)
    name = models.CharField(max_length=120)
    tier = models.PositiveSmallIntegerField(db_index=True)
    region_scope = models.CharField(max_length=40, default="CITY")  # NEARBY, CITY, REGIONAL, ESCALATION
    max_eta_minutes = models.PositiveIntegerField(default=20)
    response_window_minutes = models.PositiveIntegerField(default=10)
    parallel_urgent_enabled = models.BooleanField(default=False)
    urgent_deadline_threshold_minutes = models.PositiveIntegerField(default=45)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["tier"]
        constraints = [
            models.UniqueConstraint(fields=["version", "tier"], name="unique_policy_version_tier"),
        ]

    def __str__(self):
        return f"{self.name} v{self.version} Tier {self.tier} (<= {self.max_eta_minutes}m)"
