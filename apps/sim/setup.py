"""Makes the FMS's records for a scenario, so its virtual robots are robots the FMS knows: a site, a floor
with its stations, a published map version (a copy of the map of the Sites page floor it names, CONVENTIONS 160;
or, for a world written before then, an occupancy grid drawn from its walls; and its route graph), and the
robots (manufacturer fleetsim, marked virtual), of robot models read from the list (159).

It goes through the same services people use, so every change is checked and audited (with no user: the
simulator is the system acting). Running it again changes nothing that is already right: the map is
published again only when the scenario's floor has changed (its content key is kept in the version's
reason), and models and robots are updated in place.

It changes only what is the simulator's own: a site it made (Site.is_simulated) and robot models no real robot
uses. Real robots are those of any manufacturer but the simulator's (fleetsim), never told apart by is_virtual
(rule 9); this is the simulator setting up its own records, not the FMS controlling robots. A scenario naming a real site or a real robot's model
is refused (SetupRefused), since its run would publish simulator maps on that site, put virtual robots there,
or change the model real robots run on. A site made before sites were marked is taken as the simulator's if
every map on it was published by the simulator and no real robot is on it.
"""
import hashlib
import io
import json

from django.db import transaction
from PIL import Image, ImageDraw

from apps.core import audit
from apps.map import graph as route_graph
from apps.map import services as map_services
from apps.map.models import MapCurrent
from apps.robot.models import Robot, RobotModel
from apps.site.models import Floor, Site, Station

from .engine import MANUFACTURER

FREE, WALL = 254, 0
REASON_PREFIX = 'sim:'


def map_id(version):
    """The mapId robots report for a version: the floor and the version number."""
    return version.vda_map_id


def floor_key(scenario):
    data = scenario.floor.model_dump(mode='json')
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def render_grid(spec):
    """The floor as a ROS map_server pair: (yaml text, PGM bytes). Free inside, walls and the border
    occupied; origin at the map's lower-left corner."""
    m = spec.map
    width, height = round(m.width_m / m.resolution_m), round(m.height_m / m.resolution_m)
    img = Image.new('L', (width, height), FREE)
    draw = ImageDraw.Draw(img)

    def cell(x, y):
        return x / m.resolution_m, height - 1 - y / m.resolution_m

    thickness = max(1, round(0.1 / m.resolution_m))
    if m.border:
        draw.rectangle([0, 0, width - 1, height - 1], outline=WALL, width=thickness)
    for x1, y1, x2, y2 in m.walls:
        draw.line([cell(x1, y1), cell(x2, y2)], fill=WALL, width=thickness)
    buf = io.BytesIO()
    img.save(buf, format='PPM')   # mode L saves as a binary PGM (P5)
    yaml_text = (f'image: sim.pgm\nresolution: {m.resolution_m}\norigin: [0.0, 0.0, 0.0]\n'
                 f'negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\nmode: trinary\n')
    return yaml_text, buf.getvalue()


def _graph_document(spec, top_speed):
    stations = {s.node: s for s in spec.stations}
    passing = set(spec.passing)
    nodes = [{'key': key, 'x_m': x, 'y_m': y,
              'kind': 'station' if key in stations else 'passing' if key in passing else 'waypoint',
              'station': stations[key].name if key in stations else None}
             for key, (x, y) in sorted(spec.nodes.items())]
    edges = []
    for a, b, width, options in spec.edge_list():
        edge = {'from': a, 'to': b, 'width_m': width, 'one_way': bool(options.get('one_way', False))}
        edge['max_speed_mps'] = float(options.get('max_speed', top_speed))
        edges.append(edge)
    zones = []
    for z in spec.zones:
        ring = [list(p) for p in z.polygon]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        zones.append({'name': z.name, 'kind': z.kind, 'polygon': {'type': 'Polygon', 'coordinates': [ring]},
                      'parameters': z.parameters})
    return {'format': route_graph.FORMAT, 'nodes': nodes, 'edges': edges, 'zones': zones}


class SetupRefused(Exception):
    """The scenario names a site or robot model that belongs to the real fleet."""


def _site_is_ours(site):
    from apps.map.models import MapVersion
    if site.is_simulated:
        return True
    floors = Floor.objects.filter(site=site)
    maps = MapVersion.objects.filter(floor__in=floors, status=MapVersion.Status.PUBLISHED)   # a draft follows each
    real_robots = Robot.objects.filter(current_map_version__floor__in=floors).exclude(manufacturer=MANUFACTURER)
    # Made before sites were marked: every published map the simulator's, and no real robot on it.
    return maps.exists() and not maps.exclude(reason__startswith=REASON_PREFIX).exists() and not real_robots.exists()


def ownership_problems(scenario):
    """What the scenario names that belongs to the real fleet: [(message, path into the YAML)]. Changes nothing.
    Robot models are shared by real robots and scenarios (CONVENTIONS 159): a run reads them, so only the site
    must be the simulator's own."""
    problems = []
    site = Site.objects.filter(name=scenario.site).first()
    if site is not None and not _site_is_ours(site):
        problems.append((f'{scenario.site} is a real site, not one the simulator made: a scenario must name a site '
                         f'of its own.', ('site',)))
    return problems


def _own_site(name):
    """The scenario's site, made if new and marked as the simulator's."""
    site = Site.objects.filter(name=name).first()
    if site is None or not site.is_simulated:
        site = _get_or_create(Site, {'name': name}, {'is_simulated': True})
    return site


def _get_or_create(model, lookup, defaults):
    obj = model.objects.filter(**lookup).first()
    if obj is None:
        obj = model.objects.create(**lookup, **defaults)
        audit.record(None, 'create', obj, None, audit.snapshot(obj), reason='simulator setup')
        return obj
    before = audit.snapshot(obj)
    for field, value in defaults.items():
        setattr(obj, field, value)
    obj.full_clean()
    obj.save()
    audit.record_update(None, obj, before, audit.snapshot(obj), reason='simulator setup')
    return obj


def _map(scenario, floor):
    """The floor's current version if it was published from this scenario's floor; otherwise a new one."""
    key = REASON_PREFIX + floor_key(scenario)
    current = MapCurrent.objects.filter(floor=floor).select_related('version').first()
    if current and current.version.reason == key:
        return current.version
    source_id = scenario.floor.map_version
    if source_id:   # a floor of the Sites page: its map copied, cell for cell (CONVENTIONS 160)
        from apps.map.models import MapVersion
        source = MapVersion.objects.filter(pk=source_id).first()
        if source is None or not source.width_cells:
            raise SetupRefused(f'The map version {source_id} its floor was read from has gone: run the scenario '
                               f'again from the Scenarios page, on the floor as it is now.')
        version = map_services.create_from_copy(None, floor, source, reason=key)
    else:           # a world written before floors were the Sites page's: drawn from its walls
        yaml_text, pgm = render_grid(scenario.floor)
        version = map_services.create_from_grid(None, floor, yaml_text, pgm, reason=key)
    route_graph.replace(version, _graph_document(scenario.floor, max(m.max_speed_mps for m in scenario.robot_models)))
    return map_services.publish(None, version, acknowledge_warnings=True, reason=key)


@transaction.atomic
def prepare(scenario):
    """Makes or updates the scenario's records. Returns (map version, {serial: Robot})."""
    problems = ownership_problems(scenario)
    if problems:
        raise SetupRefused(' '.join(m for m, _ in problems))
    site = _own_site(scenario.site)
    floor = Floor.objects.filter(site=site, level=scenario.floor.level).first()
    if floor is None:
        floor = _get_or_create(Floor, {'site': site, 'name': scenario.floor.name}, {'level': scenario.floor.level})
    for s in scenario.floor.stations:
        x, y = scenario.floor.nodes[s.node]
        _get_or_create(Station, {'floor': floor, 'name': s.name}, {'kind': s.kind, 'x_m': x, 'y_m': y})
    version = _map(scenario, floor)
    robots = make_robots(scenario, version)
    _clear_left_behind(floor, robots)
    _end_left_open(floor)
    return version, robots


def _model_row(spec, library_keys):
    """The RobotModel a scenario's robot model is: the one with its name, never changed by a run (CONVENTIONS 159).
    One not in the list yet (a library file not read in, or a model written into an older world) is added, from
    the spec, under its library key or a key made from its name."""
    from .robot_models import key_of, row_values
    row = RobotModel.objects.filter(name=spec.name).first()
    if row is not None:
        return row
    base = library_keys.get(spec.name) or key_of(spec.name)
    key, n = base, 1
    while RobotModel.objects.filter(key=key).exists():
        n += 1
        key = f'{base}_{n}'
    row = RobotModel.objects.create(key=key, **row_values(spec))
    audit.record(None, 'create', row, None, audit.snapshot(row), reason='simulator setup: a robot model not in the list')
    return row


def _library_keys():
    """{robot model name: key} of the library's robot model files."""
    from .models import SimScenario
    from .scenario import available, diagnose_part
    keys = {}
    for key, text, _ in available(SimScenario.Kind.ROBOT_MODEL):
        spec, _found = diagnose_part(SimScenario.Kind.ROBOT_MODEL, text)
        if spec is not None:
            keys.setdefault(spec.name, key)
    return keys


def make_robots(scenario, version):
    """The scenario's robots, made or updated, on this map version: {serial: Robot}. Their models are read from
    the one list of robot models, never written (CONVENTIONS 159)."""
    library_keys = _library_keys() if any(not RobotModel.objects.filter(name=m.name).exists()
                                          for m in scenario.robot_models) else {}
    models = {m.name: _model_row(m, library_keys) for m in scenario.robot_models}
    robots = {}
    for r in scenario.robot_list():
        robots[r.serial] = _get_or_create(Robot, {'manufacturer': MANUFACTURER, 'serial': r.serial}, {
            'name': f'Sim {r.serial}', 'model': models[r.model], 'is_virtual': True,
            'current_map_version': version})
    return robots


def _clear_left_behind(floor, robots):
    """The simulator's robots an earlier run left on this floor that are not in this one never come back
    online: kept there, they would hold what they held when that run ended (an offline robot keeps its
    reservations, FMS-TRF-07) in everyone's way. They are taken off the floor (no map), so traffic lets go
    of what they held."""
    left = Robot.objects.filter(manufacturer=MANUFACTURER, current_map_version__floor=floor).exclude(
        serial__in=list(robots))
    for robot in left:
        before = audit.snapshot(robot)
        robot.current_map_version = None
        robot.save(update_fields=['current_map_version', 'updated_at'])
        audit.record_update(None, robot, before, audit.snapshot(robot), reason='simulator setup: not in this run')


def _end_left_open(floor):
    """Missions one of the simulator's robots still had on this floor when an earlier run ended are cancelled: that
    run's robots are gone, so their orders can never finish (mission 2583 sat in transit for 12 days). Queued
    missions, a person's or an earlier run's, are left as they are: a run's end cancels its own
    (runner.cancel_leftovers). fleetcore is also asked to release the simulator's robots here (TRAFFIC_RELEASE,
    as an operator's Release does: fleetcore stays the only writer of reservations, rule 5)."""
    from apps.mission.intake import transition
    from apps.mission.models import WITH_ROBOT, Mission, Status, Task
    from apps.robot.live import TRAFFIC_RELEASE, robot_key, sync_client
    from apps.core import clock
    at = clock.utcnow()
    for mission in Mission.objects.select_for_update().filter(floor=floor, status__in=WITH_ROBOT,
                                                              robot__manufacturer=MANUFACTURER):
        before = audit.snapshot(mission)
        transition(mission, Status.CANCELLED, at=at, reason='simulator setup: left open by an earlier run')
        mission.ended_at = at
        mission.save()
        mission.tasks.filter(status__in=[Task.State.PENDING, Task.State.RUNNING]).update(
            status=Task.State.SKIPPED, ended_at=at)
        audit.record_update(None, mission, before, audit.snapshot(mission),
                            reason='simulator setup: left open by an earlier run')
    keys = [robot_key(r.manufacturer, r.serial) for r in Robot.objects.filter(
        manufacturer=MANUFACTURER, current_map_version__floor=floor)]
    if keys:
        transaction.on_commit(lambda: sync_client().sadd(TRAFFIC_RELEASE, *keys))
