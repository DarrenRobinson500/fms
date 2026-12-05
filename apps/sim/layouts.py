"""Copying a layout between a real floor's map and a simulator floor (step 3 of the scenario editor plan).
Both write the route graph the same way (apps.map.graph_yaml); these deal with what differs:

- Where (0, 0) is: a simulator floor's map starts at (0, 0); a real map's grid starts at its origin.
- Edge speeds: an edge with no max_speed is 1.0 m/s on a real map but the model's top speed on a simulator
  floor, so a copy always writes each edge's speed where the source had one.
- Stations: a simulator floor defines its stations (with their kind); a real map names stations of its floor.
- Doors and lifts: a simulator floor has no such nodes; they become plain waypoints.
- Walls: a real map's walls are its scanned grid, which a simulator floor cannot hold; only the outline is
  copied (the simulator's robots keep to the route graph, so walls only show in the picture).

Neither copy changes the other side's records: a simulator floor is made as a draft on the Scenarios page,
and a real map gets the text in its draft's editor, to be checked and saved like any edit (decision 91)."""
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


def map_text_from_floor(spec, version, key):
    """The Maps editor's YAML (apps.map.graph_yaml) for a real draft, from a simulator floor (a FloorSpec):
    its route graph, stations, passing places and zones, moved onto the draft's grid. Stations keep their
    kind, so the editor says if this floor's station of that name is another kind or missing."""
    ox, oy = version.origin_x_m, version.origin_y_m
    out = [f'# From the simulator floor {key} ({spec.name}). Edges the simulator ran at the model\'s top speed',
           '# have no max_speed here: they would run at 1.0 m/s, the FMS default. Check each before saving.',
           'nodes:                 # metres, x right and y up']
    out += [f'  {_flow(k)}: [{_n(x + ox)}, {_n(y + oy)}]' for k, (x, y) in spec.nodes.items()] or ['  {}']
    out.append('edges:')
    for a, b, width, options in spec.edge_list():
        kept = {k: v for k, v in (('max_speed', options.get('max_speed')), ('one_way', options.get('one_way'))) if v}
        out.append(f'  - {_flow([a, b, _n(width)] + ([kept] if kept else []))}')
    if not spec.edges:
        out[-1] = 'edges: []'
    out.append('stations:' if spec.stations else 'stations: []')
    out += [f'  - {_flow({"name": s.name, "node": s.node, "kind": s.kind})}' for s in spec.stations]
    out.append(f'passing: {_flow(list(spec.passing))}')
    out += ['doors: []', 'lifts: []']
    out.append('zones:' if spec.zones else 'zones: []')
    for z in spec.zones:
        zone = {'name': z.name, 'kind': z.kind, 'polygon': [[_n(x + ox), _n(y + oy)] for x, y in z.polygon]}
        if z.parameters:
            zone['parameters'] = z.parameters
        out.append(f'  - {_flow(zone)}')
    return '\n'.join(out) + '\n'


def _label(version):
    return f'map v{version.number}' if version.number else f'draft {version.pk}'
