from django.contrib import admin

from apps.core.admin import ReadOnlyAdmin

from .models import MapCurrent, MapVersion


@admin.register(MapVersion)
class MapVersionAdmin(ReadOnlyAdmin):
    list_display = ['floor', 'number', 'status', 'created_by', 'published_by', 'published_at']
    list_filter = ['status', 'floor']
    exclude = ['editors']


@admin.register(MapCurrent)
class MapCurrentAdmin(ReadOnlyAdmin):
    list_display = ['floor', 'version', 'since', 'set_by']
