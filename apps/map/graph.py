"""The route graph as one JSON document, "fleet-route-graph/1": how a draft's nodes, edges and zones are
exported and imported whole (until the graphical editor arrives in S7), and what the content fingerprint of
a published version is computed over.

    {"format": "fleet-route-graph/1",
     "nodes": [{"key": "A", "x_m": 1.0, "y_m": 2.0, "kind": "station", "station": "Pharmacy"}],
     "edges": [{"from": "A", "to": "B", "width_m": 1.2, "max_speed_mps": 1.0, "one_way": false}],
     "zones": [{"name": "Theatre", "kind": "keep_out", "polygon": {"type": "Polygon", "coordinates": [...]},
                "parameters": {}}]}

Stations are named, and must be stations of the version's floor."""
import math

from shapely.geometry import shape

from apps.site.models import Station

from .models import MapEdge, MapNode, MapZone

FORMAT = 'fleet-route-graph/1'


class GraphError(ValueError):
    """The document cannot be imported. `problems` lists every reason, so all can be fixed at once."""

    def __init__(self, problems):
        super().__init__('; '.join(problems))
        self.problems = problems


def export(version):
    nodes = list(version.nodes.select_related('station').order_by('key'))
    keys = {n.pk: n.key for n in nodes}
    edges = sorted(version.edges.all(), key=lambda e: (keys[e.from_node_id], keys[e.to_node_id]))
    return {
        'format': FORMAT,
        'nodes': [{'key': n.key, 'x_m': n.x_m, 'y_m': n.y_m, 'kind': n.kind,
                   'station': n.station.name if n.station_id else None} for n in nodes],
        'edges': [{'from': keys[e.from_node_id], 'to': keys[e.to_node_id], 'width_m': e.width_m,
                   'max_speed_mps': e.max_speed_mps, 'one_way': e.one_way} for e in edges],
        'zones': [{'name': z.name, 'kind': z.kind, 'polygon': z.polygon, 'parameters': z.parameters}
                  for z in version.zones.order_by('name')],
    }


def stations_export(version):
    """The stations on the version's nodes as robots receive them: where each robot docks (ICD, The map package)."""
    return [{'name': n.station.name, 'kind': n.station.kind, 'node': n.key, 'x_m': n.station.x_m,
             'y_m': n.station.y_m, 'theta_rad': n.station.theta_rad}
            for n in version.nodes.select_related('station').filter(station__isnull=False).order_by('station__name')]


def for_robots(version):
    """The graph as robots receive it in the map package, and as its hash covers it: the graph with the stations
    fixed when the version was published (a draft: as they stand now)."""
    doc = export(version)
    stations = version.stations if version.is_published else stations_export(version)
    if stations is not None:
        doc['stations'] = stations
    return doc


def polygon_problem(polygon):
    """Why a zone polygon cannot be used, or None if it can."""
    if not isinstance(polygon, dict) or polygon.get('type') != 'Polygon':
        return 'must be a GeoJSON Polygon'
    try:
        geom = shape(polygon)
    except Exception:  # shapely raises several types for malformed coordinates
        return 'has malformed coordinates'
    if geom.is_empty or geom.area <= 0:
        return 'has no area'
    if not geom.is_valid:
        return 'crosses itself'
    return None


def zone_parameters_problem(kind, parameters):
    if not isinstance(parameters, dict):
        return 'parameters must be an object'
    if kind == MapZone.Kind.SLOW:
        speed = parameters.get('max_speed_mps')
        if not isinstance(speed, (int, float)) or isinstance(speed, bool) or not speed > 0:
            return 'a slow zone needs parameters.max_speed_mps above zero'
    return None


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def problems(version, document):
    """Every reason the document cannot be imported into the version, as text ('node 3: ...', 'edge 2: ...',
    'zone 1: ...' say which entry, counting from 1); empty if it can. Changes nothing."""
    try:
        _validate(version, document)
    except GraphError as exc:
        return exc.problems
    return []


def _validate(version, document):
    """The document's (nodes, edges, zones, stations by name), or raises GraphError listing every problem."""
    problems = []
    if not isinstance(document, dict) or document.get('format') != FORMAT:
        raise GraphError([f'The document must have "format": "{FORMAT}".'])
    nodes, edges, zones = (document.get(k, []) for k in ('nodes', 'edges', 'zones'))
    if not all(isinstance(v, list) for v in (nodes, edges, zones)):
        raise GraphError(['nodes, edges and zones must be lists.'])

    stations = {s.name: s for s in Station.objects.filter(floor_id=version.floor_id)}
    node_kinds = {k for k, _ in MapNode.Kind.choices}
    keys, used_stations = set(), set()
    for i, n in enumerate(nodes):
        where = f'node {i + 1}'
        if not isinstance(n, dict):
            problems.append(f'{where}: must be an object.')
            continue
        key = n.get('key')
        if not isinstance(key, str) or not key.strip() or len(key) > 50:
            problems.append(f'{where}: key must be text of 1 to 50 characters.')
        elif key in keys:
            problems.append(f'{where}: key "{key}" is used twice.')
        else:
            keys.add(key)
        if not (_number(n.get('x_m')) and _number(n.get('y_m'))):
            problems.append(f'{where}: x_m and y_m must be numbers of metres.')
        if n.get('kind', 'waypoint') not in node_kinds:
            problems.append(f'{where}: kind must be one of {", ".join(sorted(node_kinds))}.')
        station = n.get('station')
        if station is not None:
            if station not in stations:
                problems.append(f'{where}: there is no station "{station}" on this floor.')
            elif station in used_stations:
                problems.append(f'{where}: station "{station}" is on two nodes.')
            used_stations.add(station)

    pairs = set()
    for i, e in enumerate(edges):
        where = f'edge {i + 1}'
        if not isinstance(e, dict):
            problems.append(f'{where}: must be an object.')
            continue
        a, b = e.get('from'), e.get('to')
        if a not in keys or b not in keys:
            problems.append(f'{where}: from and to must be node keys.')
        elif a == b:
            problems.append(f'{where}: joins node "{a}" to itself.')
        elif (a, b) in pairs:
            problems.append(f'{where}: {a} to {b} is there twice.')
        pairs.add((a, b))
        if not (_number(e.get('width_m')) and e['width_m'] > 0):
            problems.append(f'{where}: width_m must be more than zero.')
        if not (_number(e.get('max_speed_mps', 1.0)) and e.get('max_speed_mps', 1.0) > 0):
            problems.append(f'{where}: max_speed_mps must be more than zero.')
        if not isinstance(e.get('one_way', False), bool):
            problems.append(f'{where}: one_way must be true or false.')

    zone_kinds = {k for k, _ in MapZone.Kind.choices}
    names = set()
    for i, z in enumerate(zones):
        where = f'zone {i + 1}'
        if not isinstance(z, dict):
            problems.append(f'{where}: must be an object.')
            continue
        name = z.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            problems.append(f'{where}: name must be text of 1 to 100 characters.')
        elif name in names:
            problems.append(f'{where}: name "{name}" is used twice.')
        names.add(name)
        if z.get('kind') not in zone_kinds:
            problems.append(f'{where}: kind must be one of {", ".join(sorted(zone_kinds))}.')
        else:
            bad = zone_parameters_problem(z['kind'], z.get('parameters', {}))
            if bad:
                problems.append(f'{where}: {bad}.')
        bad = polygon_problem(z.get('polygon'))
        if bad:
            problems.append(f'{where}: polygon {bad}.')

    if problems:
        raise GraphError(problems)
    return nodes, edges, zones, stations


def replace(version, document):
    """Replaces the draft's nodes, edges and zones with the document's. Checks everything first and raises
    GraphError listing every problem; nothing is changed unless all of it can be imported."""
    nodes, edges, zones, stations = _validate(version, document)
    version.edges.all().delete()
    version.nodes.all().delete()
    version.zones.all().delete()
    made = {}
    for n in nodes:
        made[n['key']] = MapNode.objects.create(
            version=version, key=n['key'], x_m=float(n['x_m']), y_m=float(n['y_m']),
            kind=n.get('kind', 'waypoint'), station=stations.get(n.get('station')) if n.get('station') else None)
    for e in edges:
        a, b = made[e['from']], made[e['to']]
        MapEdge.objects.create(version=version, from_node=a, to_node=b, length_m=math.hypot(b.x_m - a.x_m, b.y_m - a.y_m),
                               width_m=float(e['width_m']), max_speed_mps=float(e.get('max_speed_mps', 1.0)),
                               one_way=e.get('one_way', False))
    for z in zones:
        MapZone.objects.create(version=version, name=z['name'], kind=z['kind'], polygon=z['polygon'],
                               parameters=z.get('parameters', {}))
    return {'nodes': len(nodes), 'edges': len(edges), 'zones': len(zones)}
