"""A small floor for map tests: 10 m x 6 m at 0.1 m a cell, walls round the edge and one wall across the
middle from x = 5 m, y = 0 to 4 m (so there is a gap at the top, y 4 to 6 m).

    y=6 +----------------------------------+
        |  C . . . . . . . D               |   top corridor, through the gap
        |          |                       |
        |  A . . . | . . . B               |   A-B would cross the wall
    y=0 +----------------------------------+
        x=0       x=5                    x=10
"""
import io

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.map import services
from apps.site.models import Floor, Site, Station

RESOLUTION = 0.1
WIDTH, HEIGHT = 100, 60


def pgm(width=WIDTH, height=HEIGHT, walls=True):
    """A ROS-style PGM: 254 free, 0 occupied (as map_saver writes them)."""
    rows = [[254] * width for _ in range(height)]
    if walls:
        for r in range(height):
            for c in range(width):
                from_bottom = height - 1 - r
                edge = r in (0, height - 1) or c in (0, width - 1)
                middle = c == 50 and from_bottom < 40
                if edge or middle:
                    rows[r][c] = 0
    buf = io.BytesIO()
    buf.write(f'P5\n{width} {height}\n255\n'.encode())
    buf.write(bytes(v for row in rows for v in row))
    return buf.getvalue()


def ros_yaml(resolution=RESOLUTION, origin=(0.0, 0.0, 0.0), **extra):
    lines = ['image: floor.pgm', f'resolution: {resolution}', f'origin: [{origin[0]}, {origin[1]}, {origin[2]}]',
             'negate: 0', 'occupied_thresh: 0.65', 'free_thresh: 0.196']
    lines += [f'{k}: {v}' for k, v in extra.items()]
    return '\n'.join(lines) + '\n'


def upload_files(yaml_text=None, image=None):
    return {'yaml': SimpleUploadedFile('floor.yaml', (yaml_text or ros_yaml()).encode()),
            'image': SimpleUploadedFile('floor.pgm', image or pgm())}


def make_floor():
    site = Site.objects.create(name='Hospital')
    floor = Floor.objects.create(site=site, name='Ground', level=0)
    stations = {name: Station.objects.create(floor=floor, name=name, kind='pickup', x_m=x, y_m=y)
                for name, x, y in [('Pharmacy', 1, 1), ('Ward 3', 8, 1)]}
    return floor, stations


def graph_document(*, narrow_to_ward=False, zones=()):
    """A good graph round the wall: A (Pharmacy) up to C, along the top to D, down to B (Ward 3).
    narrow_to_ward makes the D-B edge 0.7 m wide."""
    return {
        'format': 'fleet-route-graph/1',
        'nodes': [
            {'key': 'A', 'x_m': 1.0, 'y_m': 1.0, 'kind': 'station', 'station': 'Pharmacy'},
            {'key': 'C', 'x_m': 1.0, 'y_m': 5.0},
            {'key': 'D', 'x_m': 8.0, 'y_m': 5.0},
            {'key': 'B', 'x_m': 8.0, 'y_m': 1.0, 'kind': 'station', 'station': 'Ward 3'},
        ],
        'edges': [
            {'from': 'A', 'to': 'C', 'width_m': 1.5},
            {'from': 'C', 'to': 'D', 'width_m': 1.5, 'max_speed_mps': 1.2},
            {'from': 'D', 'to': 'B', 'width_m': 0.7 if narrow_to_ward else 1.5},
        ],
        'zones': list(zones),
    }


def square(x1, y1, x2, y2):
    return {'type': 'Polygon', 'coordinates': [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}


def published_version(user, floor, document=None, reason='first map'):
    """A draft from the test floor's grid with the graph, published by `user` (not recorded as an editor,
    so zones are no bar)."""
    version = services.create_from_grid(None, floor, ros_yaml(), pgm(), reason)
    services.import_graph(None, version, document or graph_document())
    return services.publish(user, version, acknowledge_warnings=True, reason=reason)
