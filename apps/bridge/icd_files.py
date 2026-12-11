"""What the FMS publishes beside each ICD version (DOC-0002, JSON Schemas and The map package): a JSON Schema
for every message both ways, generated from the message models in vda5050.py, and map hash test vectors:
packages with the JSON text their mapHash is taken over and the expected hash.

`manage.py icd_files` writes them under docs/icd/; a test fails when the committed files differ from what
the models and the hash produce now, so they cannot drift from the FMS."""
import base64
import hashlib
import json
from pathlib import Path

from django.conf import settings

from apps.map.services import hash_text

from . import vda5050

ROOT = Path(settings.BASE_DIR) / 'docs' / 'icd'

# A 1 x 1 white PNG: the smallest real grid, so a robot team can check grid_sha256 from the bytes as well.
ONE_CELL_PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEANl9ngAAAAABJRU5ErkJggg==')


def _node(key, x, y, kind='waypoint', station=None):
    return {'key': key, 'x_m': x, 'y_m': y, 'kind': kind, 'station': station}


def _edge(a, b, width=1.2, speed=1.0, one_way=False):
    return {'from': a, 'to': b, 'width_m': width, 'max_speed_mps': speed, 'one_way': one_way}


def _graph(nodes, edges, zones=(), stations=None):
    doc = {'format': 'fleet-route-graph/1', 'nodes': nodes, 'edges': edges, 'zones': list(zones)}
    if stations is not None:
        doc['stations'] = stations
    return doc


# Each case shows one thing a hand-written encoder gets wrong.
CASES = [
    ('minimal', 'Two waypoints and one edge, no zones, no stations.', 0.05, [0.0, 0.0, 0.0],
     _graph([_node('A', 0.0, 0.0), _node('B', 5.0, 0.0)], [_edge('A', 'B')])),
    ('floats', 'Floats as Python repr: 0.1 stays 0.1, 1e-05 and 12345678.9 as written, -0.0 kept, whole numbers '
     'as 5.0 not 5.', 0.025, [-12.5, 0.1, -0.0],
     _graph([_node('A', 0.1, 1e-05), _node('B', 12345678.9, -3.0)], [_edge('A', 'B', 0.9, 0.3, True)])),
    ('stations_unicode', 'Stations with docking poses; a non-ASCII name escaped as \\uXXXX; null for a node '
     'without a station; keys sorted at every level.', 0.05, [1.0, 2.0, 1.5707963267948966],
     _graph([_node('C1', 2.0, 3.0, 'station', 'Charger 1'), _node('P', 8.0, 3.0, 'station', 'Pharmacy é'),
             _node('W', 5.0, 3.0)],
            [_edge('C1', 'W'), _edge('W', 'P', 1.5, 0.8)],
            stations=[{'name': 'Charger 1', 'kind': 'charger', 'node': 'C1', 'x_m': 2.0, 'y_m': 2.6,
                       'theta_rad': -1.5707963267948966},
                      {'name': 'Pharmacy é', 'kind': 'pickup', 'node': 'P', 'x_m': 8.0, 'y_m': 3.4,
                       'theta_rad': 3.141592653589793}])),
    ('zones', 'Zones with GeoJSON polygons (lists of [x, y]) and parameters, in name order.', 0.05,
     [0.0, 0.0, 0.0],
     _graph([_node('A', 0.0, 0.0), _node('B', 10.0, 0.0)], [_edge('A', 'B')],
            zones=[{'name': 'Lobby', 'kind': 'slow', 'parameters': {'max_speed_mps': 0.5},
                    'polygon': {'type': 'Polygon', 'coordinates': [[[1.0, -1.0], [4.0, -1.0], [4.0, 1.0],
                                                                    [1.0, 1.0], [1.0, -1.0]]]}},
                   {'name': 'Theatre', 'kind': 'keep_out', 'parameters': {},
                    'polygon': {'type': 'Polygon', 'coordinates': [[[6.0, 2.0], [9.0, 2.0], [9.0, 5.0],
                                                                    [6.0, 2.0]]]}}])),
]


def hash_vectors():
    grid_sha256 = hashlib.sha256(ONE_CELL_PNG).hexdigest()
    vectors = []
    for name, note, resolution, origin, graph in CASES:
        text = hash_text(grid_sha256, resolution, origin, graph)
        vectors.append({'name': name, 'note': note,
                        'package': {'grid': {'png_base64': base64.b64encode(ONE_CELL_PNG).decode(),
                                             'resolution_m': resolution, 'origin': origin},
                                    'graph': graph},
                        'grid_sha256': grid_sha256, 'hash_text': text,
                        'mapHash': hashlib.sha256(text.encode()).hexdigest()})
    return {'about': 'mapHash = SHA-256 (hex) of hash_text, the UTF-8 bytes of json.dumps({"grid_sha256", '
                     '"resolution_m", "origin", "graph"}, sort_keys=True) with Python\'s defaults: separators '
                     '", " and ": ", ensure_ascii, floats as repr. grid_sha256 = SHA-256 (hex) of the PNG bytes.',
            'vectors': vectors}


def schemas():
    """{file name: schema}: one per message, both ways, by its topic name."""
    out = {}
    for direction, models in (('robot-to-fms', {**vda5050.INBOUND, **vda5050.CUSTOM_INBOUND}),
                              ('fms-to-robot', vda5050.OUTBOUND)):
        for topic, model in models.items():
            schema = model.model_json_schema()
            schema['$schema'] = 'https://json-schema.org/draft/2020-12/schema'
            # Absolute: jsonschema before 4.18 (Ubuntu 24.04's, so ROS colcon test) resolves #/$defs references
            # against $id, and fails with a relative one such as robot-to-fms/state.schema.json.
            schema['$id'] = f'urn:fleet:icd:{direction}:{topic}'
            out[f'schemas/{direction}/{topic}.schema.json'] = schema
    return out


def files():
    """{path under docs/icd: text}."""
    dump = lambda doc: json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + '\n'  # noqa: E731
    out = {path: dump(doc) for path, doc in schemas().items()}
    out['map-hash-vectors.json'] = dump(hash_vectors())
    return out


def write(root=ROOT):
    for path, text in files().items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8', newline='\n')
    return sorted(files())
