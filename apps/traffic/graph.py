"""The route graph as traffic sees it (FMS spec 9): the resources robots reserve, and where they may stop.

Resources, each held by at most one robot:

- a node, `n:<key>`: one robot at a node at a time;
- a direction of an edge, `e:<a>><b>`: one robot on it at a time in that direction, so robots keep a node
  apart. On an edge wide enough to pass, the two directions are separate resources;
- a corridor, `c:<id>`: a run of two-way edges too narrow to pass on (narrower than PASSING twice the widest
  robot plus PASSING_CLEARANCE_M), joined through nodes with nothing else attached. One robot in it at a time,
  whichever way it goes (FMS-TRF-02). A single narrow two-way edge, such as a spur to a station, is a corridor
  of one edge.

A robot may stop (end its released path, or wait) only at a node that is not inside a corridor and not inside
a no-stopping zone (FMS-TRF-05), so it never waits where it blocks a corridor or a fire exit.

Published versions never change (FMS-MAP-01), so each version's view is cached, by the passing width too."""
from collections import defaultdict
from functools import lru_cache

from shapely.geometry import Point, shape

from apps.mission.routing import EDGE_OVERHEAD_S

PASSING_CLEARANCE_M = 0.4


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
        for e in MapEdge.objects.filter(version_id=version_id):
            a, b = key_of[e.from_node_id], key_of[e.to_node_id]
            info = {'length': e.length_m, 'max_speed': e.max_speed_mps, 'width': e.width_m, 'two_way': not e.one_way}
            self.edges[(a, b)] = info
            if not e.one_way:
                self.edges[(b, a)] = info
                if e.width_m < passing_width_m:
                    narrow.add(frozenset((a, b)))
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
        self.stoppable = {k: k not in self.interior and not any(z.covers(Point(*xy)) for z in no_stop)
                          for k, xy in self.positions.items()}

    def step_resource(self, a, b):
        """The edge resource for going from a to b: its corridor, or that direction of the edge."""
        cid = self.corridor_of.get(frozenset((a, b)))
        return f'c:{cid}' if cid else f'e:{a}>{b}'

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
        return resource


@lru_cache(maxsize=32)
def traffic_map(version_id, passing_width_m):
    return TrafficMap(version_id, passing_width_m)


def forget():
    """For tests, which reuse primary keys across databases."""
    traffic_map.cache_clear()
