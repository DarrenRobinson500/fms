from django.contrib import admin

from .models import Mission, StatusLog


class ReadOnly(admin.ModelAdmin):
    """Read-only: changes go through the API, which audits them."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Mission)
class MissionAdmin(ReadOnly):
    list_display = ['id', 'kind', 'priority', 'status', 'source', 'destination', 'robot', 'requested_at']
    list_filter = ['status', 'kind', 'priority']


@admin.register(StatusLog)
class StatusLogAdmin(ReadOnly):
    list_display = ['mission', 'from_status', 'to_status', 'at', 'robot', 'reason']
