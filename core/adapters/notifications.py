import uuid
from dataclasses import dataclass
from django.conf import settings
from core.adapters.base import BaseAdapter


@dataclass
class DeliveryReceipt:
    accepted: bool
    delivered: bool
    provider_name: str
    provider_message_id: str = ""
    error_code: str = ""
    error_message: str = ""


class SimulatedNotificationAdapter(BaseAdapter):
    """
    Local/simulated notification provider for MVP demo & testing.
    Supports explicit failure simulation without claiming false delivery.
    """

    name = "simulated_notification"
    mode = "simulated"

    def send(self, *, recipient: str, title: str, payload: dict, simulate_failure: bool = False) -> DeliveryReceipt:
        if simulate_failure:
            self.healthy = False
            self.last_error = "Simulated transient provider failure"
            return DeliveryReceipt(
                accepted=False,
                delivered=False,
                provider_name=self.name,
                error_code="PROVIDER_UNAVAILABLE",
                error_message="Simulated notification provider timeout/error.",
            )
        self.healthy = True
        self.last_error = ""
        msg_id = f"sim-{uuid.uuid4().hex[:12]}"
        return DeliveryReceipt(
            accepted=True,
            delivered=True,
            provider_name=self.name,
            provider_message_id=msg_id,
        )


def get_notification_adapter():
    return SimulatedNotificationAdapter()
