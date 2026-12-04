"""Mission intake (FMS-TRN-01): every request is recorded; it is then validated and queued, or rejected with
a reason. The reasons, each with a code an API client can act on:

    kind_not_supported   the FMS cannot run this kind of mission yet
    station_unknown      a station does not exist
    station_inactive     a station is switched off (takes no new missions)
    station_kind         a station of this kind cannot be used for this mission (chargers, parking, swap)
    same_station         source and destination are the same
    different_floors     source and destination are on different floors (lifts come later)
    not_on_map           the floor has no published map, or a station has no node on it
    no_capable_robot     no robot in service can do it (capability, handling class, payload mass)
    unreachable          no robot that could do it can get from source to destination on the map
    uv_prohibited        the UV station is inside a UV-prohibited zone
    window_invalid       the time window is the wrong way round, or already over
    window_infeasible    a hard window cannot be met, given the queue

A rejected mission is kept, with its reason, for the record."""
import math
from dataclasses import dataclass

from django.db import transaction

from apps.core import audit, clock
from apps.map.models import MapCurrent
from apps.robot.models import Robot

from . import routing
from .models import Mission, Status, StatusLog, Task

SUPPORTED = (Mission.Kind.TRANSPORT, Mission.Kind.UV_SURFACE)
KIND_CAPABILITY = {Mission.Kind.TRANSPORT: 'transport', Mission.Kind.UV_SURFACE: 'uv_surface'}
HANDLING_CAPABILITY = {Mission.Handling.SECURE: 'secure_compartment',
                       Mission.Handling.TEMPERATURE_CONTROLLED: 'temperature_controlled',
                       Mission.Handling.HAZARDOUS: 'hazardous_goods'}
TRANSPORT_STATION_KINDS = ('pickup', 'dropoff')
UV_STATION_KINDS = ('pickup', 'dropoff', 'parking')
HANDLING_S = 5.0                 # each pick or drop, for estimates
DEFAULT_UV_DURATION_S = 300.0
MAX_UV_DURATION_S = 3600.0


class Rejected(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass
class Request:
    kind: str
    source: object = None          # Station or None
    destination: object = None
    priority: str = Mission.Priority.NORMAL
    payload_type: str = ''
    mass_kg: float = 0.0
    handling: str = Mission.Handling.STANDARD
    earliest_pickup: object = None
    latest_delivery: object = None
    window_hard: bool = False
    duration_s: float | None = None
    note: str = ''


def needed_capabilities(kind, handling):
    caps = {KIND_CAPABILITY.get(kind, kind)}
    if handling in HANDLING_CAPABILITY:
        caps.add(HANDLING_CAPABILITY[handling])
    return frozenset(caps)


def transition(mission, to, *, by=None, reason='', at=None):
    """Moves a mission to a status and logs it. Call inside a transaction."""
    StatusLog.objects.create(mission=mission, from_status=mission.status, to_status=to, at=at or clock.utcnow(),
                             by=by if getattr(by, 'is_authenticated', False) else None, robot=mission.robot,
                             reason=reason)
    mission.status = to


def submit(user, request: Request, via=Mission.Via.API, now=None):
    """Records the request, then validates and queues it or rejects it. Returns the mission. now: an aware
    datetime (the FMS clock's by default)."""
    now = now or clock.utcnow()
    with transaction.atomic():
        mission = Mission.objects.create(
            kind=request.kind, priority=request.priority, source=request.source, destination=request.destination,
            payload_type=request.payload_type, mass_kg=request.mass_kg, handling=request.handling,
            earliest_pickup=request.earliest_pickup, latest_delivery=request.latest_delivery,
            window_hard=request.window_hard, duration_s=request.duration_s, note=request.note,
            requested_by=user if getattr(user, 'is_authenticated', False) else None, requested_via=via,
            requested_at=now,
            floor=(request.destination or request.source).floor if (request.destination or request.source) else None)
        StatusLog.objects.create(mission=mission, to_status=Status.REQUESTED, at=now,
                                 by=mission.requested_by, reason=f'via {via}')
        try:
            version = validate(mission, now)
        except Rejected as exc:
            mission.rejection_code, mission.rejection = exc.code, str(exc)
            transition(mission, Status.REJECTED, reason=str(exc), at=now)
            mission.ended_at = now
            mission.save()
        else:
            if mission.kind == Mission.Kind.UV_SURFACE and mission.duration_s is None:
                mission.duration_s = DEFAULT_UV_DURATION_S
            mission.map_version = version
            transition(mission, Status.VALIDATED, at=now)
            transition(mission, Status.QUEUED, at=now)
            mission.save()
            _tasks(mission)
        audit.record(user, 'create', mission, None, audit.snapshot(mission), reason=f'mission intake via {via}')
    return mission


def _tasks(mission):
    """The breakdown (build spec section 5)."""
    if mission.kind == Mission.Kind.TRANSPORT:
        steps = [(Task.Kind.NAVIGATE, {'to': mission.source.name}), (Task.Kind.LOAD, {'at': mission.source.name}),
                 (Task.Kind.NAVIGATE, {'to': mission.destination.name}),
                 (Task.Kind.UNLOAD, {'at': mission.destination.name})]
    else:
        steps = [(Task.Kind.NAVIGATE, {'to': mission.destination.name}),
                 (Task.Kind.IRRADIATE, {'at': mission.destination.name, 'duration_s': mission.duration_s})]
    Task.objects.bulk_create([Task(mission=mission, sequence=i + 1, kind=k, parameters=p)
                              for i, (k, p) in enumerate(steps)])


def validate(mission, now):
    """Raises Rejected, or returns the map version the mission was checked on."""
    if mission.kind not in SUPPORTED:
        raise Rejected('kind_not_supported', f'{mission.get_kind_display()} missions are not supported yet.')
    uv = mission.kind == Mission.Kind.UV_SURFACE
    stations = [('destination', mission.destination)] if uv else [('source', mission.source),
                                                                   ('destination', mission.destination)]
    for role, station in stations:
        if station is None:
            raise Rejected('station_unknown', f'The {role} station does not exist.')
        if not station.is_active:
            raise Rejected('station_inactive', f'{station.name} is not taking missions.')
        allowed = UV_STATION_KINDS if uv else TRANSPORT_STATION_KINDS
        if station.kind not in allowed:
            raise Rejected('station_kind', f'{station.name} is a {station.get_kind_display().lower()} station; '
                                           f'a {mission.get_kind_display().lower()} mission cannot use it.')
    if not uv:
        if mission.source_id == mission.destination_id:
            raise Rejected('same_station', 'Source and destination are the same station.')
        if mission.source.floor_id != mission.destination.floor_id:
            raise Rejected('different_floors', f'{mission.source.name} and {mission.destination.name} are on '
                                               'different floors; missions between floors come with lifts.')
    if mission.earliest_pickup and mission.latest_delivery and mission.latest_delivery <= mission.earliest_pickup:
        raise Rejected('window_invalid', 'The latest delivery is not after the earliest pickup.')
    if mission.latest_delivery and mission.latest_delivery <= now:
        raise Rejected('window_invalid', 'The latest delivery time has already passed.')
    if uv and mission.duration_s is not None and not 0 < mission.duration_s <= MAX_UV_DURATION_S:
        raise Rejected('window_invalid', f'The irradiation time must be more than 0 and at most '
                                         f'{MAX_UV_DURATION_S:g} s.')

    current = MapCurrent.objects.filter(floor_id=mission.floor_id).select_related('version').first()
    if current is None:
        raise Rejected('not_on_map', f'{mission.floor} has no published map.')
    version = current.version
    any_routes = routing._routes(version.pk, 0.0, 1.0)   # every node and edge, for station checks
    for role, station in stations:
        if station.pk not in any_routes.station_node:
            raise Rejected('not_on_map', f'{station.name} has no node on the current map of {mission.floor}.')

    caps = needed_capabilities(mission.kind, mission.handling)
    robots = [r for r in Robot.objects.select_related('model', 'current_map_version')
              .filter(status=Robot.Status.ACTIVE) if r.current_map_version
              and r.current_map_version.floor_id == mission.floor_id]
    capable = [r for r in robots if caps <= set(r.model.capabilities) and mission.mass_kg <= r.model.payload_kg]
    if not capable:
        what = ', '.join(sorted(caps))
        mass = f' and carry {mission.mass_kg:g} kg' if mission.mass_kg else ''
        raise Rejected('no_capable_robot', f'No robot in service on {mission.floor} can do {what}{mass}.')

    best = math.inf
    for robot in capable:
        r = routing.routes(version, robot.model)
        if uv:
            target = r.station_node[mission.destination_id]
            seconds = 0.0 if r.has(target) and len(r.times_from(target)) >= 1 else math.inf
        else:
            seconds = r.seconds(r.station_node[mission.source_id], r.station_node[mission.destination_id])
        best = min(best, seconds)
    if best == math.inf:
        raise Rejected('unreachable', 'No robot that could do it can reach '
                       + (f'{mission.destination.name}.' if uv else
                          f'{mission.destination.name} from {mission.source.name} on the current map.'))
    if uv and any_routes.uv_prohibited_at(any_routes.station_node[mission.destination_id]):
        raise Rejected('uv_prohibited', f'{mission.destination.name} is inside a UV-prohibited zone.')

    if mission.latest_delivery and mission.window_hard:
        finish = _earliest_finish(mission, now, best, capable)
        if finish > mission.latest_delivery.timestamp():
            late = finish - mission.latest_delivery.timestamp()
            raise Rejected('window_infeasible', f'It cannot be delivered in time: about {late:.0f} s late with '
                                                f'the current queue.')
    return version


def _earliest_finish(mission, now, travel_s, capable):
    """A queue-aware estimate: the mission's own time, after the work queued ahead of it is shared out among
    the robots that could do it."""
    from .allocator import PRIORITY_WEIGHT
    own = travel_s + (2 * HANDLING_S if mission.kind == Mission.Kind.TRANSPORT else (mission.duration_s or 0))
    ahead = Mission.objects.filter(status__in=[Status.QUEUED] + list(_busy()), floor_id=mission.floor_id) \
        .exclude(pk=mission.pk)
    weight = PRIORITY_WEIGHT[mission.priority]
    count = sum(1 for m in ahead.only('priority') if PRIORITY_WEIGHT[m.priority] >= weight)
    start = max(now.timestamp(), mission.earliest_pickup.timestamp() if mission.earliest_pickup else 0)
    return start + own + count / max(1, len(capable)) * (own + 60.0)


def _busy():
    from .models import WITH_ROBOT
    return WITH_ROBOT
