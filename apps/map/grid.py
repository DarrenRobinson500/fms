"""Occupancy grids: importing a ROS map_server map (a YAML file and a PGM or PNG image), storing it
normalised, and reading it back for the checks.

Import follows map_server's "trinary" rules: a pixel's occupancy probability is (255 - value) / 255
(value / 255 when `negate: 1`); above `occupied_thresh` it is occupied, below `free_thresh` free, and
otherwise unknown. Stored as an 8-bit PNG with map_server's own output values: 0 occupied, 254 free,
205 unknown. Row 0 of the image is the top; the YAML origin is the bottom-left cell's position."""
import hashlib
import io
import math

import numpy as np
import yaml
from PIL import Image, UnidentifiedImageError

OCCUPIED, FREE, UNKNOWN = 0, 254, 205
MAX_CELLS = 25_000_000  # 5000 x 5000: a 250 m square floor at 5 cm


class GridError(ValueError):
    """The grid files cannot be used; the message says why, for the person who uploaded them."""


def parse_yaml(text):
    """The map_server YAML's settings, checked. `image` is returned but the image is uploaded alongside."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise GridError(f'The YAML file cannot be read: {exc}')
    if not isinstance(data, dict):
        raise GridError('The YAML file must hold map settings (resolution, origin and so on).')
    try:
        resolution = float(data['resolution'])
    except (KeyError, TypeError, ValueError):
        raise GridError('The YAML file needs a resolution in metres per cell.')
    if not (math.isfinite(resolution) and 0 < resolution <= 1):
        raise GridError('Resolution must be more than 0 and at most 1 metre per cell.')
    origin = data.get('origin', [0, 0, 0])
    try:
        origin = [float(v) for v in origin]
    except (TypeError, ValueError):
        raise GridError('Origin must be a list: [x, y, yaw].')
    if len(origin) != 3 or not all(math.isfinite(v) for v in origin):
        raise GridError('Origin must be a list: [x, y, yaw].')
    mode = data.get('mode', 'trinary')
    if mode != 'trinary':
        raise GridError(f'Only trinary maps can be imported, not "{mode}".')
    try:
        occupied = float(data.get('occupied_thresh', 0.65))
        free = float(data.get('free_thresh', 0.196))
        negate = int(data.get('negate', 0))
    except (TypeError, ValueError):
        raise GridError('occupied_thresh and free_thresh must be numbers, and negate 0 or 1.')
    if not 0 <= free < occupied <= 1:
        raise GridError('Thresholds must satisfy 0 <= free_thresh < occupied_thresh <= 1.')
    if negate not in (0, 1):
        raise GridError('negate must be 0 or 1.')
    return {'image': data.get('image', ''), 'resolution': resolution, 'origin': origin,
            'occupied_thresh': occupied, 'free_thresh': free, 'negate': negate}


def normalise(yaml_text, image_bytes):
    """Reads the uploaded pair and returns what MapVersion stores: the normalised PNG's bytes, its sha256,
    resolution, origin, and size in cells."""
    settings = parse_yaml(yaml_text)
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            if img.width * img.height > MAX_CELLS:
                raise GridError(f'The image has {img.width} x {img.height} cells; at most {MAX_CELLS:,} can be imported.')
            pixels = np.asarray(img.convert('L'), dtype=np.float64)
    except (UnidentifiedImageError, OSError):
        raise GridError('The image cannot be read: upload the PGM or PNG the YAML file names.')
    if pixels.size == 0:
        raise GridError('The image is empty.')
    p = pixels / 255.0 if settings['negate'] else (255.0 - pixels) / 255.0
    out = np.full(pixels.shape, UNKNOWN, dtype=np.uint8)
    out[p > settings['occupied_thresh']] = OCCUPIED
    out[p < settings['free_thresh']] = FREE
    buf = io.BytesIO()
    Image.fromarray(out, mode='L').save(buf, format='PNG', optimize=True)
    png = buf.getvalue()
    height, width = out.shape
    return {'png': png, 'sha256': hashlib.sha256(png).hexdigest(), 'resolution_m': settings['resolution'],
            'origin_x_m': settings['origin'][0], 'origin_y_m': settings['origin'][1],
            'origin_theta_rad': settings['origin'][2], 'width_cells': width, 'height_cells': height}


class Grid:
    """A stored grid, for asking what is at a point of the site frame."""

    def __init__(self, cells, resolution, origin_x, origin_y, origin_theta):
        self.cells = cells
        self.resolution = resolution
        self.ox, self.oy = origin_x, origin_y
        self.cos, self.sin = math.cos(origin_theta), math.sin(origin_theta)
        self.height, self.width = cells.shape

    @classmethod
    def of(cls, version):
        """The version's grid, or None if it has none."""
        if not version.grid_image:
            return None
        with version.grid_image.open('rb') as f, Image.open(f) as img:
            cells = np.asarray(img.convert('L'), dtype=np.uint8)
        return cls(cells, version.resolution_m, version.origin_x_m, version.origin_y_m, version.origin_theta_rad)

    def cell(self, x, y):
        """(row, col) of the cell at site point (x, y), or None outside the grid."""
        dx, dy = x - self.ox, y - self.oy
        gx = (self.cos * dx + self.sin * dy) / self.resolution
        gy = (-self.sin * dx + self.cos * dy) / self.resolution
        col, from_bottom = math.floor(gx), math.floor(gy)
        if not (0 <= col < self.width and 0 <= from_bottom < self.height):
            return None
        return self.height - 1 - from_bottom, col

    def value(self, x, y):
        rc = self.cell(x, y)
        return None if rc is None else int(self.cells[rc])

    def occupied_along(self, x1, y1, x2, y2):
        """The first occupied point on the straight line between two site points, or None. Sampled every
        half a cell, so a wall one cell thick is not stepped over."""
        length = math.hypot(x2 - x1, y2 - y1)
        steps = max(1, math.ceil(length / (self.resolution / 2)))
        for i in range(steps + 1):
            t = i / steps
            x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
            if self.value(x, y) == OCCUPIED:
                return x, y
        return None
