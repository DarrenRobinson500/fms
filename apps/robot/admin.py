from django.contrib import admin

from apps.core.admin import ReadOnlyAdmin

from .models import Robot, RobotEvent, RobotModel


@admin.register(RobotModel)
class RobotModelAdmin(ReadOnlyAdmin):
    list_display = ['name', 'footprint_width_m', 'min_run_width_m', 'max_speed_mps', 'payload_kg', 'compartments']


@admin.register(Robot)
class RobotAdmin(ReadOnlyAdmin):
    list_display = ['name', 'manufacturer', 'serial', 'model', 'status', 'is_virtual']
    list_filter = ['status', 'model']


@admin.register(RobotEvent)
class RobotEventAdmin(ReadOnlyAdmin):
    list_display = ['at', 'robot', 'kind']
    list_filter = ['kind', 'robot']
