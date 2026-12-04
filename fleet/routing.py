"""WebSocket routes: the live map's feed (S7)."""
from django.urls import path

from apps.fleet.consumers import FleetConsumer

websocket_urlpatterns = [
    path('ws/fleet/<int:floor_id>/', FleetConsumer.as_asgi()),
]
