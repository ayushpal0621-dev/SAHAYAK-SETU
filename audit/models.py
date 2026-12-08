import uuid
from django.conf import settings
from django.db import models


class AuditEvent(models.Model):
    """Immutable audit log entry. Never store full medical report contents or secrets."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    actor_role = models.CharField(max_length=64, blank=True, default="")
    institution = models.ForeignKey(
        "institutions.Institution",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    action = models.CharField(max_length=120, db_index=True)
    object_type = models.CharField(max_length=80, db_index=True)
    object_id = models.CharField(max_length=120, db_index=True)
    reason = models.TextField(blank=True, default="")
    request_id = models.CharField(max_length=120, blank=True, default="", db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    is_security_event = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["object_type", "object_id"]),
            models.Index(fields=["institution", "created_at"]),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("AuditEvent records are immutable and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("AuditEvent records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.created_at.isoformat()} | {self.action} | {self.object_type}:{self.object_id}"
