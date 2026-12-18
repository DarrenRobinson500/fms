"""Comparing a re-scan with the map it started from (ICD Draft 6, Maps: Scanning a floor, Re-scanning a floor that
has a robot map; apps.map.scans).

A re-scan's robot starts localised on the floor's current map, so its grid is in that map's frame, give or take how
well it was localised: a degree of heading out moves a wall 0.3 m at 17 m (the blind test in Grid hall, 18 December
2026). So the scan is first lined up with the map (align): the small turn and shift, within MAX_TURN_DEG and
MAX_SHIFT_M, that bring the scan's walls closest to the map's. Then both grids are read cell for cell: the scan is
shrunk onto the current map's cells, a cell being a wall if any of the scan inside it is (a 5 cm wall line must not
fall between the samples of a 20 cm cell), else free if most of it was seen free; only where the scan saw is anything
compared, so a scan of part of a floor leaves the rest alone.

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

TOLERANCE_M = 0.2   # once lined up, a re-scan's walls are within about a map cell of the map's
MAX_TURN_DEG = 2.0
MAX_SHIFT_M = 0.4
FIT_CLIP_M = 0.5    # a scan wall further than this from any map wall (a real change) counts no more than this
FIT_STEP_M = 0.05   # the resolution walls are fitted at
FREE_SHARE_NUM, FREE_SHARE_DEN = 1, 2   # at least half of a map cell seen free, for a finer scan to call it free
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


def _read_at(cells, meta, x, y):
    """cells (with meta) at site points x, y (arrays): the cell each falls in, UNKNOWN outside the grid."""
    dx, dy = x - meta['origin_x_m'], y - meta['origin_y_m']
    c, s = math.cos(meta['origin_theta_rad']), math.sin(meta['origin_theta_rad'])
    res = meta['resolution_m']
    col = np.floor((c * dx + s * dy) / res).astype(np.int64)
    from_bottom = np.floor((-s * dx + c * dy) / res).astype(np.int64)
    h, w = cells.shape
    inside = (col >= 0) & (col < w) & (from_bottom >= 0) & (from_bottom < h)
    out = np.full(x.shape, UNKNOWN, dtype=np.uint8)
    out[inside] = cells[h - 1 - from_bottom[inside], col[inside]]
    return out


def resample(cells, meta, onto):
    """cells (with meta) onto onto's cells. Where cells are finer, each of onto's cells is read at n x n points
    across it, n enough to land in every fine cell: a wall if any point is, else free if FREE_SHARE of it was seen
    free, else UNKNOWN (a map wall glimpsed past its edge is not a wall gone)."""
    n = max(1, math.ceil(onto['resolution_m'] / meta['resolution_m'] - 1e-9))
    if n == 1:
        x, y = _centres(onto)
        return _read_at(cells, meta, x, y)
    res = onto['resolution_m']
    c, s = math.cos(onto['origin_theta_rad']), math.sin(onto['origin_theta_rad'])
    shape = (onto['height_cells'], onto['width_cells'])
    wall, free = np.zeros(shape, bool), np.zeros(shape, np.int64)
    x0, y0 = _centres(onto)
    for i in range(n):
        for j in range(n):
            ox, oy = ((i + 0.5) / n - 0.5) * res, ((j + 0.5) / n - 0.5) * res
            got = _read_at(cells, meta, x0 + c * ox - s * oy, y0 + s * ox + c * oy)
            wall |= got == OCCUPIED
            free += got == FREE
    out = np.full(shape, UNKNOWN, dtype=np.uint8)
    out[free * FREE_SHARE_DEN >= n * n * FREE_SHARE_NUM] = FREE
    out[wall] = OCCUPIED
    return out


def _turned(meta, turn_rad, pivot, shift):
    """meta with its grid turned by turn_rad about pivot (x, y) and then moved by shift (dx, dy)."""
    c, s = math.cos(turn_rad), math.sin(turn_rad)
    ox, oy = meta['origin_x_m'] - pivot[0], meta['origin_y_m'] - pivot[1]
    return {**meta, 'origin_x_m': pivot[0] + c * ox - s * oy + shift[0],
            'origin_y_m': pivot[1] + s * ox + c * oy + shift[1],
            'origin_theta_rad': meta['origin_theta_rad'] + turn_rad}


def align(base_cells, base_meta, scan_cells, scan_meta):
    """The scan's meta turned and shifted to fit the map best, and the fit: {turn_deg, shift_m: [dx, dy], before_m,
    after_m}, the mean distance from a scan wall to the nearest map wall before and after (each capped at FIT_CLIP_M,
    so walls really added or gone pull no harder than that). Turns about the middle of the scan's walls, within
    MAX_TURN_DEG and MAX_SHIFT_M; the smallest move wins a tie. None for the fit if either grid has too few walls."""
    rows, cols = np.nonzero(scan_cells == OCCUPIED)
    if len(rows) < 50 or np.count_nonzero(base_cells == OCCUPIED) < 20:
        return scan_meta, None
    if len(rows) > 20000:   # enough to fit by
        keep = np.linspace(0, len(rows) - 1, 20000).astype(np.int64)
        rows, cols = rows[keep], cols[keep]
    sx, sy = _centres(scan_meta)
    px, py = sx[rows, cols], sy[rows, cols]
    pivot = (float(px.mean()), float(py.mean()))
    # Distance to the nearest map wall, on a FIT_STEP_M grid over the map, by growing the walls a step at a time.
    up = max(1, round(base_meta['resolution_m'] / FIT_STEP_M))
    step = base_meta['resolution_m'] / up
    walls = np.kron(base_cells == OCCUPIED, np.ones((up, up), bool))
    clip = math.ceil(FIT_CLIP_M / step)
    dist = np.full(walls.shape, clip * step)
    grown = walls
    for i in range(clip):
        dist[grown & (dist == clip * step)] = i * step
        grown = dilate(grown, 1)
    fine = {**base_meta, 'resolution_m': step, 'width_cells': walls.shape[1], 'height_cells': walls.shape[0]}

    def cost(turn, dx, dy):
        c, s = math.cos(turn), math.sin(turn)
        x = pivot[0] + c * (px - pivot[0]) - s * (py - pivot[1]) + dx
        y = pivot[1] + s * (px - pivot[0]) + c * (py - pivot[1]) + dy
        bx, by = x - fine['origin_x_m'], y - fine['origin_y_m']
        bc, bs = math.cos(fine['origin_theta_rad']), math.sin(fine['origin_theta_rad'])
        col = np.floor((bc * bx + bs * by) / step).astype(np.int64)
        row = fine['height_cells'] - 1 - np.floor((-bs * bx + bc * by) / step).astype(np.int64)
        inside = (col >= 0) & (col < fine['width_cells']) & (row >= 0) & (row < fine['height_cells'])
        d = np.full(len(x), clip * step)
        d[inside] = dist[row[inside], col[inside]]
        return float(d.mean()) + 1e-4 * (abs(math.degrees(turn)) + math.hypot(dx, dy))   # the smallest move wins a tie

    best = (cost(0, 0, 0), 0.0, 0.0, 0.0)
    before = best[0]
    for span_t, t_step, span_s, s_step in ((MAX_TURN_DEG, 0.25, MAX_SHIFT_M, 0.1), (0.25, 0.05, 0.1, 0.025)):
        t0, x0, y0 = best[1], best[2], best[3]   # coarse over the whole range, then fine about the best so far
        for t in np.arange(-span_t, span_t + 1e-9, t_step):
            turn = math.radians(t) + t0
            if abs(math.degrees(turn)) > MAX_TURN_DEG + 1e-9:
                continue
            for dx in np.arange(-span_s, span_s + 1e-9, s_step):
                for dy in np.arange(-span_s, span_s + 1e-9, s_step):
                    if abs(dx + x0) > MAX_SHIFT_M + 1e-9 or abs(dy + y0) > MAX_SHIFT_M + 1e-9:
                        continue
                    got = cost(turn, dx + x0, dy + y0)
                    if got < best[0]:
                        best = (got, turn, dx + x0, dy + y0)
    _, turn, dx, dy = best
    after = best[0] - 1e-4 * (abs(math.degrees(turn)) + math.hypot(dx, dy))
    fit = {'turn_deg': round(math.degrees(turn), 2), 'shift_m': [round(float(dx), 3), round(float(dy), 3)],
           'before_m': round(before, 3), 'after_m': round(after, 3)}
    return _turned(scan_meta, turn, pivot, (dx, dy)), fit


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
    scan_meta, fit = align(base_cells, base_meta, scan_cells, scan_meta)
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
               'dropped': dropped, 'aligned': fit}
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
