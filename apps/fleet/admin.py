from django.contrib import admin

from apps.mission.admin import ReadOnly

from .models import Alert, FleetCommand


@admin.register(Alert)
class AlertAdmin(ReadOnly):
    list_display = ('raised_at', 'kind', 'severity', 'message', 'robot', 'cleared_at', 'acknowledged_at')
    list_filter = ('kind', 'severity')


@admin.register(FleetCommand)
class FleetCommandAdmin(ReadOnly):
    list_display = ('at', 'action', 'scope', 'floor', 'robot', 'by', 'reason')
