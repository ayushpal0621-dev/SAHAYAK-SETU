from celery import shared_task
from django.utils import timezone
from emergency_requests.models import EmergencyRequest
from notifications.models import Alert
from matching.services import expand_search_tier


@shared_task
def check_and_expand_timed_out_requests() -> int:
    now = timezone.now()
    searching = EmergencyRequest.objects.filter(
        status__in=[EmergencyRequest.Status.SEARCHING, EmergencyRequest.Status.PARTIALLY_FULFILLED]
    )
    expanded_count = 0
    for req in searching:
        if req.remaining_quantity <= 0:
            continue
        active_unexpired = Alert.objects.filter(
            emergency_request=req,
            tier=req.current_tier,
            is_active=True,
            expires_at__gt=now,
        ).exists()
        if not active_unexpired:
            expand_search_tier(req, reason="Tier response window expired with remaining quantity")
            expanded_count += 1
    return expanded_count
