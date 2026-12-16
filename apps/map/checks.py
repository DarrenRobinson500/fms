"""Checks run on a map version before it may be published (build spec S2: graph connectivity, edge width
against each robot model).

Each finding is {"level", "code", "message", "refs"}:
- error: the version cannot be published until it is fixed.
- warning: may be published, but only by someone who says they have read it (acknowledge_warnings).
- info: for knowing, such as which edges a robot model cannot use.

Per robot model (FMS-MAP-06) an edge narrower than the model's min_run_width_m is left out, and a station
that model then cannot reach from the rest of the stations (or cannot get back from) is flagged."""
import math

import networkx as nx
from shapely.geometry import LineString, Point, shape

from apps.robot.models import RobotModel
from apps.site.models import Station

from .graph import polygon_problem, zone_parameters_problem
from .grid import OCCUPIED, Grid
from .models import MapZone

ERROR, WARNING, INFO = 'error', 'warning', 'info'
STATION_OFF_M = 0.5   # a station further than this from its node is likely a mistake: robots dock at the station's own position


def _finding(level, code, message, refs=None):
    return {'level': level, 'code': code, 'message': message, 'refs': refs or {}}


def _digraph(nodes, edges, min_width=0.0):
    g = nx.DiGraph()
    g.add_nodes_from(n.pk for n in nodes)
    for e in edges:
        if e.width_m < min_width:
            continue
        g.add_edge(e.from_node_id, e.to_node_id)
        if not e.one_way:
            g.add_edge(e.to_node_id, e.from_node_id)
    return g


def _main_component(g, station_ids):
    """The strongly connected part holding the most stations (then the most nodes): where robots work.
    A station outside it cannot be reached from the others, or cannot get back to them."""
    comps = list(nx.strongly_connected_components(g))
    if not comps:
        return set()
    return max(comps, key=lambda c: (len(c & station_ids), len(c)))


def run(version):
    findings = []
    nodes = list(version.nodes.select_related('station'))
    edges = list(version.edges.all())
    zones = list(version.zones.all())
    by_id = {n.pk: n for n in nodes}

    # The grid.
    grid = Grid.of(version)
    if grid is None:
        findings.append(_finding(ERROR, 'no_grid', 'No robot scan yet: scan this floor with a robot, or upload a scan.'))
    if not nodes:
        findings.append(_finding(ERROR, 'no_nodes', 'The route graph has no nodes.'))

    # Nodes and edges against the grid.
    for n in nodes:
        if n.station_id and n.station.floor_id != version.floor_id:
            findings.append(_finding(ERROR, 'station_wrong_floor',
                                     f'Node {n.key} is at station {n.station.name}, which is on another floor.',
                                     {'nodes': [n.key]}))
        if grid is None:
            continue
        value = grid.value(n.x_m, n.y_m)
        if value is None:
            findings.append(_finding(ERROR, 'node_outside_grid', f'Node {n.key} is outside the grid.', {'nodes': [n.key]}))
        elif value == OCCUPIED:
            findings.append(_finding(WARNING, 'node_occupied', f'Node {n.key} is on an occupied cell.', {'nodes': [n.key]}))
    for e in edges:
        a, b = by_id[e.from_node_id], by_id[e.to_node_id]
        label = f'{a.key}-{b.key}'
        if e.length_m <= 1e-6:
            findings.append(_finding(ERROR, 'zero_length_edge', f'Edge {label} has no length: its nodes are in the same place.',
                                     {'edges': [label]}))
            continue
        if grid is not None and grid.cell(a.x_m, a.y_m) and grid.cell(b.x_m, b.y_m):
            hit = grid.occupied_along(a.x_m, a.y_m, b.x_m, b.y_m)
            if hit:
                findings.append(_finding(WARNING, 'edge_occupied',
                                         f'Edge {label} crosses an occupied cell near ({hit[0]:.2f}, {hit[1]:.2f}).',
                                         {'edges': [label]}))

    # Zones.
    keep_out = []
    for z in zones:
        bad = polygon_problem(z.polygon) or zone_parameters_problem(z.kind, z.parameters)
        if bad:
            findings.append(_finding(ERROR, 'invalid_zone', f'Zone {z.name}: {bad}.', {'zones': [z.name]}))
        elif z.kind == MapZone.Kind.KEEP_OUT:
            keep_out.append((z, shape(z.polygon)))
    for z, poly in keep_out:
        # Robots drive in lanes either side of a two-way edge's centre line (traffic/graph.py), and anywhere
        # in an edge's width to get round things, so a zone over any of the width is in their way, not only
        # one over the centre line.
        inside = [n.key for n in nodes if poly.covers(Point(n.x_m, n.y_m))]
        crossing, beside = [], []
        for e in edges:
            a, b = by_id[e.from_node_id], by_id[e.to_node_id]
            if e.length_m <= 1e-6:
                continue
            line = LineString([(a.x_m, a.y_m), (b.x_m, b.y_m)])
            if line.intersects(poly):
                crossing.append(f'{a.key}-{b.key}')
            elif line.buffer(e.width_m / 2, cap_style=2).intersects(poly):
                beside.append(f'{a.key}-{b.key}')
        if inside or crossing or beside:
            more = (f', and {len(beside)} more edge(s) whose width it covers part of '
                    f'({", ".join(beside)}): robots driving in a lane there would run into it') if beside else ''
            findings.append(_finding(WARNING, 'keep_out_crossed',
                                     f'Keep-out zone {z.name} has route graph in it: '
                                     f'{len(inside)} node(s) and {len(crossing)} edge(s){more}.',
                                     {'zones': [z.name], 'nodes': inside, 'edges': crossing + beside}))

    # The whole graph.
    if nodes:
        g = _digraph(nodes, edges)
        if not nx.is_strongly_connected(g):
            parts = nx.number_strongly_connected_components(g)
            findings.append(_finding(WARNING, 'not_connected',
                                     f'The route graph is in {parts} parts that robots cannot drive between both ways.'))

    # Stations.
    station_nodes = {n.station_id: n for n in nodes if n.station_id}
    off_graph = [s.name for s in Station.objects.filter(floor_id=version.floor_id, is_active=True)
                 if s.pk not in station_nodes]
    if off_graph:
        findings.append(_finding(WARNING, 'station_not_on_graph',
                                 f'{len(off_graph)} active station(s) have no node: {", ".join(sorted(off_graph))}.',
                                 {'stations': sorted(off_graph)}))

    for n in station_nodes.values():
        off = math.hypot(n.station.x_m - n.x_m, n.station.y_m - n.y_m)
        if off > STATION_OFF_M:
            findings.append(_finding(WARNING, 'station_off_node',
                                     f'Station {n.station.name} is {off:.1f} m from its node {n.key}.',
                                     {'nodes': [n.key], 'stations': [n.station.name]}))

    # Per robot model (FMS-MAP-06).
    models = list(RobotModel.objects.all())
    if not models and nodes:
        findings.append(_finding(INFO, 'no_robot_models', 'There are no robot models yet, so no per-model checks were made.'))
    station_node_ids = {n.pk for n in station_nodes.values()}
    for model in models:
        too_narrow = []
        for e in edges:
            if e.width_m < model.min_run_width_m:
                too_narrow.append(f'{by_id[e.from_node_id].key}-{by_id[e.to_node_id].key}')
        if too_narrow:
            findings.append(_finding(INFO, 'edges_too_narrow',
                                     f'{model.name} cannot use {len(too_narrow)} edge(s) narrower than '
                                     f'{model.min_run_width_m:g} m.',
                                     {'robot_model': model.name, 'edges': too_narrow}))
        if len(station_node_ids) < 1 or not nodes:
            continue
        g = _digraph(nodes, edges, min_width=model.min_run_width_m)
        main = _main_component(g, station_node_ids)
        unreachable = sorted(by_id[i].station.name for i in station_node_ids - main)
        if unreachable and len(station_node_ids) > 1:
            findings.append(_finding(WARNING, 'station_unreachable',
                                     f'{model.name} cannot reach {", ".join(unreachable)} from the other stations '
                                     f'and back.',
                                     {'robot_model': model.name, 'stations': unreachable}))
    order = {ERROR: 0, WARNING: 1, INFO: 2}
    return sorted(findings, key=lambda f: order[f['level']])


def summary(findings):
    return {level: sum(1 for f in findings if f['level'] == level) for level in (ERROR, WARNING, INFO)}


def edge_length(a, b):
    return math.hypot(b.x_m - a.x_m, b.y_m - a.y_m)
