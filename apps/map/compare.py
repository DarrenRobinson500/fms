"""Comparing a re-scan with the map it started from (ICD Draft 6, Maps: Scanning a floor, Re-scanning a floor that
has a robot map; apps.map.scans).

A re-scan's robot starts localised on the floor's current map, so its grid is in that map's frame. Both grids are
read cell for cell: the scan is resampled onto the current map's cells (nearest cell), and only where the scan saw
(free or occupied) is anything compared, so a scan of part of a floor leaves the rest alone.

    added    the map has it free, the scan has it occupied: a new wall or object
    removed  the map has it occupied, the scan has it free: a wall or object gone

Two grids of the same walls never agree to the cell (a wall comes out a cell thicker or thinner, a robot localises a
decimetre off, a degree turned), so a cell counts only if the other grid has no wall within TOLERANCE_M of it. Changed cells
within GROUP_M of each other are one difference; one smaller than MIN_AREA_M2 is taken as noise. Each difference lists
the route graph edges and nodes it comes within CLEARANCE_M of, so a person sees what it would block.

Applying writes the current map's cells with the accepted differences: added cells occupied, removed cells free. Plain
numpy, no scipy (CONVENTIONS 43)."""
import io
import math

import numpy as np
from PIL import Image

from .grid import FREE, OCCUPIED, UNKNOWN

TOLERANCE_M = 0.2   # a re-scan lines up within about 0.15 m and 1 degree (Nitro's Gazebo runs, 18 December 2026)
GROUP_M = 0.3
MIN_AREA_M2 = 0.02
CLEARANCE_M = 0.4
NODE_NEAR_M = 0.5
MAX_DIFFERENCES = 200
KINDS = {'added': 'New wall or object', 'removed': 'Wall or object gone'}


def read_png(data):
    with Image.open(io.BytesIO(data)) as img:
        return np.asarray(img.convert('L'), dtype=np.uint8)


def png_bytes(cells, mode='L'):
    buf = io.BytesIO()
    Image.fromarray(cells, mode=mode).save(buf, format='PNG', optimize=True)
    return buf.getvalue()


def _centres(meta):
    """Site x and y of every cell's centre (row 0 at the top), as two arrays of the grid's shape."""
    h, w, res = meta['height_cells'], meta['width_cells'], meta['resolution_m']
    gx = (np.arange(w) + 0.5) * res
    gy = (h - 1 - np.arange(h) + 0.5) * res
    gx, gy = np.meshgrid(gx, gy)
    c, s = math.cos(meta['origin_theta_rad']), math.sin(meta['origin_theta_rad'])
    return meta['origin_x_m'] + c * gx - s * gy, meta['origin_y_m'] + s * gx + c * gy


def resample(cells, meta, onto):
    """cells (with meta) read at the centre of each of onto's cells: nearest cell, UNKNOWN outside it."""
    x, y = _centres(onto)
    dx, dy = x - meta['origin_x_m'], y - meta['origin_y_m']
    c, s = math.cos(meta['origin_theta_rad']), math.sin(meta['origin_theta_rad'])
    res = meta['resolution_m']
    col = np.floor((c * dx + s * dy) / res).astype(np.int64)
    from_bottom = np.floor((-s * dx + c * dy) / res).astype(np.int64)
    h, w = cells.shape
    inside = (col >= 0) & (col < w) & (from_bottom >= 0) & (from_bottom < h)
    out = np.full((onto['height_cells'], onto['width_cells']), UNKNOWN, dtype=np.uint8)
    out[inside] = cells[h - 1 - from_bottom[inside], col[inside]]
    return out


def dilate(mask, k):
    """mask grown by k cells each way (a square), by shifting: no scipy."""
    if k <= 0:
        return mask.copy()
    out = mask.copy()
    h, w = mask.shape
    for dr in range(-k, k + 1):
        for dc in range(-k, k + 1):
            if dr == 0 and dc == 0:
                continue
            src = mask[max(0, -dr):h - max(0, dr), max(0, -dc):w - max(0, dc)]
            out[max(0, dr):h - max(0, -dr), max(0, dc):w - max(0, -dc)] |= src
    return out


def _groups(mask, reach):
    """The cells of mask in groups: cells within `reach` cells of each other are one group. [[(row, col)], ...]."""
    left = set(zip(*np.nonzero(mask)))
    left = {(int(r), int(c)) for r, c in left}
    groups = []
    while left:
        seed = left.pop()
        group, todo = [seed], [seed]
        while todo:
            r, c = todo.pop()
            for dr in range(-reach, reach + 1):
                for dc in range(-reach, reach + 1):
                    n = (r + dr, c + dc)
                    if n in left:
                        left.remove(n)
                        group.append(n)
                        todo.append(n)
        groups.append(group)
    return groups


def _site(meta, r, c):
    """Site x, y of cell (row, col)'s centre."""
    res = meta['resolution_m']
    gx, gy = (c + 0.5) * res, (meta['height_cells'] - 1 - r + 0.5) * res
    co, si = math.cos(meta['origin_theta_rad']), math.sin(meta['origin_theta_rad'])
    return meta['origin_x_m'] + co * gx - si * gy, meta['origin_y_m'] + si * gx + co * gy


def _touches(cells, meta, nodes, edges):
    """Edge and node keys within reach of the difference's cells: [['A', 'B'], ...], ['A', ...]."""
    points = np.array([_site(meta, r, c) for r, c in cells])
    near_nodes = sorted(k for k, (x, y) in nodes.items()
                        if np.min(np.hypot(points[:, 0] - x, points[:, 1] - y)) <= NODE_NEAR_M)
    near_edges = []
    for a, b in edges:
        (ax, ay), (bx, by) = nodes[a], nodes[b]
        vx, vy = bx - ax, by - ay
        length2 = vx * vx + vy * vy
        t = np.zeros(len(points)) if length2 == 0 else np.clip(
            ((points[:, 0] - ax) * vx + (points[:, 1] - ay) * vy) / length2, 0, 1)
        d = np.hypot(points[:, 0] - (ax + t * vx), points[:, 1] - (ay + t * vy))
        if np.min(d) <= CLEARANCE_M:
            near_edges.append([a, b])
    return sorted(near_edges), near_nodes


def compare(base_cells, base_meta, scan_cells, scan_meta, nodes=None, edges=()):
    """The differences between the map (base) and a re-scan of it, and a summary. nodes: {key: (x, y)}; edges: [(a,
    b)], the route graph whose edges and nodes each difference comes near."""
    res = base_meta['resolution_m']
    scan = resample(scan_cells, scan_meta, base_meta)
    k = max(1, math.ceil(TOLERANCE_M / res - 1e-9))
    base_wall, scan_wall = base_cells == OCCUPIED, scan == OCCUPIED
    masks = {'added': (base_cells == FREE) & scan_wall & ~dilate(base_wall, k),
             'removed': base_wall & (scan == FREE) & ~dilate(scan_wall, k)}
    min_cells = max(3, math.ceil(MIN_AREA_M2 / (res * res) - 1e-9))
    reach = max(1, math.ceil(GROUP_M / res - 1e-9))
    found = []
    for kind, mask in masks.items():
        for group in _groups(mask, reach):
            if len(group) >= min_cells:
                found.append((kind, group))
    found.sort(key=lambda f: -len(f[1]))
    dropped = max(0, len(found) - MAX_DIFFERENCES)
    differences = []
    for i, (kind, group) in enumerate(sorted(found[:MAX_DIFFERENCES], key=lambda f: min(f[1]))):
        points = [_site(base_meta, r, c) for r, c in group]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        near_edges, near_nodes = _touches(group, base_meta, nodes or {}, edges) if nodes else ([], [])
        differences.append({
            'id': i + 1, 'kind': kind, 'label': KINDS[kind], 'cells': [list(rc) for rc in sorted(group)],
            'area_m2': round(len(group) * res * res, 3),
            'centre': [round(sum(xs) / len(xs), 2), round(sum(ys) / len(ys), 2)],
            'box': [round(min(xs) - res / 2, 2), round(min(ys) - res / 2, 2), round(max(xs) + res / 2, 2),
                    round(max(ys) + res / 2, 2)],
            'edges': near_edges, 'nodes': near_nodes, 'decision': 'pending'})
    seen = scan != UNKNOWN
    known = base_cells != UNKNOWN
    outside = _outside_m2(scan_cells, scan_meta, base_meta)
    summary = {'compared_m2': round(float(np.count_nonzero(seen & known)) * res * res, 1),
               'new_area_m2': round(float(np.count_nonzero(seen & ~known)) * res * res + outside, 1),
               'dropped': dropped}
    return differences, summary


def _outside_m2(scan_cells, scan_meta, base_meta):
    """Area the scan saw beyond the map's edges, which a re-scan cannot add (roughly: by cell centres)."""
    seen = scan_cells != UNKNOWN
    if not seen.any():
        return 0.0
    x, y = _centres(scan_meta)
    dx, dy = x - base_meta['origin_x_m'], y - base_meta['origin_y_m']
    c, s = math.cos(base_meta['origin_theta_rad']), math.sin(base_meta['origin_theta_rad'])
    res = base_meta['resolution_m']
    col = np.floor((c * dx + s * dy) / res)
    row = np.floor((-s * dx + c * dy) / res)
    outside = (col < 0) | (col >= base_meta['width_cells']) | (row < 0) | (row >= base_meta['height_cells'])
    return round(float(np.count_nonzero(seen & outside)) * scan_meta['resolution_m'] ** 2, 1)


def apply(base_cells, differences):
    """The map's cells with the accepted differences written in."""
    out = base_cells.copy()
    for d in differences:
        if d['decision'] != 'accepted':
            continue
        rows, cols = zip(*d['cells'])
        out[list(rows), list(cols)] = OCCUPIED if d['kind'] == 'added' else FREE
    return out


def overlay(shape, differences):
    """An RGBA picture the size of the map: each difference's cells in its colour (added red, removed blue; faint
    once rejected), the rest clear. For drawing over the map."""
    out = np.zeros((*shape, 4), dtype=np.uint8)
    colours = {('added', False): (220, 38, 38, 230), ('removed', False): (37, 99, 235, 230),
               ('added', True): (220, 38, 38, 70), ('removed', True): (37, 99, 235, 70)}
    for d in differences:
        rows, cols = zip(*d['cells'])
        out[list(rows), list(cols)] = colours[(d['kind'], d['decision'] == 'rejected')]
    return png_bytes(out, mode='RGBA')


def grid_yaml(meta, note=''):
    """map_server YAML for a grid stored as the FMS stores it (0 occupied, 254 free, 205 unknown)."""
    return (f'image: grid.png\nresolution: {meta["resolution_m"]}\n'
            f'origin: [{meta["origin_x_m"]}, {meta["origin_y_m"]}, {meta["origin_theta_rad"]}]\n'
            f'negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\nmode: trinary\n' + (f'# {note}\n' if note else ''))
