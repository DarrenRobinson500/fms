from django.contrib import admin

from apps.mission.admin import ReadOnly

from .models import Deadlock, TrafficLock


@admin.register(TrafficLock)
class TrafficLockAdmin(ReadOnly):
    list_display = ['id', 'resource', 'robot', 'granted_at', 'released_at', 'waited_s']


@admin.register(Deadlock)
class DeadlockAdmin(ReadOnly):
    list_display = ['id', 'detected_at', 'robots', 'action', 'victim', 'resolved_at']
    list_filter = ['action']
