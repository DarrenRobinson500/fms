"""The event log (FMS spec 14.1: every state transition of missions, robots, reservations, maps and safety
interlocks): one timeline read from the records the FMS already keeps, newest first. Nothing is copied into a
table of its own: each record stays in one place (engineering principle: one source of truth).

- mission: each status change (mission_status_log)
- robot: online, offline, errors, maintenance, refused messages, and the state snapshots in which something
  operators care about changed: safety (emergency stop, protective field), the lamp, charging, pause, mode
- traffic: exclusive locks granted and released, deadlocks found and resolved
- map: changes robots raised and how they were decided, map versions published
- audit: what people and the FMS did (core_audit_log): for those who work everywhere only, since most of it
  belongs to no one floor (scope: a record with no floor is only for those who work everywhere)

Raw telemetry (the 10-second snapshots in which nothing above changed) is left out."""
from datetime import datetime
from functools import reduce
from operator import or_

from django.db.models import Q

from apps.core.models import AuditLog
from apps.map.models import MapChange, MapVersion
from apps.mission.models import StatusLog
from apps.robot.models import Robot, RobotEvent
from apps.traffic.models import Deadlock, TrafficLock

SOURCES = ('mission', 'robot', 'traffic', 'map', 'audit')
WORTH_LOGGING = ('e_stop', 'field_violation', 'lamp_on', 'charging', 'paused', 'operating_mode', 'connection')
MAX_LIMIT = 500


def _entry(at, source, kind, summary, floor=None, robot=None, mission=None, detail=None):
    return {'at': at, 'source': source, 'kind': kind, 'summary': summary, 'floor': floor, 'robot': robot,
            'mission': mission, 'detail': detail or {}}


def read(floors=None, sources=SOURCES, robot=None, mission=None, before=None, limit=200):
    """Entries newest first, at most limit, all before `before` (a datetime) if given. floors: None for every
    floor (and the audit log), else the floor ids to show. Returns (entries, cursor for the next page or None)."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    readers = {'mission': _missions, 'robot': _robots, 'traffic': _traffic, 'map': _maps, 'audit': _audit}
    entries = []
    for source in sources:
        if source == 'audit' and (floors is not None or robot or mission):
            continue
        if mission and source != 'mission':
            continue
        if robot and source not in ('robot', 'traffic', 'mission'):
            continue
        entries.extend(readers[source](floors, robot, mission, before, limit))
    entries.sort(key=lambda e: e['at'], reverse=True)
    page = entries[:limit]
    return page, (page[-1]['at'] if len(entries) > limit else None)


def _window(qs, field, before, limit):
    if before is not None:
        qs = qs.filter(**{f'{field}__lt': before})
    return qs.order_by(f'-{field}', '-id')[:limit]


def _missions(floors, robot, mission, before, limit):
    qs = StatusLog.objects.select_related('mission', 'robot', 'by')
    if floors is not None:
        qs = qs.filter(mission__floor_id__in=floors)
    if robot:
        qs = qs.filter(Q(robot_id=robot) | Q(mission__robot_id=robot))
    if mission:
        qs = qs.filter(mission_id=mission)
    out = []
    for log in _window(qs, 'at', before, limit):
        m = log.mission
        who = log.by.email if log.by else None
        summary = f'{m.get_kind_display()} mission {m.pk}: {log.from_status or "new"} to {log.to_status}'
        out.append(_entry(log.at, 'mission', log.to_status, summary, m.floor_id,
                          log.robot.name if log.robot else None, m.pk,
                          {'from': log.from_status, 'to': log.to_status, 'reason': log.reason, 'by': who}))
    return out


def _robots(floors, robot, mission, before, limit):
    qs = RobotEvent.objects.select_related('robot', 'robot__current_map_version')
    worth = reduce(or_, (Q(payload__changed__contains=[f]) for f in WORTH_LOGGING))
    qs = qs.filter(~Q(kind=RobotEvent.Kind.STATE) | worth)
    if floors is not None:
        qs = qs.filter(robot__current_map_version__floor_id__in=floors)
    if robot:
        qs = qs.filter(robot_id=robot)
    out = []
    for e in _window(qs, 'at', before, limit):
        r = e.robot
        floor = r.current_map_version.floor_id if r.current_map_version else None
        out.append(_entry(e.at, 'robot', e.kind, f'{r.name}: {_robot_summary(e)}', floor, r.name, None, e.payload))
    return out


def _robot_summary(e):
    p = e.payload or {}
    if e.kind == RobotEvent.Kind.STATE:
        parts = []
        for field in p.get('changed') or []:
            if field not in WORTH_LOGGING:
                continue
            value = p.get(field)
            parts.append({'e_stop': f'emergency stop {value}', 'field_violation': 'protective field '
                          + ('broken' if value else 'clear'), 'lamp_on': 'lamp ' + ('on' if value else 'off'),
                          'charging': 'charging' if value else 'stopped charging',
                          'paused': 'paused' if value else 'resumed', 'operating_mode': f'mode {value}',
                          'connection': f'connection {value}'}[field])
        return ', '.join(parts)
    if e.kind == RobotEvent.Kind.ERROR:
        return 'error ' + ', '.join(f'{x.get("type")} ({x.get("level")})' for x in p.get('errors') or [])
    if e.kind == RobotEvent.Kind.STATUS:
        return f'status {p.get("status")}' + (f': {p["reason"]}' if p.get('reason') else '')
    if e.kind == RobotEvent.Kind.OFFLINE:
        return f'went offline ({p.get("reason", "")})'
    return e.get_kind_display().lower()


def _traffic(floors, robot, mission, before, limit):
    locks = TrafficLock.objects.select_related('robot', 'map_version')
    deadlocks = Deadlock.objects.select_related('victim', 'map_version')
    if floors is not None:
        locks = locks.filter(map_version__floor_id__in=floors)
        deadlocks = deadlocks.filter(map_version__floor_id__in=floors)
    if robot:
        name = Robot.objects.filter(pk=robot).values_list('serial', flat=True).first()
        locks = locks.filter(robot_id=robot)
        deadlocks = deadlocks.filter(robots__contains=[name]) if name else deadlocks.none()
    out = []
    for x in _window(locks, 'granted_at', before, limit):
        out.append(_entry(x.granted_at, 'traffic', 'lock_granted',
                          f'{x.robot.name} took {x.resource}' + (f' after {x.waited_s:.0f} s' if x.waited_s >= 1 else ''),
                          x.map_version.floor_id, x.robot.name, None, {'resource': x.resource, 'waited_s': x.waited_s}))
    for x in _window(locks.filter(released_at__isnull=False), 'released_at', before, limit):
        out.append(_entry(x.released_at, 'traffic', 'lock_released', f'{x.robot.name} released {x.resource}',
                          x.map_version.floor_id, x.robot.name, None, {'resource': x.resource}))
    for d in _window(deadlocks, 'detected_at', before, limit):
        out.append(_entry(d.detected_at, 'traffic', 'deadlock', f'Deadlock among {", ".join(d.robots)}',
                          d.map_version.floor_id, None, None, {'robots': d.robots}))
    for d in _window(deadlocks.filter(resolved_at__isnull=False), 'resolved_at', before, limit):
        how = d.get_action_display().lower()
        out.append(_entry(d.resolved_at, 'traffic', 'deadlock_resolved',
                          f'Deadlock resolved: {how}' + (f' ({d.victim.name})' if d.victim else ''),
                          d.map_version.floor_id, d.victim.name if d.victim else None, None, d.detail))
    return out


def _maps(floors, robot, mission, before, limit):
    changes = MapChange.objects.all()
    versions = MapVersion.objects.filter(published_at__isnull=False)
    if floors is not None:
        changes = changes.filter(floor_id__in=floors)
        versions = versions.filter(floor_id__in=floors)
    out = []
    for c in _window(changes, 'first_seen', before, limit):
        out.append(_entry(c.first_seen, 'map', 'change_raised',
                          f'{c.get_kind_display()} seen at ({c.x_m:.1f}, {c.y_m:.1f}) m', c.floor_id, None, None,
                          {'change': c.pk, 'robots': c.robots}))
    for c in _window(changes.filter(decided_at__isnull=False), 'decided_at', before, limit):
        out.append(_entry(c.decided_at, 'map', f'change_{c.status}', f'Map change {c.pk} {c.get_status_display().lower()}',
                          c.floor_id, None, None, {'change': c.pk, 'reason': c.reason}))
    for v in _window(versions, 'published_at', before, limit):
        out.append(_entry(v.published_at, 'map', 'published', f'Map version {v.number} published', v.floor_id,
                          None, None, {'version': v.number, 'reason': v.reason}))
    return out


def _audit(floors, robot, mission, before, limit):
    out = []
    for a in _window(AuditLog.objects.select_related('user'), 'at', before, limit):
        who = a.user.email if a.user else 'the FMS'
        out.append(_entry(a.at, 'audit', a.action, f'{who}: {a.action} {a.object_repr or a.object_type}', None,
                          None, None, {'object_type': a.object_type, 'object_id': a.object_id, 'reason': a.reason}))
    return out


def parse_time(value):
    """An ISO 8601 cursor from the query string, or None."""
    if not value:
        return None
    return datetime.fromisoformat(value.replace('Z', '+00:00'))
