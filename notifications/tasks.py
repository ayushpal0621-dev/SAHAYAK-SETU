from celery import shared_task
from django.utils import timezone
from notifications.models import NotificationDelivery
from notifications.services import retry_failed_delivery


@shared_task
def process_due_notification_retries() -> int:
    now = timezone.now()
    due = NotificationDelivery.objects.filter(
        state=NotificationDelivery.State.FAILED,
        next_retry_at__lte=now,
    )
    retried = 0
    for delivery in due:
        if delivery.retry_count < delivery.max_retries:
            retry_failed_delivery(delivery)
            retried += 1
    return retried
