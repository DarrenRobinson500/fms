"""Map changes (FMS spec 5.2): turning what robots report into map changes, run by fleetcore's dispatcher
once a second (the one writer, build spec rule 5).

Robots send change candidates about once a second while they see something the map does not have (custom
topic mapChanges, FMS spec 5.1). Here they are:

1. Clustered: a report joins the open change of its kind on the floor within CLUSTER_M of it, or starts one.
2. Counted in passes: one robot's reports no more than PASS_GAP_S apart are one pass by (MapChangePass, the
   evidence a person sees with a proposal, FMS-MCH-02).
3. Classified by persistence, with the spec's defaults (all in settings.FLEET_MAP_CHANGES):
   - transient: seen clear within 60 s of being first seen (a person, a trolley going by): ignored;
   - semi-static: seen on 2 or more passes over at least 10 minutes, or without a break for 10 minutes (a robot
     stopped in front of it): the dynamic layer narrows or blocks the edges it stands in, until a robot sees the
     place clear;
   - static: 3 or more passes by 2 or more robots over at least 24 hours, every pass within 0.5 m: proposed
     for approval (apps.map.change_services; never approved automatically in this release, build spec 11);
   - localisation degradation: reported on 3 or more passes: an alert;
   - hazard: blocks at once, with a critical alert, until a person clears it.
4. Seen clear: a robot that has the place in view (within 80 % of its sensor range) for CLEAR_AFTER_S without
   reporting it has seen it clear. Nobody looking is not evidence: a change nobody has seen again stays open,
   and is dropped after a day without a sighting.

Narrowing (the dynamic layer): an obstacle of radius r at distance d from an edge's centre line leaves
width/2 + d - r of its width free. The routes of each robot model (apps.mission.routing) use the narrowed
width, so a model that needs more than is left does not use the edge, and one that fits still does. A hazard
closes its edges to every model.

Edges are also counted as observed whenever a robot has their midpoint in view (FMS-MCH-05, apps.mission.patrol
uses this)."""
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

from django.conf import settings
from django.db import transaction

from apps.core import fleetlog

logger = logging.getLogger('fleet.map')

DEFAULTS = {
    'cluster_m': 1.0,              # a report this close to an open change is the same change
    'pass_gap_s': 30.0,            # one robot's reports further apart than this are separate passes
    'transient_s': 60.0,           # seen clear within this of first being seen: transient
    'semi_static_passes': 2,
    'semi_static_s': 600.0,        # 10 minutes
    'static_passes': 3,
    'static_robots': 2,
    'static_s': 86400.0,           # 24 hours
    'consistent_m': 0.5,           # every pass's position within this of the change's
    'localisation_passes': 3,
    'clear_after_s': 5.0,          # in view this long without a report: seen clear
    'view_fraction': 0.8,          # of a model's sensor range, counted as in view
    'forget_s': 86400.0,           # an open, unblocking change not seen for this long is dropped
    'default_radius_m': 0.3,       # for a report without an extent
}
SAVE_SEEN_EVERY_S = 60.0


def thresholds():
    return {**DEFAULTS, **getattr(settings, 'FLEET_MAP_CHANGES', {})}


def at(now):
    return datetime.fromtimestamp(now, timezone.utc)


def point_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


@dataclass
class FloorEdges:
    """A version's edges once each, undirected: ((a, b), (ax, ay), (bx, by), width)."""
    version_id: int
    edges: list

    @classmethod
    def of(cls, version):
        from .models import MapEdge
        seen, edges = set(), []
        for e in MapEdge.objects.filter(version=version).select_related('from_node', 'to_node'):
            a, b = sorted((e.from_node.key, e.to_node.key))
            if (a, b) in seen:
                continue
            seen.add((a, b))
            na, nb = (e.from_node, e.to_node) if e.from_node.key == a else (e.to_node, e.from_node)
            edges.append(((a, b), (na.x_m, na.y_m), (nb.x_m, nb.y_m), e.width_m))
        return cls(version.pk, edges)

    def narrowed_by(self, x, y, radius):
        """[[a, b, width left]] for the edges an obstacle at (x, y) intrudes on."""
        out = []
        for (a, b), (ax, ay), (bx, by), width in self.edges:
            d = point_segment(x, y, ax, ay, bx, by)
            if d < width / 2 + radius:
                left = max(0.0, min(width, width / 2 + d - radius))
                out.append([a, b, round(left, 3)])
        return out


@dataclass
class Watch:
    """What fleetcore keeps in memory about one open change."""
    change: object
    db_status: str = ''                              # its status as last read from or written to the database
    passes: dict = field(default_factory=dict)       # serial -> MapChangePass now open
    last_report: dict = field(default_factory=dict)  # serial -> when it last reported this change
    in_view: dict = field(default_factory=dict)      # serial -> since when it has had it in view, unreported
    alerted: bool = False


class MapChanges:

    def __init__(self):
        self.t = thresholds()
        self.watch = None            # change id -> Watch, loaded on the first step
        self.floor_edges = {}        # version id -> FloorEdges
        self.seen = {}               # floor id -> {(a, b): when last in view}
        self._seen_dirty = {}        # floor id -> {(a, b)}
        self._seen_saved_at = -math.inf
        self.narrowed = {}           # floor id -> frozenset((a, b, width left)): the dynamic layer
        self.changed = False
        self._now = None
        self._closed = {}            # changes closed this step, still to be saved

    # Loading.

    def _load(self):
        from .models import MapChange, MapEdgeSeen
        self.watch = {c.pk: Watch(c, db_status=c.status) for c in MapChange.objects.filter(status__in=MapChange.OPEN)}
        for w in self.watch.values():
            w.alerted = True   # raised before a restart: kept, not raised again
        for row in MapEdgeSeen.objects.all():
            self.seen.setdefault(row.floor_id, {})[(row.a, row.b)] = row.seen_at.timestamp()
        self._rebuild_layer()

    def edges_of(self, version):
        if version.pk not in self.floor_edges:
            self.floor_edges[version.pk] = FloorEdges.of(version)
        return self.floor_edges[version.pk]

    # The step.

    def step(self, now, views, reports):
        """views: the dispatcher's RobotViews ({pk: view}). reports: [(robot key, candidate dict)] since the
        last step. Returns nothing; alerts are written as they happen, and self.narrowed is the dynamic layer."""
        if self.watch is None:
            self._load()
        else:
            self.refresh()
        self.t = thresholds()
        self.changed = False
        self._now = now
        by_key = {v.key: v for v in views.values()}
        touched = set()
        # No savepoint: nothing calls this inside a transaction it could roll back to (only a test's), and one
        # costs two round trips a second.
        with transaction.atomic(savepoint=False):
            for key, candidate in reports:
                view = by_key.get(key)
                if view is None or view.version is None:
                    continue
                w = self._report(view, candidate, now)
                if w is not None:
                    touched.add(w.change.pk)
            self._look(views, now, touched)
            for cid in list(self.watch):
                self._classify(self.watch[cid], now, touched)
            for cid in touched:
                w = self.watch.get(cid) or self._closed.get(cid)
                if w is not None:
                    self._save(w)
            self._closed = {}
            if self.changed:
                self._rebuild_layer()
            self._save_seen(now)

    def _report(self, view, candidate, now):
        from .models import MapChange, MapChangePass
        t = self.t
        try:
            x, y = (float(c) for c in candidate['geometry']['coordinates'])
        except (KeyError, TypeError, ValueError):
            return None
        kind = candidate.get('kind') or 'obstacle'
        radius = candidate.get('extentM')
        radius = t['default_radius_m'] if radius is None else float(radius)
        floor = view.version.floor_id
        serial = view.robot.serial
        best = None
        for w in self.watch.values():
            c = w.change
            if c.floor_id != floor or c.kind != kind:
                continue
            d = math.hypot(c.x_m - x, c.y_m - y)
            if d <= t['cluster_m'] and (best is None or d < best[0]):
                best = (d, w)
        if best is None:
            c = MapChange.objects.create(floor_id=floor, version=view.version, kind=kind, x_m=x, y_m=y,
                                         radius_m=radius, first_seen=at(now), last_seen=at(now))
            w = self.watch[c.pk] = Watch(c, db_status=c.status)
            fleetlog.log(logger, logging.INFO, 'map change seen', change=c.pk, kind=kind, robot=serial,
                         x=round(x, 2), y=round(y, 2))
        else:
            w = best[1]
            c = w.change
        c.sightings += 1
        n = c.sightings
        c.x_m += (x - c.x_m) / n
        c.y_m += (y - c.y_m) / n
        c.radius_m += (radius - c.radius_m) / n
        c.last_seen = at(now)
        w.last_report[serial] = now
        w.in_view.pop(serial, None)
        p = w.passes.get(serial)
        if p is not None and now - p.ended_at.timestamp() <= t['pass_gap_s']:
            p.sightings += 1
            p.x_m += (x - p.x_m) / p.sightings
            p.y_m += (y - p.y_m) / p.sightings
            p.confidence = max(p.confidence, float(candidate.get('confidence') or 0))
            p.ended_at = at(now)
            p.save()
        else:
            w.passes[serial] = MapChangePass.objects.create(
                change=c, robot=serial, started_at=at(now), ended_at=at(now), x_m=x, y_m=y,
                confidence=float(candidate.get('confidence') or 0))
            c.passes += 1
            if serial not in c.robots:
                c.robots = [*c.robots, serial]
        return w

    def _look(self, views, now, touched):
        """What each robot has in view now: edges (observed) and open changes (seen clear if unreported)."""
        t = self.t
        for view in views.values():
            live = view.live
            x, y = live.get('x'), live.get('y')
            if view.version is None or x is None or y is None or not live.get('online') or view.stale:
                continue
            reach = view.robot.model.sensor_range_m * t['view_fraction']
            floor = view.version.floor_id
            seen = self.seen.setdefault(floor, {})
            dirty = self._seen_dirty.setdefault(floor, set())
            for (a, b), (ax, ay), (bx, by), _width in self.edges_of(view.version).edges:
                if math.hypot((ax + bx) / 2 - x, (ay + by) / 2 - y) <= reach:
                    seen[(a, b)] = now
                    dirty.add((a, b))
            serial = view.robot.serial
            for w in list(self.watch.values()):
                c = w.change
                if c.floor_id != floor or c.kind != 'obstacle':
                    continue
                if math.hypot(c.x_m - x, c.y_m - y) > reach:
                    w.in_view.pop(serial, None)
                    continue
                if now - w.last_report.get(serial, -math.inf) <= 1.5:
                    continue   # it sees it
                since = w.in_view.setdefault(serial, now)
                if now - since >= t['clear_after_s']:
                    self._seen_clear(w, view.robot, now)
                    touched.add(c.pk)

    def _seen_clear(self, w, robot, now):
        from .models import MapChange
        c = w.change
        transient = now - c.first_seen.timestamp() <= self.t['transient_s'] and c.klass == MapChange.Class.PENDING
        if transient:
            c.klass, c.status = MapChange.Class.TRANSIENT, MapChange.Status.IGNORED
            c.reason = f'seen clear by {robot.name} within {self.t["transient_s"]:.0f} s: transient'
        else:
            was = c.get_status_display().lower()
            c.status = MapChange.Status.CLEARED
            c.reason = f'seen clear by {robot.name}' + (' before it was decided' if was == 'proposed' else '')
        c.decided_at = at(now)
        self._close(w, c)
        fleetlog.log(logger, logging.INFO, 'map change seen clear', change=c.pk, robot=robot.serial,
                     transient=transient)

    def _close(self, w, c):
        if c.edges:
            self.changed = True
        if c.kind == 'hazard' or c.klass == 'localisation':
            from apps.fleet import alerts
            alerts.clear_alert(self._alert_key(c), at=self._now)
        self._closed[c.pk] = self.watch.pop(c.pk, w)

    def _save(self, w):
        """Writes what fleetcore found, unless a person decided on the change since it was read (their
        decision wins; it is picked up at the next refresh)."""
        from .models import MapChange
        c = w.change
        fields = {f: getattr(c, f) for f in ('x_m', 'y_m', 'radius_m', 'edges', 'last_seen', 'sightings', 'passes',
                                             'robots', 'klass', 'status', 'proposed_at', 'reason', 'decided_at')}
        if MapChange.objects.filter(pk=c.pk, status=w.db_status).update(**fields):
            w.db_status = c.status
        else:
            fleetlog.log(logger, logging.INFO, 'map change decided meanwhile: not overwritten', change=c.pk)

    def _classify(self, w, now, touched):
        from .models import MapChange
        t, c = self.t, w.change
        span = c.last_seen.timestamp() - c.first_seen.timestamp()
        before = (c.klass, c.status)
        if c.kind == MapChange.Kind.HAZARD:
            if c.klass != MapChange.Class.HAZARD:
                c.klass, c.status = MapChange.Class.HAZARD, MapChange.Status.BLOCKING
                c.edges = [[a, b, 0.0] for a, b, _ in self._edges_for(c)]
                self.changed = True
                self._alert(c, 'critical', f'Hazard reported at ({c.x_m:.1f}, {c.y_m:.1f}): '
                            f'{len(c.edges)} edge(s) closed until someone clears it')
        elif c.kind == MapChange.Kind.LOCALISATION:
            if c.klass == MapChange.Class.PENDING and c.passes >= t['localisation_passes']:
                c.klass = MapChange.Class.LOCALISATION
                self._alert(c, 'warning', f'Robots localise poorly near ({c.x_m:.1f}, {c.y_m:.1f}) '
                            f'({c.passes} passes): the map there may need a re-survey')
        else:
            # Two passes ten minutes apart, or one robot that has had it in front of it for ten minutes (stopped
            # by it, it never makes a second pass).
            unbroken = any(p.ended_at.timestamp() - p.started_at.timestamp() >= t['semi_static_s']
                           for p in w.passes.values())
            if c.klass == MapChange.Class.PENDING and span >= t['semi_static_s'] \
                    and (c.passes >= t['semi_static_passes'] or unbroken):
                c.klass = MapChange.Class.SEMI_STATIC
                if c.kind == MapChange.Kind.OBSTACLE:
                    c.edges = self._edges_for(c)
                    if c.edges:
                        c.status = MapChange.Status.BLOCKING
                        self.changed = True
            if c.klass == MapChange.Class.SEMI_STATIC and c.passes >= t['static_passes'] \
                    and len(c.robots) >= t['static_robots'] and span >= t['static_s'] and self._consistent(c):
                c.klass, c.status, c.proposed_at = MapChange.Class.STATIC, MapChange.Status.PROPOSED, at(now)
                if c.kind == MapChange.Kind.OBSTACLE:
                    c.edges = self._edges_for(c)   # where it settled
                    self.changed = True
                self._alert(c, 'warning', f'Map change {c.pk} proposed: {c.get_kind_display().lower()} at '
                            f'({c.x_m:.1f}, {c.y_m:.1f}), seen on {c.passes} passes by {len(c.robots)} robots')
            if c.status == MapChange.Status.BLOCKING and c.edges and c.pk in touched:
                edges = self._edges_for(c)   # it may have been seen to be bigger, or elsewhere
                if edges != c.edges:
                    c.edges, self.changed = edges, True
        if c.status in (MapChange.Status.WATCHING,) and now - c.last_seen.timestamp() > t['forget_s']:
            c.status, c.reason, c.decided_at = MapChange.Status.IGNORED, 'not seen again for a day', at(now)
            self._close(w, c)
            touched.add(c.pk)
            return
        if (c.klass, c.status) != before:
            touched.add(c.pk)
            fleetlog.log(logger, logging.INFO, 'map change classified', change=c.pk, klass=c.klass, status=c.status,
                         passes=c.passes, robots=len(c.robots), edges=len(c.edges))

    def _edges_for(self, c):
        from .models import MapCurrent
        current = MapCurrent.objects.filter(floor_id=c.floor_id).select_related('version').first()
        if current is None:
            return []
        return self.edges_of(current.version).narrowed_by(c.x_m, c.y_m, c.radius_m)

    def _consistent(self, c):
        limit = self.t['consistent_m']
        return all(math.hypot(p.x_m - c.x_m, p.y_m - c.y_m) <= limit for p in c.evidence.all())

    @staticmethod
    def _alert_key(c):
        return f'map_change:{c.pk}'

    def _alert(self, c, severity, message):
        from apps.fleet import alerts
        from apps.fleet.models import Alert
        alerts.raise_alert(self._alert_key(c), Alert.Kind.MAP_CHANGE, severity, message, floor=c.floor, at=self._now)

    # The dynamic layer.

    def _rebuild_layer(self):
        from .models import MapChange
        layer = {}
        for w in self.watch.values():
            c = w.change
            if c.status in (MapChange.Status.BLOCKING, MapChange.Status.PROPOSED, MapChange.Status.REJECTED) and c.edges:
                for a, b, left in c.edges:
                    edges = layer.setdefault(c.floor_id, {})
                    edges[(a, b)] = min(left, edges.get((a, b), math.inf))
        self.narrowed = {floor: frozenset((a, b, left) for (a, b), left in edges.items())
                         for floor, edges in layer.items()}
        fleetlog.log(logger, logging.INFO, 'dynamic map layer', floors={f: len(e) for f, e in self.narrowed.items()})

    def refresh(self):
        """Picks up decisions people made through the API (in other processes) since the last step: a change
        approved or cleared is no longer watched; one rejected is, as it is."""
        from .models import MapChange
        if self.watch is None:
            return
        statuses = dict(MapChange.objects.filter(pk__in=list(self.watch)).values_list('pk', 'status'))
        moved = False
        for cid in list(self.watch):
            w = self.watch[cid]
            status = statuses.get(cid)
            if status == w.db_status:
                continue
            moved = True
            if status not in MapChange.OPEN:
                self.watch.pop(cid)
            else:
                w.change.refresh_from_db()
                w.db_status = w.change.status
        if moved:
            self._rebuild_layer()

    # Observed edges (FMS-MCH-05).

    def _save_seen(self, now):
        from .models import MapEdgeSeen
        if now - self._seen_saved_at < SAVE_SEEN_EVERY_S:
            return
        self._seen_saved_at = now
        rows = [MapEdgeSeen(floor_id=floor, a=a, b=b, seen_at=at(self.seen[floor][(a, b)]))
                for floor, edges in self._seen_dirty.items() for a, b in edges]
        if rows:
            MapEdgeSeen.objects.bulk_create(rows, update_conflicts=True, unique_fields=['floor', 'a', 'b'],
                                            update_fields=['seen_at'])
        self._seen_dirty = {}


class ReportReader:
    """Reads the change candidates the bridge queued (apps.robot.live.MAP_CHANGES) since the last read."""

    def __init__(self, client=None):
        self.client = client
        self.last_id = None

    def read(self):
        import json
        import time

        from apps.robot.live import MAP_CHANGES, sync_client
        r = self.client or sync_client()
        if self.last_id is None:   # from a few seconds back: what came in while fleetcore was starting
            self.last_id = f'{int(time.time() * 1000) - 5000}-0'
        out = []
        for _stream, entries in r.xread({MAP_CHANGES: self.last_id}, count=5000) or []:
            for entry_id, fields in entries:
                self.last_id = entry_id
                robot = fields.get('robot') if isinstance(fields.get('robot'), str) else fields[b'robot'].decode()
                raw = fields.get('candidates') or fields.get(b'candidates')
                try:
                    candidates = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                out.extend((robot, c) for c in candidates if isinstance(c, dict))
        return out
