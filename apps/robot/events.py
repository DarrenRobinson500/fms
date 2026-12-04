"""Writing robot_event rows, and the robot registry the services look robots up in."""
from django.utils import timezone

from .models import Robot, RobotEvent
from .live import robot_key


def record(robot_id, kind, payload=None, at=None):
    return RobotEvent.objects.create(robot_id=robot_id, kind=kind, payload=payload or {}, at=at or timezone.now())


def registry():
    """{key: {'id', 'name', 'status'}} for every registered robot."""
    return {robot_key(r.manufacturer, r.serial): {'id': r.pk, 'name': r.name, 'status': r.status}
            for r in Robot.objects.all()}
