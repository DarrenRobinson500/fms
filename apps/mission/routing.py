"""Routes on a published map version for one robot model (FMS-MAP-06): the route graph without the edges
the model is too wide for and without nodes inside keep-out zones, weighted by travel time.

Travel time of an edge = its length / the lower of its and the model's top speed, plus EDGE_OVERHEAD_S
for accelerating, braking and turning (the robots turn on the spot where the route bends). Good enough to
rank robots and estimate arrival; S6 adds congestion.

Published versions never change (FMS-MAP-01), so a version's routes are cached by version and by the
model's own numbers. The dynamic layer (apps.map.changes) narrows or closes edges for a while: routes with
it are the version's without the edges now too narrow for the model, cached by the layer too."""
import copy
import math
from functools import lru_cache

import networkx as nx
from shapely.geometry import Point, shape

EDGE_OVERHEAD_S = 1.5
AVOID_PENALTY_S = 60.0


class Routes:

    def __init__(self, version_id, min_width, max_speed):
        from apps.map.models import MapEdge, MapNode, MapZone, MapVersion

        self.version = MapVersion.objects.get(pk=version_id)
        self.max_speed = max_speed
        nodes = list(MapNode.objects.filter(version_id=version_id))
        keep_out = [shape(z.polygon) for z in MapZone.objects.filter(version_id=version_id, kind=MapZone.Kind.KEEP_OUT)]
        self.uv_prohibited = [shape(z.polygon) for z in
                              MapZone.objects.filter(version_id=version_id, kind=MapZone.Kind.UV_PROHIBITED)]
        self.positions = {n.key: (n.x_m, n.y_m) for n in nodes}
        self.station_node = {n.station_id: n.key for n in nodes if n.station_id}
        key_of = {n.pk: n.key for n in nodes}
        blocked = {n.key for n in nodes if any(z.covers(Point(n.x_m, n.y_m)) for z in keep_out)}
        self.graph = nx.DiGraph()
        self.graph.add_nodes_from(k for k in self.positions if k not in blocked)
        self.edges = {}
        for e in MapEdge.objects.filter(version_id=version_id):
            a, b = key_of[e.from_node_id], key_of[e.to_node_id]
            if e.width_m < min_width or a in blocked or b in blocked:
                continue
            speed = min(e.max_speed_mps, max_speed)
            seconds = e.length_m / speed + EDGE_OVERHEAD_S
            for u, v in ((a, b),) if e.one_way else ((a, b), (b, a)):
                self.graph.add_edge(u, v, seconds=seconds)
                self.edges[(u, v)] = {'max_speed': e.max_speed_mps, 'length': e.length_m}
        self._from = {}
        self.closed = frozenset()   # edges the dynamic layer closes to this model

    def has(self, node):
        return node in self.graph

    def times_from(self, node):
        """{node: seconds} to everywhere reachable from node."""
        if node not in self._from:
            self._from[node] = nx.single_source_dijkstra_path_length(self.graph, node, weight='seconds') \
                if node in self.graph else {}
        return self._from[node]

    def seconds(self, a, b):
        return self.times_from(a).get(b, math.inf)

    def path(self, a, b, avoid=()):
        """Quickest path, going round the nodes in avoid (robots standing idle) where that costs less than
        AVOID_PENALTY_S each."""
        weight = 'seconds'
        if avoid:
            def weight(u, v, data):
                return data['seconds'] + (AVOID_PENALTY_S if v in avoid and v != b else 0.0)
        try:
            return nx.dijkstra_path(self.graph, a, b, weight=weight)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    def nearest(self, x, y, within=0.5):
        best = min(self.positions.items(), key=lambda kv: math.hypot(kv[1][0] - x, kv[1][1] - y), default=None)
        if best and math.hypot(best[1][0] - x, best[1][1] - y) <= within:
            return best[0]
        return None

    def uv_prohibited_at(self, node):
        x, y = self.positions[node]
        return any(z.covers(Point(x, y)) for z in self.uv_prohibited)


@lru_cache(maxsize=64)
def _routes(version_id, min_width, max_speed):
    return Routes(version_id, min_width, max_speed)


@lru_cache(maxsize=64)
def _narrowed(version_id, min_width, max_speed, narrowed):
    base = _routes(version_id, min_width, max_speed)
    closed = {(a, b) for a, b, left in narrowed if left < min_width}
    if not closed:
        return base
    r = copy.copy(base)
    r.graph = base.graph.copy()
    r.edges = dict(base.edges)
    for a, b in closed:
        for u, v in ((a, b), (b, a)):
            if r.graph.has_edge(u, v):
                r.graph.remove_edge(u, v)
            r.edges.pop((u, v), None)
    r._from = {}
    r.closed = frozenset(closed)
    return r


def routes(version, model, narrowed=frozenset()):
    """narrowed: the floor's dynamic layer, frozenset((a, b, width left)) (apps.map.changes)."""
    version_id = version.pk if hasattr(version, 'pk') else version
    if narrowed:
        return _narrowed(version_id, model.min_run_width_m, model.max_speed_mps, narrowed)
    return _routes(version_id, model.min_run_width_m, model.max_speed_mps)


def forget():
    """For tests, which reuse primary keys across databases."""
    _routes.cache_clear()
    _narrowed.cache_clear()
