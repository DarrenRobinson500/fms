"""The route graph as traffic sees it (FMS spec 9): the resources robots reserve, and where they may stop.

Resources, each held by at most one robot:

- a node, `n:<key>`: one robot at a node at a time (junctions, stations: single file);
- a lane of a node in an aisle, `n:<key><<from>`: a waypoint with two neighbours, both by two-way paths wide
  enough to pass on, has a lane each way, named by the neighbour a robot comes from. Robots keep left, so two
  going opposite ways pass each other there (and on the paths between such points); robots going the same
  way follow one another;
- a direction of an edge, `e:<a>><b>`: one robot on it at a time in that direction, so robots keep a node
  apart. On an edge wide enough to pass, the two directions are separate resources;
- a corridor, `c:<id>`: a run of two-way edges too narrow to pass on (narrower than PASSING twice the widest
  robot plus PASSING_CLEARANCE_M), joined through nodes with nothing else attached. One robot in it at a time,
  whichever way it goes (FMS-TRF-02). A single narrow two-way edge, such as a spur to a station, is a corridor
  of one edge.

A robot may stop (end its released path, or wait) only at a node that is not inside a corridor and not inside
a no-stopping zone (FMS-TRF-05), so it never waits where it blocks a corridor or a fire exit.

Keeping left: on a path wide enough to pass on, a robot is sent a quarter of the path's width to the left of
its centre line (position()), the middle of the left half. Where it turns, it is sent to where its two lanes
meet, as a car takes a corner. Narrow paths (corridors) are driven down the middle.

Published versions never change (FMS-MAP-01), so each version's view is cached, by the passing width too."""
import math
from collections import defaultdict
from functools import lru_cache

from shapely.geometry import Point, shape

from apps.mission.routing import EDGE_OVERHEAD_S

PASSING_CLEARANCE_M = 0.4
LANE_SIDE_M = 0.1       # a robot at an aisle point further than this to one side of its centre line is in that lane


class TrafficMap:

    def __init__(self, version_id, passing_width_m):
        from apps.map.models import MapEdge, MapNode, MapVersion, MapZone

        self.version = MapVersion.objects.get(pk=version_id)
        self.passing_width_m = passing_width_m
        nodes = list(MapNode.objects.filter(version_id=version_id))
        key_of = {n.pk: n.key for n in nodes}
        self.positions = {n.key: (n.x_m, n.y_m) for n in nodes}
        self.kind = {n.key: n.kind for n in nodes}
        no_stop = [shape(z.polygon) for z in MapZone.objects.filter(version_id=version_id, kind=MapZone.Kind.NO_STOP)]
        self.edges = {}                       # (a, b) -> length, max_speed, width, two_way
        neighbours = defaultdict(set)
        narrow = set()                        # two-way edges too narrow to pass on, as frozensets
        self.lane_offset = {}                 # two-way edges wide enough to pass on -> how far left a robot keeps
        for e in MapEdge.objects.filter(version_id=version_id):
            a, b = key_of[e.from_node_id], key_of[e.to_node_id]
            info = {'length': e.length_m, 'max_speed': e.max_speed_mps, 'width': e.width_m, 'two_way': not e.one_way}
            self.edges[(a, b)] = info
            if not e.one_way:
                self.edges[(b, a)] = info
                if e.width_m < passing_width_m:
                    narrow.add(frozenset((a, b)))
                else:
                    self.lane_offset[frozenset((a, b))] = e.width_m / 4
            neighbours[a].add(b)
            neighbours[b].add(a)

        def inner(node):
            return len(neighbours[node]) == 2 and all(frozenset((node, m)) in narrow for m in neighbours[node])

        self.corridor_of = {}                 # frozenset edge -> corridor id
        self.interior = {}                    # node inside a corridor -> corridor id
        self.ends = {}                        # corridor id -> its end nodes
        self.members = {}                     # corridor id -> its nodes, for people
        for pair in sorted(narrow, key=sorted):
            if pair in self.corridor_of:
                continue
            cid = f'c{len(self.ends)}'
            ends, members, stack = set(), set(), [pair]
            while stack:
                edge = stack.pop()
                if edge in self.corridor_of:
                    continue
                self.corridor_of[edge] = cid
                for node in edge:
                    members.add(node)
                    if inner(node):
                        self.interior[node] = cid
                        stack.extend(frozenset((node, m)) for m in neighbours[node])
                    else:
                        ends.add(node)
            self.ends[cid] = ends
            self.members[cid] = sorted(members)
        # Aisle points, with a lane each way: waypoints joined to exactly two others, both by wide two-way paths.
        self.lanes = {k: tuple(sorted(neighbours[k])) for k in self.positions
                      if self.kind[k] == 'waypoint' and len(neighbours[k]) == 2
                      and all(frozenset((k, m)) in self.lane_offset for m in neighbours[k])}
        self.stoppable = {k: k not in self.interior and not any(z.covers(Point(*xy)) for z in no_stop)
                          for k, xy in self.positions.items()}

    def step_resource(self, a, b):
        """The edge resource for going from a to b: its corridor, or that direction of the edge."""
        cid = self.corridor_of.get(frozenset((a, b)))
        return f'c:{cid}' if cid else f'e:{a}>{b}'

    def node_resources(self, prev, node):
        """What arriving at node from prev needs: its lane, at an aisle point, else the node. Not knowing where
        the robot comes from (prev None), both lanes."""
        lane = self.lanes.get(node)
        if lane is None:
            return [f'n:{node}']
        if prev in lane:
            return [f'n:{node}<{prev}']
        return [f'n:{node}<{lane[0]}', f'n:{node}<{lane[1]}']

    def occupy(self, node, x=None, y=None):
        """What a robot at node holds there: at an aisle point the lane it is in, by which side of the centre
        line it is (both if it is on the line, or where it is is not known)."""
        lane = self.lanes.get(node)
        if lane is None or x is None or y is None:
            return self.node_resources(None, node)
        (ux, uy), (wx, wy), (px, py) = self.positions[lane[0]], self.positions[lane[1]], self.positions[node]
        length = math.hypot(wx - ux, wy - uy) or 1.0
        side = ((wx - ux) * (y - py) - (wy - uy) * (x - px)) / length   # > 0: left of going from lane[0] to lane[1]
        if side > LANE_SIDE_M:
            return [f'n:{node}<{lane[0]}']
        if side < -LANE_SIDE_M:
            return [f'n:{node}<{lane[1]}']
        return self.node_resources(None, node)

    def corridor(self, a, b):
        """The VDA 5050 corridor for going a -> b (ICD, Corridors): the edge's usable width, measured from the
        line the robot is sent along. On a wide path that line is kept left (position), so less of the width is
        to its left than to its right."""
        half, offset = self.edges[(a, b)]['width'] / 2, self.lane_offset.get(frozenset((a, b)), 0.0)
        return {'leftWidth': round(max(0.0, half - offset), 3), 'rightWidth': round(half + offset, 3),
                'corridorRefPoint': 'KINEMATICCENTER'}

    def position(self, prev, node, nxt):
        """Where a robot going prev -> node -> nxt (either may be None) is sent at node: kept left on wide
        paths (see the module's docstring)."""
        px, py = self.positions[node]
        lines = []   # (unit direction, offset to its left) of the path in and the path out
        for a, b in ((prev, node), (node, nxt)):
            if a is None or b is None or a == b:
                continue
            (ax, ay), (bx, by) = self.positions[a], self.positions[b]
            length = math.hypot(bx - ax, by - ay)
            if length > 1e-9:
                lines.append(((bx - ax) / length, (by - ay) / length, self.lane_offset.get(frozenset((a, b)), 0.0)))
        if not lines or all(o == 0 for _, _, o in lines):
            return px, py
        (d1x, d1y, o1) = lines[0]
        if len(lines) == 1:
            return px - d1y * o1, py + d1x * o1
        (d2x, d2y, o2) = lines[1]
        cross = d1x * d2y - d1y * d2x
        if abs(cross) < 0.05:   # straight on, or back the way it came: keep left of the way in
            return px - d1y * o1, py + d1x * o1
        # Where the line o1 left of the way in meets the line o2 left of the way out.
        q1x, q1y = px - d1y * o1, py + d1x * o1
        q2x, q2y = px - d2y * o2, py + d2x * o2
        t = ((q2x - q1x) * d2y - (q2y - q1y) * d2x) / cross
        x, y = q1x + t * d1x, q1y + t * d1y
        most = 2 * max(o1, o2)   # a sharp turn: not far from the point
        dist = math.hypot(x - px, y - py)
        if dist > most:
            x, y = px + (x - px) * most / dist, py + (y - py) * most / dist
        return x, y

    def enters_corridor(self, a, b):
        """Going from a to b enters a corridor at one of its ends."""
        cid = self.corridor_of.get(frozenset((a, b)))
        return cid is not None and a in self.ends[cid]

    def seconds(self, a, b, top_speed):
        e = self.edges[(a, b)]
        return e['length'] / min(e['max_speed'], top_speed) + EDGE_OVERHEAD_S

    def describe(self, resource):
        kind, _, name = resource.partition(':')
        if kind == 'c':
            return f'corridor {name} ({", ".join(self.members[name])})'
        if kind == 'n' and '<' in name:
            node, came = name.split('<')
            return f'node {node}, lane from {came}'
        return resource


@lru_cache(maxsize=32)
def traffic_map(version_id, passing_width_m):
    return TrafficMap(version_id, passing_width_m)


def forget():
    """For tests, which reuse primary keys across databases."""
    traffic_map.cache_clear()
