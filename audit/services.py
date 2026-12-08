from typing import Any, Optional
from audit.models import AuditEvent
from core.middleware import get_current_request_id

FORBIDDEN_METADATA_KEYS = {"report_text", "raw_text", "password", "token", "secret", "patient_name", "phone"}


def _sanitize_metadata(metadata: Optional[dict[str, Any]]) -> dict[str, Any]:
    if not metadata:
        return {}
    clean = {}
    for k, v in metadata.items():
        if str(k).lower() in FORBIDDEN_METADATA_KEYS:
            clean[k] = "[REDACTED]"
        else:
            clean[k] = v
    return clean


def log_audit_event(
    *,
    action: str,
    object_type: str,
    object_id: Any,
    actor=None,
    actor_role: str = "",
    institution=None,
    reason: str = "",
    request_id: str = "",
    metadata: Optional[dict[str, Any]] = None,
    is_security_event: bool = False,
) -> AuditEvent:
    """Create an immutable AuditEvent with sanitized metadata."""
    return AuditEvent.objects.create(
        actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
        actor_role=actor_role or "",
        institution=institution,
        action=action,
        object_type=object_type,
        object_id=str(object_id),
        reason=reason or "",
        request_id=request_id or get_current_request_id(),
        metadata=_sanitize_metadata(metadata),
        is_security_event=is_security_event,
    )
