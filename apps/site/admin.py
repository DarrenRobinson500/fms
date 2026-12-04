"""Read-only in the Django admin; changes go through the API so they are audited (see apps.core.admin)."""
from django.contrib import admin

from apps.core.admin import ReadOnlyAdmin

from .models import Floor, Site, Station


@admin.register(Site)
class SiteAdmin(ReadOnlyAdmin):
    list_display = ['name', 'time_zone']


@admin.register(Floor)
class FloorAdmin(ReadOnlyAdmin):
    list_display = ['name', 'site', 'level']
    list_filter = ['site']


@admin.register(Station)
class StationAdmin(ReadOnlyAdmin):
    list_display = ['name', 'floor', 'kind', 'x_m', 'y_m', 'is_active']
    list_filter = ['kind', 'is_active', 'floor__site']
