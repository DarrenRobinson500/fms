"""A real floor's map as a simulator floor (scenarios/floors/ format), which is how a scenario's world holds the floor
it runs on (CONVENTIONS 160; apps.sim.floors). What differs between the two:

- Where (0, 0) is: a simulator floor's map starts at (0, 0); a real map's grid starts at its origin. A run copies
  the grid with its corner at (0, 0), so the two agree.
- Edge speeds: an edge with no max_speed is 1.0 m/s on a real map but the model's top speed on a simulator
  floor, so the text always writes each edge's speed.
- Stations: a simulator floor defines its stations (with their kind); a real map names stations of its floor.
- Doors and lifts: a simulator floor has no such nodes; they become plain waypoints.
- Walls: a real map's walls are its grid, which the text does not hold (only the outline); the run copies the
  grid itself (map_version:).

Nothing here changes the real floor (decision 91)."""
import yaml

from apps.map import graph
from apps.site.models import Station


def _n(x):
    x = float(x)
    return int(x) if x.is_integer() else round(x, 3)


def _flow(value):
    if not isinstance(value, (list, dict)):
        return _flow([value])[1:-1]
    return yaml.safe_dump(value, default_flow_style=True, sort_keys=False, width=10_000, allow_unicode=True).strip()


def floor_from_map(version):
    """A simulator floor's text (scenarios/floors/ format) from a real map version: its outline, route graph,
    stations (with their kinds), passing places and zones, moved so the grid's corner is (0, 0)."""
    doc = graph.export(version)
    ox, oy = version.origin_x_m, version.origin_y_m
    res = version.resolution_m or 0.1
    width, height = version.width_cells * res, version.height_cells * res
    kinds = dict(Station.objects.filter(floor_id=version.floor_id).values_list('name', 'kind'))
    floor = version.floor
    out = [f'# Made from {floor.site.name}, {floor.name}: {_label(version)}. Walls are not copied (only the outline);',
           '# doors and lifts become plain waypoints.',
           f'name: {_flow(floor.name)}',
           f'level: {floor.level}',
           f'map: {_flow({"width_m": _n(width), "height_m": _n(height), "resolution_m": _n(res), "walls": []})}',
           'nodes:                 # metres, x right and y up']
    out += [f'  {_flow(n["key"])}: [{_n(n["x_m"] - ox)}, {_n(n["y_m"] - oy)}]' for n in doc['nodes']] or ['  {}']
    out.append('edges:')
    for e in doc['edges']:
        options = {'max_speed': _n(e['max_speed_mps'])}   # always: the two forms default differently
        if e['one_way']:
            options['one_way'] = True
        out.append(f'  - {_flow([e["from"], e["to"], _n(e["width_m"]), options])}')
    if not doc['edges']:
        out[-1] = 'edges: []'
    stations = [{'name': n['station'], 'node': n['key'], 'kind': kinds.get(n['station'], 'pickup')}
                for n in doc['nodes'] if n.get('station')]
    out.append('stations:' if stations else 'stations: []')
    out += [f'  - {_flow(s)}' for s in stations]
    out.append(f'passing: {_flow([n["key"] for n in doc["nodes"] if n["kind"] == "passing"])}')
    zones = []
    for z in doc['zones']:
        ring = z['polygon']['coordinates'][0]
        if len(ring) > 1 and ring[0] == ring[-1]:
            ring = ring[:-1]
        zone = {'name': z['name'], 'kind': z['kind'], 'polygon': [[_n(x - ox), _n(y - oy)] for x, y in ring]}
        if z.get('parameters'):
            zone['parameters'] = z['parameters']
        zones.append(zone)
    out.append('zones:' if zones else 'zones: []')
    out += [f'  - {_flow(z)}' for z in zones]
    return '\n'.join(out) + '\n'


def _label(version):
    return f'map v{version.number}' if version.number else f'draft {version.pk}'
