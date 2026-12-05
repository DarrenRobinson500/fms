"""Writing robot_event rows, and the robot registry the services look robots up in."""
from django.utils import timezone

from .models import Robot, RobotEvent
from .live import robot_key


# A change in any of these is worth a snapshot in robot_event.
SIGNIFICANT = ('operating_mode', 'driving', 'paused', 'charging', 'e_stop', 'field_violation', 'errors',
               'order_id', 'last_node_id', 'position_initialized', 'map_id', 'connection', 'lamp_on')


def after_state(previous, current, last_snapshot_at, now, every_s):
    """What a state message from a robot writes to robot_event, as [(kind, payload)]: an ERROR event for errors
    it has not reported before, and a STATE snapshot on any significant change or once every every_s seconds
    (build spec section 5). previous and current are its live state before and after the message. The bridge
    writes these; the in-process test harness writes the same, so the KPIs (apps.telemetry) read the same records."""
    out = []
    new_errors = [e for e in current['errors'] if e not in (previous.get('errors') or [])]
    if new_errors:
        out.append((RobotEvent.Kind.ERROR, {'errors': new_errors}))
    changed = [f for f in SIGNIFICANT if previous.get(f) != current.get(f)]
    if changed or now - last_snapshot_at >= every_s:
        snapshot = {k: v for k, v in current.items() if k != 'received_at'}
        snapshot['changed'] = changed if previous else []
        out.append((RobotEvent.Kind.STATE, snapshot))
    return out


def record(robot_id, kind, payload=None, at=None):
    return RobotEvent.objects.create(robot_id=robot_id, kind=kind, payload=payload or {}, at=at or timezone.now())


def registry():
    """{key: {'id', 'name', 'status'}} for every registered robot."""
    return {robot_key(r.manufacturer, r.serial): {'id': r.pk, 'name': r.name, 'status': r.status}
            for r in Robot.objects.all()}
