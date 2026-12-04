from django.contrib import admin

from apps.core.admin import ReadOnlyAdmin

from .models import RobotModel


@admin.register(RobotModel)
class RobotModelAdmin(ReadOnlyAdmin):
    list_display = ['name', 'footprint_width_m', 'min_run_width_m', 'max_speed_mps', 'payload_kg']
