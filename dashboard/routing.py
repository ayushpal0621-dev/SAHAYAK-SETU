from django.urls import path
from dashboard.consumers import PortalUpdatesConsumer

websocket_urlpatterns = [
    path("ws/portal/", PortalUpdatesConsumer.as_asgi()),
]
