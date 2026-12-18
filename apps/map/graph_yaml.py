"""The route graph as YAML, for the Sites page's YAML editor. It is written the way a simulator floor writes its
graph (apps.sim.scenario), so a layout reads the same in both and can be copied from one to the other:

    nodes:                 # metres, x right and y up
      A: [2, 2]
      B: [18, 2]
      C: [18, 10]
    edges:                 # [from, to, width in metres] or [from, to, width, {max_speed: 0.8, one_way: true}]
      - [A, B, 1.5]
      - [B, C, 1.5, {max_speed: 0.8}]
    stations:              # stations of this floor (the Stations page), and the node each is at
      - {name: Pharmacy, node: A}
    passing: [B]           # nodes that are passing places
    doors: []              # nodes at doors
    lifts: []              # nodes at lifts
    zones:                 # kind: keep_out, slow, one_way, no_stop, uv_permitted, uv_prohibited or no_camera
      - {name: Theatre, kind: keep_out, polygon: [[1, 1], [4, 1], [4, 3]]}
      - {name: Corridor, kind: slow, polygon: [[5, 0], [9, 0], [9, 4], [5, 4]], parameters: {max_speed_mps: 0.5}}

An edge with no max_speed may be driven at 1.0 m/s, the FMS's default (on a simulator floor it means the
model's top speed). A station may give its kind (as a simulator floor does); it must then be the station's.
The text becomes the fleet-route-graph/1 document (apps.map.graph), which is what is checked and imported."""
import math

import yaml

from apps.site.models import Station

from . import graph

KEYS = ('nodes', 'edges', 'stations', 'passing', 'doors', 'lifts', 'zones')
MARKED = (('passing', 'passing'), ('doors', 'door'), ('lifts', 'lift'))   # list -> node kind
DEFAULT_SPEED = 1.0


_POINT = {'type': 'array', 'items': {'type': 'number'}, 'minItems': 2, 'maxItems': 2}
SCHEMA = {
    'title': 'Route graph', 'type': 'object', 'additionalProperties': False,
    'properties': {
        'nodes': {'type': 'object', 'description': 'Each node by key: [x, y] in metres, x right and y up.',
                  'additionalProperties': _POINT},
        'edges': {'type': 'array', 'description': '[from, to, width in metres], or with {max_speed, one_way}.',
                  'items': {'type': 'array', 'minItems': 3, 'maxItems': 4}},
        'stations': {'type': 'array', 'description': 'Stations of this floor (the Stations page) and their nodes.',
                     'items': {'type': 'object', 'required': ['name', 'node'], 'additionalProperties': False,
                               'properties': {'name': {'type': 'string'}, 'node': {'type': 'string'},
                                              'kind': {'enum': ['pickup', 'dropoff', 'charger', 'parking', 'swap']}}}},
        'passing': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Nodes that are passing places.'},
        'doors': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Nodes at doors.'},
        'lifts': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Nodes at lifts.'},
        'zones': {'type': 'array', 'items': {
            'type': 'object', 'required': ['name', 'kind', 'polygon'], 'additionalProperties': False,
            'properties': {'name': {'type': 'string'},
                           'kind': {'enum': ['keep_out', 'slow', 'one_way', 'no_stop', 'uv_permitted', 'uv_prohibited', 'no_camera']},
                           'polygon': {'type': 'array', 'items': _POINT, 'description': '[x, y] corners in metres.'},
                           'parameters': {'type': 'object', 'properties': {'max_speed_mps': {'type': 'number'}}}}}},
    },
}


def _flow(value):
    """value written on one line, as the simulator's floors are."""
    if not isinstance(value, (list, dict)):   # a bare scalar would end with YAML's '...' marker
        return _flow([value])[1:-1]
    return yaml.safe_dump(value, default_flow_style=True, sort_keys=False, width=10_000, allow_unicode=True).strip()


def _number(x):
    return int(x) if float(x).is_integer() else round(float(x), 4)


def to_yaml(document):
    """A fleet-route-graph/1 document as the editor's YAML."""
    nodes, edges, zones = document['nodes'], document['edges'], document['zones']
    out = ['nodes:                 # metres, x right and y up']
    out += [f'  {_flow(n["key"])}: [{_number(n["x_m"])}, {_number(n["y_m"])}]' for n in nodes] or ['  {}']
    out.append('edges:                 # [from, to, width in metres] or [from, to, width, {max_speed: 0.8, one_way: true}]')
    for e in edges:
        entry = [e['from'], e['to'], _number(e['width_m'])]
        options = {}
        if e.get('max_speed_mps') not in (None, DEFAULT_SPEED):
            options['max_speed'] = _number(e['max_speed_mps'])
        if e.get('one_way'):
            options['one_way'] = True
        out.append(f'  - {_flow(entry + ([options] if options else []))}')
    if not edges:
        out[-1] = 'edges: []'
    stations = [{'name': n['station'], 'node': n['key']} for n in nodes if n.get('station')]
    out.append('stations:              # stations of this floor (the Stations page), and the node each is at')
    out += [f'  - {_flow(s)}' for s in stations]
    if not stations:
        out[-1] = 'stations: []'
    for key, kind in MARKED:
        out.append(f'{key}: {_flow([n["key"] for n in nodes if n.get("kind") == kind])}')
    out.append('zones:                 # kind: keep_out, slow, one_way, no_stop, uv_permitted, uv_prohibited or no_camera')
    for z in zones:
        ring = z['polygon']['coordinates'][0]
        if len(ring) > 1 and ring[0] == ring[-1]:
            ring = ring[:-1]
        entry = {'name': z['name'], 'kind': z['kind'], 'polygon': [[_number(x), _number(y)] for x, y in ring]}
        if z.get('parameters'):
            entry['parameters'] = z['parameters']
        out.append(f'  - {_flow(entry)}')
    if not zones:
        out[-1] = 'zones: []'
    return '\n'.join(out) + '\n'


def _line_of(tree, path):
    from apps.sim.scenario import line_of
    return line_of(tree, path)


class _Reader:
    """Turns the YAML into a document, noting each problem with where it is."""

    def __init__(self, tree):
        self.tree = tree
        self.problems = []

    def problem(self, message, *path):
        self.problems.append({'message': message, 'line': _line_of(self.tree, path)})

    def document(self, data):
        for key in data:
            if key not in KEYS:
                self.problem(f'{key} is not part of a route graph: it may have {", ".join(KEYS)}.', key)
        nodes, where = [], {}   # where: node key -> path to it
        raw = data.get('nodes') or {}
        if not isinstance(raw, dict):
            self.problem('nodes is a mapping of key: [x, y] in metres.', 'nodes')
            raw = {}
        for key, xy in raw.items():
            key = str(key)
            where[key] = ('nodes', key)
            if not (isinstance(xy, list) and len(xy) == 2 and all(_is_number(v) for v in xy)):
                self.problem(f'Node {key}: give its place as [x, y] in metres.', 'nodes', key)
                continue
            nodes.append({'key': key, 'x_m': float(xy[0]), 'y_m': float(xy[1]), 'kind': 'waypoint', 'station': None})
        by_key = {n['key']: n for n in nodes}
        edges = []
        for i, e in enumerate(_list(self, data, 'edges')):
            if not (isinstance(e, list) and len(e) in (3, 4)):
                self.problem('An edge is [from, to, width] or [from, to, width, {max_speed, one_way}].', 'edges', i)
                continue
            options = e[3] if len(e) == 4 else {}
            if not isinstance(options, dict) or set(options) - {'max_speed', 'one_way'}:
                self.problem(f'Edge {e[0]}-{e[1]}: options may be max_speed and one_way.', 'edges', i)
                continue
            edges.append({'from': str(e[0]), 'to': str(e[1]), 'width_m': e[2] if _is_number(e[2]) else None,
                          'max_speed_mps': options.get('max_speed', DEFAULT_SPEED),
                          'one_way': options.get('one_way', False), '_path': ('edges', i)})
        self.stations = {}   # station name -> path
        for i, s in enumerate(_list(self, data, 'stations')):
            if not (isinstance(s, dict) and set(s) >= {'name', 'node'} and set(s) <= {'name', 'node', 'kind'}):
                self.problem('A station is {name: ..., node: ...}, with kind if you like.', 'stations', i)
                continue
            node = by_key.get(str(s['node']))
            if node is None:
                self.problem(f'Station {s["name"]} is at node {s["node"]}, which is not in nodes.', 'stations', i)
                continue
            if node['station']:
                self.problem(f'Node {node["key"]} has two stations: {node["station"]} and {s["name"]}.', 'stations', i)
                continue
            node['station'], node['kind'] = str(s['name']), 'station'
            where[node['key']] = ('stations', i)
            self.stations[str(s['name'])] = (('stations', i), s.get('kind'))
        for key, kind in MARKED:
            for i, k in enumerate(_list(self, data, key)):
                node = by_key.get(str(k))
                if node is None:
                    self.problem(f'{key}: {k} is not in nodes.', key, i)
                elif node['kind'] != 'waypoint':
                    self.problem(f'Node {k} is already a {node["kind"]}: a node is one kind of place.', key, i)
                else:
                    node['kind'] = kind
        zones = []
        for i, z in enumerate(_list(self, data, 'zones')):
            if not (isinstance(z, dict) and set(z) >= {'name', 'kind', 'polygon'}
                    and set(z) <= {'name', 'kind', 'polygon', 'parameters'}):
                self.problem('A zone is {name, kind, polygon: [[x, y], ...]}, with parameters if its kind needs them.',
                             'zones', i)
                continue
            ring = z['polygon'] if isinstance(z['polygon'], list) else []
            if ring and ring[0] != ring[-1]:
                ring = ring + [ring[0]]
            zones.append({'name': z['name'], 'kind': z['kind'], 'parameters': z.get('parameters') or {},
                          'polygon': {'type': 'Polygon', 'coordinates': [ring]}, '_path': ('zones', i)})
        self.where = where
        return {'format': graph.FORMAT, 'nodes': nodes, 'edges': edges, 'zones': zones}


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _list(reader, data, key):
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        reader.problem(f'{key} is a list.', key)
        return []
    return value


def check(version, text):
    """{'errors': [{message, line}], 'warnings': [], 'graph': the document (for drawing) or None}. The text
    as it would be imported into the version: shape first, then everything apps.map.graph checks."""
    try:
        tree = yaml.compose(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, 'problem_mark', None) or getattr(exc, 'context_mark', None)
        message = ' '.join(str(p) for p in (getattr(exc, 'context', None), getattr(exc, 'problem', None)) if p)
        return {'errors': [{'message': f'Not valid YAML: {message or exc}', 'line': mark.line + 1 if mark else None}],
                'warnings': [], 'graph': None}
    data = yaml.safe_load(text) if tree is not None else {}
    if not isinstance(data, dict):
        return {'errors': [{'message': 'A route graph is a YAML mapping: nodes, edges and so on.', 'line': 1}],
                'warnings': [], 'graph': None}
    reader = _Reader(tree)
    document = reader.document(data)
    errors = list(reader.problems)
    kinds = dict(Station.objects.filter(floor_id=version.floor_id).values_list('name', 'kind'))
    for name, (path, kind) in reader.stations.items():
        if kind is not None and name in kinds and kinds[name] != kind:
            errors.append({'message': f'{name} is a {kinds[name]} station on this floor, not a {kind}.',
                           'line': _line_of(tree, path)})
    clean = _clean(document)
    for message in graph.problems(version, clean):
        errors.append(_placed(message, document, reader, tree))
    return {'errors': errors, 'warnings': [], 'graph': _drawable(clean) if errors else clean}


def _clean(document):
    return {**document, 'edges': [{k: v for k, v in e.items() if k != '_path'} for e in document['edges']],
            'zones': [{k: v for k, v in z.items() if k != '_path'} for z in document['zones']]}


def _drawable(document):
    keys = {n['key'] for n in document['nodes']}
    return {**document, 'edges': [e for e in document['edges'] if e['from'] in keys and e['to'] in keys
                                  and _is_number(e.get('width_m'))]}


def _placed(message, document, reader, tree):
    """graph's 'node 3: ...' made 'Node A: ...' at that node's line (its station's, for a station problem)."""
    import re
    m = re.match(r'^(node|edge|zone) (\d+): (.*)$', message)
    if not m:
        return {'message': message, 'line': None}
    section, i, rest = m.group(1), int(m.group(2)) - 1, m.group(3)
    if section == 'node':
        n = document['nodes'][i]
        path = reader.where.get(n['key'], ('nodes', n['key'])) if 'station' in rest else ('nodes', n['key'])
        return {'message': f'Node {n["key"]}: {rest}', 'line': _line_of(tree, path)}
    if section == 'edge':
        e = document['edges'][i]
        return {'message': f'Edge {e["from"]}-{e["to"]}: {rest}', 'line': _line_of(tree, e['_path'])}
    z = document['zones'][i]
    return {'message': f'Zone {z["name"]}: {rest}', 'line': _line_of(tree, z['_path'])}


def import_text(user, version, text, reason=''):
    """Imports the text into the draft (apps.map.services.import_graph, audited). Raises graph.GraphError with
    the editor's problems ({message, line}) if it has any."""
    from . import services
    found = check(version, text)
    if found['errors']:
        error = graph.GraphError([p['message'] for p in found['errors']])
        error.placed = found['errors']
        raise error
    return services.import_graph(user, version, found['graph'], reason)
