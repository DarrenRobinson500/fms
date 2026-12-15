"""Simulated robots as guests on a real site's floor, beside its own robots (WIP-0001 step 8; CONVENTIONS 151).

A scenario normally runs on a site the simulator made (decision 91). `run_sim --join` puts its robots on the floor
of a site it did not make, as that floor is: its map, stations and robots are read and never changed. All that is
made is the simulator's own: its robots (fleetsim) and their models. The robots are taken off the floor when the
run ends.

Only from the command line and only where the clock is shared (development and simulation environments, never a
site). Only the FMS keeps the two kinds apart: a simulated robot is nowhere to be seen for a physical or Gazebo
one, so this is never for a floor with people or physical robots on it.
"""
import math

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core import audit
from apps.map.models import MapCurrent
from apps.robot.models import Robot
from apps.site.models import Floor

from .engine import MANUFACTURER
from .layouts import floor_from_map
from .setup import SetupRefused, _clear_left_behind, _site_is_ours, make_robots

CLEAR_M = 1.5   # no guest starts this near one of the floor's own robots


def _layout(floor):
    """What must be the same for the simulator's robots to drive the real floor: nodes, edges and stations."""
    return ({k: (round(x, 2), round(y, 2)) for k, (x, y) in floor.nodes.items()},
            sorted((a, b, round(o.get('max_speed', 0), 3), bool(o.get('one_way'))) for a, b, _w, o in floor.edge_list()),
            sorted((s.name, s.node, s.kind) for s in floor.stations))


def find_floor(scenario):
    """(Floor, its current map version). Raises SetupRefused if the scenario may not join it."""
    import yaml

    from .scenario import FloorSpec

    if settings.FLEET_CLOCK != 'shared':
        raise SetupRefused('Simulated robots may join a floor only in development and simulation environments '
                           '(FLEET_CLOCK=shared), never on a site.')
    floor = Floor.objects.filter(site__name=scenario.site, level=scenario.floor.level).select_related('site').first()
    current = floor and MapCurrent.objects.filter(floor=floor).select_related('version').first()
    if not current:
        raise SetupRefused(f'{scenario.site} has no level {scenario.floor.level} with a published map to join.')
    if _site_is_ours(floor.site):
        raise SetupRefused(f'{scenario.site} is the simulator\'s own site: run the scenario without --join.')
    version = current.version
    if version.origin_x_m or version.origin_y_m:
        raise SetupRefused('The floor\'s map does not start at (0, 0), so a copy of its layout is not in its place.')
    real = FloorSpec.model_validate(yaml.safe_load(floor_from_map(version)))
    if _layout(real) != _layout(scenario.floor):
        raise SetupRefused(f'The scenario\'s floor is not {floor} as published ({version.vda_map_id}): copy its '
                           'layout again (Maps page, Simulate this floor).')
    for m in scenario.robot_models:
        if Robot.objects.filter(model__name=m.name).exclude(manufacturer=MANUFACTURER).exists():
            raise SetupRefused(f'Robot model {m.name} is used by real robots: name a model of its own.')
    return floor, version


def _start_problems(scenario, floor, live):
    """Guests that would start on top of one of the floor's own robots."""
    out = []
    for robot in Robot.objects.filter(current_map_version__floor=floor).exclude(manufacturer=MANUFACTURER):
        state = live.get(f'{robot.manufacturer}/{robot.serial}') or {}
        if state.get('x') is None:
            out.append(f'{robot.name} has not said where it is.')
            continue
        for r in scenario.robot_list():
            x, y = scenario.floor.nodes[r.node]
            if math.hypot(state['x'] - x, state['y'] - y) < CLEAR_M:
                out.append(f'{r.serial} would start at {r.node}, where {robot.name} is.')
    return out


@transaction.atomic
def join(scenario, read_live):
    """Puts the scenario's robots on the floor. Returns (map version, {serial: Robot}); nothing is changed if it
    is refused. read_live(keys) gives live states (apps.robot.live)."""
    floor, version = find_floor(scenario)
    own = Robot.objects.filter(current_map_version__floor=floor).exclude(manufacturer=MANUFACTURER)
    problems = _start_problems(scenario, floor, read_live([f'{r.manufacturer}/{r.serial}' for r in own]))
    if problems:
        raise SetupRefused(' '.join(problems))
    robots = make_robots(scenario, version)
    _clear_left_behind(floor, robots)
    return version, robots


def leave(floor, since):
    """The run is over: its missions no robot has are cancelled, and so are those a guest still has (its robot never
    comes back, so they would stay open for ever). Then the simulator's robots are taken off the floor, so traffic lets
    go of what they held. Returns (how many were waiting, the ids of those cut short)."""
    from django.db.models import Q

    from apps.mission.intake import transition
    from apps.mission.models import Mission, Status

    waiting, cut_short = 0, []
    theirs = (Q(requested_via=Mission.Via.SIMULATOR, status=Status.QUEUED, requested_at__gte=since)
              | Q(robot__manufacturer=MANUFACTURER))
    for pk in list(Mission.objects.filter(theirs, floor=floor, ended_at=None).order_by('pk')
                   .values_list('pk', flat=True)):
        with transaction.atomic():
            mission = Mission.objects.select_for_update(of=('self',)).filter(theirs, pk=pk, ended_at=None).first()
            if mission is None:   # fleetcore gave it to one of the floor's own robots meanwhile, or ended it
                continue
            before = audit.snapshot(mission)
            if mission.status == Status.QUEUED:
                waiting += 1
            else:
                cut_short.append(pk)
            transition(mission, Status.CANCELLED, reason='simulation ended: simulated robots left the floor')
            mission.ended_at = timezone.now()
            mission.save()
            audit.record(None, 'cancel', mission, before, audit.snapshot(mission), reason='simulation ended')
    _clear_left_behind(floor, {})
    return waiting, cut_short
