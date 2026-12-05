"""Daily KPIs per floor (FMS spec 14.2), worked out from the FMS's own records.

A day is the site's calendar day (Australia/Sydney for most sites), midnight to midnight local time. Every KPI
is computed again from the append-only records whenever asked (compute()), so it can be checked and recomputed;
store() keeps one row per (day, floor, KPI) in telemetry_kpi_daily, which feeds Snowflake.

Where each comes from:

- Transport: a mission is delivered when its status log says delivered; the time to deliver runs from when it
  was asked for (requested_at). On time means delivered by its latest delivery time; missions without one are
  not counted either way. Failed: of the missions that ended that day after a robot had them, the share that
  failed or were cancelled.
- UV: completed when the status log says completed; time per room runs from arriving at the area to completed.
- Fleet: from robot_event, as the bridge writes it (a state snapshot on every significant change and every
  10 s, online and offline, status changes). A robot counts for a floor while its own position is on one of
  the floor's maps. Its time in service runs from its first report of the day (or midnight, if it was online
  then) to its last (or midnight, if it was still reporting). Available: online, active (not in maintenance)
  and with no FATAL error. Distance: the straight lines between its reported positions, which are taken at
  least at every node it reaches, so they follow the route graph. Faults: FATAL errors that began that day;
  time to recover runs to the first report without one. Utilisation: time with a mission other than charging
  (assigned to ended) over time available.
- Map: changes robots raised as hazards, changes approved, proposals waiting for a person; staleness (how long
  since each edge was seen, FMS-MCH-05) only when the day has just ended, since only the latest sighting of
  each edge is kept.
- Traffic: waits for exclusive locks (traffic_lock), deadlocks resolved, and the resources waited for longest.
- Operator interventions: what people did to missions, robots and the fleet that day (the audit log).

Nothing here branches on whether a robot is virtual (build spec rule 9)."""
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog
from apps.fleet.models import FleetCommand
from apps.map.models import MapChange, MapCurrent, MapEdgeSeen, MapVersion
from apps.mission.models import Mission, Status, StatusLog
from apps.robot.models import Robot, RobotEvent
from apps.traffic.models import Deadlock, TrafficLock

from .models import KpiDaily


@dataclass(frozen=True)
class Kpi:
    area: str
    label: str
    unit: str            # '%', 's', 'min', 'h', 'km', 'count', 'per h', 'per 100 km', 'per day'
    snapshot: bool = False   # true: measured as the day ends, not worked out from the records (kept on recompute)


KPIS = {
    'transport_delivered': Kpi('Transport', 'Deliveries', 'count'),
    'transport_on_time_pct': Kpi('Transport', 'On-time delivery', '%'),
    'transport_delivery_median_s': Kpi('Transport', 'Request to delivery, median', 's'),
    'transport_delivery_p95_s': Kpi('Transport', 'Request to delivery, 95th percentile', 's'),
    'transport_per_robot_hour': Kpi('Transport', 'Deliveries per robot-hour', 'per h'),
    'transport_failed_pct': Kpi('Transport', 'Failed or cancelled after assignment', '%'),
    'uv_completed': Kpi('UV', 'Rooms completed', 'count'),
    'uv_time_per_room_s': Kpi('UV', 'Mean time per room', 's'),
    'uv_irradiation_min': Kpi('UV', 'Lamp-on time', 'min'),
    'uv_failed_pct': Kpi('UV', 'Failed or cancelled after assignment', '%'),
    'fleet_robot_hours': Kpi('Fleet', 'Robot-hours in service', 'h'),
    'fleet_availability_pct': Kpi('Fleet', 'Availability', '%'),
    'fleet_utilisation_pct': Kpi('Fleet', 'Utilisation', '%'),
    'fleet_charging_pct': Kpi('Fleet', 'Charging time', '%'),
    'fleet_distance_km': Kpi('Fleet', 'Distance driven', 'km'),
    'fleet_faults': Kpi('Fleet', 'Faults', 'count'),
    'fleet_faults_per_100km': Kpi('Fleet', 'Faults per 100 km', 'per 100 km'),
    'fleet_recover_mean_s': Kpi('Fleet', 'Mean time to recover', 's'),
    'operator_interventions': Kpi('Fleet', 'Operator interventions', 'per day'),
    'map_hazards_raised': Kpi('Map', 'Hazards raised', 'count'),
    'map_changes_approved': Kpi('Map', 'Changes approved', 'count'),
    'map_proposals_open': Kpi('Map', 'Proposals waiting', 'count', snapshot=True),
    'map_staleness_max': Kpi('Map', 'Staleness, worst edge', '%', snapshot=True),
    'map_staleness_median': Kpi('Map', 'Staleness, median edge', '%', snapshot=True),
    'traffic_lock_wait_s': Kpi('Traffic', 'Time waiting for locks', 's'),
    'traffic_lock_wait_mean_s': Kpi('Traffic', 'Mean wait for a lock', 's'),
    'traffic_deadlocks_resolved': Kpi('Traffic', 'Deadlocks resolved', 'count'),
}

FAILED_OR_CANCELLED = (Status.FAILED, Status.CANCELLED)
UV_KINDS = (Mission.Kind.UV_SURFACE, Mission.Kind.UV_AIR)
MAP_FLOOR = re.compile(r'^floor(\d+)-v\d+$')   # MapVersion.vda_map_id
INTERVENTIONS = {'mission.mission': ('cancel', 'update'), 'robot.robot': ('update', 'release_reservations'),
                 'fleet.fleetcommand': ('fleet_stop', 'fleet_resume')}


def day_window(floor, day):
    """(start, end) of the site's calendar day, as aware datetimes; 23 or 25 hours long when the clocks change."""
    # In UTC: Python subtracts two times in the same zone by the wall clock, which hides the hour gained or lost.
    tz = ZoneInfo(floor.site.time_zone)
    return (datetime.combine(day, time.min, tz).astimezone(dt_timezone.utc),
            datetime.combine(day + timedelta(days=1), time.min, tz).astimezone(dt_timezone.utc))


def percentile(values, q):
    """The nearest-rank percentile (q from 0 to 100): a value that occurred, never one between two."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def _pct(part, whole):
    return round(100 * part / whole, 2) if whole else None


def _round(value, places=1):
    return None if value is None else round(value, places)


def compute(floor, day, now=None):
    """{name: (value, detail)} for every KPI in KPIS on that floor and day. Snapshot KPIs are measured only when
    the day has just ended (within a day of its end); otherwise they are left out."""
    start, end = day_window(floor, day)
    now = now or timezone.now()
    fleet = _fleet(floor, start, end)
    out = {}
    out.update(_transport(floor, start, end, fleet['service_s']))
    out.update(_uv(floor, start, end))
    out.update(fleet['kpis'])
    out['operator_interventions'] = _interventions(floor, start, end)
    out.update(_map(floor, start, end, now))
    out.update(_traffic(floor, start, end))
    return out


def store(floor, day, now=None):
    """Works out the day's KPIs and replaces the stored ones. A snapshot KPI not measured this time (an older day
    recomputed) keeps the value taken when that day ended. Returns the rows."""
    now = now or timezone.now()
    values = compute(floor, day, now)
    with transaction.atomic():
        keep = {name for name, kpi in KPIS.items() if kpi.snapshot and name not in values}
        KpiDaily.objects.filter(floor=floor, date=day).exclude(name__in=keep).delete()
        KpiDaily.objects.bulk_create([KpiDaily(date=day, floor=floor, name=name, value=value, detail=detail,
                                               computed_at=now) for name, (value, detail) in values.items()])
    return list(KpiDaily.objects.filter(floor=floor, date=day))


# Transport and UV.

def _first_log(floor, kinds, to_status, start, end):
    """{mission: time} for missions of these kinds whose status log first reached to_status within the window."""
    first = {}
    for log in (StatusLog.objects.filter(mission__floor=floor, mission__kind__in=kinds, to_status=to_status)
                .select_related('mission').order_by('at', 'id')):
        first.setdefault(log.mission, log.at)
    return {m: at for m, at in first.items() if start <= at < end}


def _failed_share(floor, kinds, start, end):
    ended = list(Mission.objects.filter(floor=floor, kind__in=kinds, ended_at__gte=start, ended_at__lt=end,
                                        assigned_at__isnull=False).values_list('status', flat=True))
    failed = sum(1 for s in ended if s in FAILED_OR_CANCELLED)
    return _pct(failed, len(ended)), {'ended': len(ended), 'failed_or_cancelled': failed}


def _transport(floor, start, end, service_s):
    delivered = _first_log(floor, [Mission.Kind.TRANSPORT], Status.DELIVERED, start, end)
    seconds = [(at - m.requested_at).total_seconds() for m, at in delivered.items()]
    timed = [(m, at) for m, at in delivered.items() if m.latest_delivery]
    on_time = sum(1 for m, at in timed if at <= m.latest_delivery)
    failed_pct, failed_detail = _failed_share(floor, [Mission.Kind.TRANSPORT], start, end)
    hours = service_s / 3600
    return {
        'transport_delivered': (len(delivered), {}),
        'transport_on_time_pct': (_pct(on_time, len(timed)), {'with_deadline': len(timed), 'on_time': on_time}),
        'transport_delivery_median_s': (_round(percentile(seconds, 50)), {'deliveries': len(seconds)}),
        'transport_delivery_p95_s': (_round(percentile(seconds, 95)), {'deliveries': len(seconds)}),
        'transport_per_robot_hour': (round(len(delivered) / hours, 3) if hours else None,
                                     {'robot_hours': round(hours, 3)}),
        'transport_failed_pct': (failed_pct, failed_detail),
    }


def _uv(floor, start, end):
    completed = _first_log(floor, UV_KINDS, Status.COMPLETED, start, end)
    arrived = {}
    for log in StatusLog.objects.filter(mission__in=list(completed), to_status=Status.AT_AREA).order_by('at'):
        arrived.setdefault(log.mission_id, log.at)
    per_room = [(at - arrived[m.pk]).total_seconds() for m, at in completed.items() if m.pk in arrived]
    failed_pct, failed_detail = _failed_share(floor, UV_KINDS, start, end)
    return {
        'uv_completed': (len(completed), {}),
        'uv_time_per_room_s': (_round(sum(per_room) / len(per_room)) if per_room else None, {'rooms': len(per_room)}),
        'uv_irradiation_min': (round(sum(m.irradiated_s for m in completed) / 60, 2), {}),
        'uv_failed_pct': (failed_pct, failed_detail),
    }


# Fleet.

def _map_floor(payload):
    match = MAP_FLOOR.match(payload.get('map_id') or '')
    return int(match.group(1)) if match else None


def _fatal(payload):
    return any(e.get('level') == 'FATAL' for e in payload.get('errors') or [])


class _Timeline:
    """One robot's day, played from its events: what it was doing between each event and the next."""

    def __init__(self, floor_id):
        self.floor_id = floor_id
        self.online = False
        self.active = True
        self.charging = False
        self.fatal = False
        self.on_floor = False
        self.position = None
        self.service_s = self.available_s = self.charging_s = self.distance_m = 0.0
        self.available = []      # [(from, to)] while available on the floor, for utilisation
        self.faults = 0
        self.fatal_since = None
        self.recover_s = []

    def account(self, a, b):
        if b <= a or not self.on_floor:
            return
        d = (b - a).total_seconds()
        self.service_s += d
        if self.online and self.active and not self.fatal:
            self.available_s += d
            self.available.append((a, b))
        if self.online and self.charging:
            self.charging_s += d

    def apply(self, event, counting=True):
        """counting: false while replaying the events before the day, to know how it started."""
        p = event.payload or {}
        if event.kind == RobotEvent.Kind.ONLINE:
            self.online = True
        elif event.kind == RobotEvent.Kind.OFFLINE:
            self.online = False
        elif event.kind == RobotEvent.Kind.STATUS:
            self.active = p.get('status') == Robot.Status.ACTIVE
        elif event.kind == RobotEvent.Kind.STATE:
            self.online = True
            self.charging = bool(p.get('charging'))
            self.on_floor = _map_floor(p) == self.floor_id
            fatal = _fatal(p)
            if counting and self.on_floor:
                if fatal and not self.fatal:
                    self.faults += 1
                    self.fatal_since = event.at
                elif self.fatal and not fatal and self.fatal_since is not None:
                    self.recover_s.append((event.at - self.fatal_since).total_seconds())
                    self.fatal_since = None
            self.fatal = fatal
            here = (p['x'], p['y']) if p.get('x') is not None and p.get('y') is not None else None
            if counting and self.on_floor and here and self.position:
                self.distance_m += math.hypot(here[0] - self.position[0], here[1] - self.position[1])
            self.position = here if self.on_floor else None


def _fleet(floor, start, end):
    in_day = defaultdict(list)
    for e in RobotEvent.objects.filter(at__gte=start, at__lt=end).order_by('at', 'id'):
        in_day[e.robot_id].append(e)
    lines = {}
    for robot_id, events in in_day.items():
        line = _Timeline(floor.pk)
        before = RobotEvent.objects.filter(robot_id=robot_id, at__lt=start)
        for kind in (RobotEvent.Kind.STATUS, RobotEvent.Kind.STATE):
            last = before.filter(kind=kind).order_by('-at', '-id').first()
            if last:
                line.apply(last, counting=False)
        last_link = before.filter(kind__in=(RobotEvent.Kind.ONLINE, RobotEvent.Kind.OFFLINE)).order_by('-at', '-id').first()
        line.online = bool(last_link and last_link.kind == RobotEvent.Kind.ONLINE)
        reporting = (RobotEvent.Kind.STATE, RobotEvent.Kind.ONLINE)
        reports = [e.at for e in events if e.kind in reporting]
        if not reports and not line.online:
            continue
        # In service from its first report of the day, or from midnight if it was already online; until its last
        # report, or midnight if it was still reporting as the day ended (a state snapshot at least every 10 s).
        begin = start if line.online else reports[0]
        grace = settings.FLEET_SNAPSHOT_EVERY_S + settings.FLEET_OFFLINE_AFTER_S
        if events[-1].kind == RobotEvent.Kind.OFFLINE:
            finish = events[-1].at
        elif reports and (end - reports[-1]).total_seconds() <= grace:
            finish = end
        else:
            finish = reports[-1] if reports else begin
        t = begin
        for e in events:
            if e.at < begin:
                line.apply(e, counting=False)
                continue
            line.account(t, min(e.at, finish))
            line.apply(e)
            t = max(t, e.at)
        line.account(t, finish)
        if line.service_s:
            lines[robot_id] = line

    service = sum(x.service_s for x in lines.values())
    available = sum(x.available_s for x in lines.values())
    busy = _busy_seconds(floor, start, end, {rid: _merge(x.available) for rid, x in lines.items()})
    km = sum(x.distance_m for x in lines.values()) / 1000
    faults = sum(x.faults for x in lines.values())
    recover = [s for x in lines.values() for s in x.recover_s]
    per_robot = {str(rid): {'service_h': round(x.service_s / 3600, 3), 'available_h': round(x.available_s / 3600, 3),
                            'distance_km': round(x.distance_m / 1000, 3), 'faults': x.faults}
                 for rid, x in sorted(lines.items())}
    return {'service_s': service, 'kpis': {
        'fleet_robot_hours': (round(service / 3600, 3), {'robots': per_robot}),
        'fleet_availability_pct': (_pct(available, service), {'available_h': round(available / 3600, 3)}),
        'fleet_utilisation_pct': (_pct(busy, available), {'busy_h': round(busy / 3600, 3)}),
        'fleet_charging_pct': (_pct(sum(x.charging_s for x in lines.values()), service), {}),
        'fleet_distance_km': (round(km, 3), {}),
        'fleet_faults': (faults, {}),
        'fleet_faults_per_100km': (round(100 * faults / km, 2) if km else None, {}),
        'fleet_recover_mean_s': (_round(sum(recover) / len(recover)) if recover else None, {'recovered': len(recover)}),
    }}


def _busy_seconds(floor, start, end, available):
    """Time robots had a mission other than charging while they were available: {robot: [(from, to)]} given."""
    busy = 0.0
    missions = (Mission.objects.filter(robot_id__in=list(available), assigned_at__lt=end)
                .exclude(kind=Mission.Kind.CHARGE).exclude(ended_at__lt=start))
    spans = defaultdict(list)
    for m in missions:
        spans[m.robot_id].append((max(m.assigned_at, start), min(m.ended_at or end, end)))
    for robot_id, windows in spans.items():
        for a, b in _merge(windows):
            for x, y in available[robot_id]:
                overlap = (min(b, y) - max(a, x)).total_seconds()
                if overlap > 0:
                    busy += overlap
    return busy


def _merge(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        elif b > a:
            out.append((a, b))
    return out


def _interventions(floor, start, end):
    rows = AuditLog.objects.filter(at__gte=start, at__lt=end, user__isnull=False)
    counts = defaultdict(int)
    for object_type, actions in INTERVENTIONS.items():
        for row in rows.filter(object_type=object_type, action__in=actions):
            if _on_floor(object_type, row.object_id, floor):
                counts[f'{object_type.split(".")[1]} {row.action}'] += 1
    return sum(counts.values()), dict(sorted(counts.items()))


def _on_floor(object_type, object_id, floor):
    if object_type == 'mission.mission':
        return Mission.objects.filter(pk=object_id, floor=floor).exists()
    if object_type == 'robot.robot':
        robot = Robot.objects.filter(pk=object_id).select_related('current_map_version').first()
        return bool(robot and robot.current_map_version and robot.current_map_version.floor_id == floor.pk)
    command = FleetCommand.objects.filter(pk=object_id).first()
    return bool(command and command.floor_id in (None, floor.pk))


# Map and traffic.

def _map(floor, start, end, now):
    changes = MapChange.objects.filter(floor=floor)
    out = {
        'map_hazards_raised': (changes.filter(klass=MapChange.Class.HAZARD, first_seen__gte=start,
                                              first_seen__lt=end).count(), {}),
        'map_changes_approved': (changes.filter(status=MapChange.Status.APPROVED, decided_at__gte=start,
                                                decided_at__lt=end).count(), {}),
    }
    if not end <= now < end + timedelta(days=1):
        return out
    out['map_proposals_open'] = (changes.filter(status=MapChange.Status.PROPOSED).count(), {})
    staleness = _staleness(floor, end)
    if staleness:
        out['map_staleness_max'] = (round(100 * max(staleness), 1), {'edges': len(staleness)})
        out['map_staleness_median'] = (round(100 * percentile(staleness, 50), 1), {'edges': len(staleness)})
    return out


def _staleness(floor, at):
    """Each edge of the floor's current map: time since it was last seen over the longest allowed (FMS-MCH-05)."""
    from apps.map.changes import FloorEdges
    current = MapCurrent.objects.filter(floor=floor).select_related('version').first()
    first = MapVersion.objects.filter(floor=floor, published_at__isnull=False).order_by('published_at').first()
    if current is None or first is None:
        return []
    seen = {(s.a, s.b): s.seen_at for s in MapEdgeSeen.objects.filter(floor=floor)}
    limit = float(settings.FLEET_MAP_MAX_UNOBSERVED_S)
    return [max(0.0, (at - (seen.get((a, b)) or first.published_at)).total_seconds()) / limit
            for (a, b), _pa, _pb, _w in FloorEdges.of(current.version).edges]


def _traffic(floor, start, end):
    locks = list(TrafficLock.objects.filter(map_version__floor=floor, granted_at__gte=start, granted_at__lt=end))
    waits = [x.waited_s for x in locks]
    by_resource = defaultdict(float)
    for x in locks:
        by_resource[x.resource] += x.waited_s
    hot = [{'resource': r, 'waited_s': round(s, 1)} for r, s in sorted(by_resource.items(), key=lambda i: -i[1])[:5]]
    resolved = Deadlock.objects.filter(map_version__floor=floor, resolved_at__gte=start, resolved_at__lt=end).count()
    return {
        'traffic_lock_wait_s': (round(sum(waits), 1), {'locks': len(locks), 'hot_spots': hot}),
        'traffic_lock_wait_mean_s': (_round(sum(waits) / len(waits)) if waits else None, {'locks': len(locks)}),
        'traffic_deadlocks_resolved': (resolved, {}),
    }
