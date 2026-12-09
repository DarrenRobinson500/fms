"""Patrols (FMS spec 5.4, FMS-MCH-05): keeping every route-graph edge observed.

Robots observe as they go (apps.map.changes counts an edge observed whenever a robot has its midpoint in
view), so only edges that missions seldom pass go stale. An edge is due once it has gone unobserved for
PATROL_FROM of the longest allowed (settings.FLEET_MAP_MAX_UNOBSERVED_S, default 7 days). One never observed
counts from when its floor's map was first published (or now, if the FMS clock is behind that, as a
simulator's can be), recorded once, so a restart of fleetcore does not start it again.

A robot that would otherwise go and park (idle, needing no charge, the dispatcher's _park) patrols instead if
its floor has edges due and no real mission waiting: a patrol mission (kind patrol, requested by the FMS, low
priority) through the stalest due edges it can reach, nearest first, up to PATROL_MAX_EDGES. It parks as
usual afterwards: a patrol replaces a trip to park, not adding a trip of its own (FMS-MCH-07, the part done
in S9). One robot patrols a floor at a time. Any real mission waiting on the floor that no free robot took
ends the patrol at once (pre-emption), and the robot is free for it at the next step."""
import logging
import math

from django.conf import settings
from django.db import transaction

from apps.core import fleetlog
from apps.traffic.manager import Plan

from . import energy
from .intake import transition
from .models import Mission, Status, StatusLog, Task

logger = logging.getLogger('fleet.dispatch')

PATROL_FROM = 0.75          # of the longest an edge may go unobserved
PATROL_MAX_EDGES = 6
PATROL_MAX_S = 900.0        # of travel


def max_unobserved_s():
    return float(getattr(settings, 'FLEET_MAP_MAX_UNOBSERVED_S', 7 * 86400))


def _dt(now):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(now, timezone.utc)


class Patrol:

    def __init__(self, dispatcher):
        self.d = dispatcher
        self._baseline = {}   # floor id -> when its map was first published (seconds)

    # Staleness.

    def baseline(self, floor):
        if floor not in self._baseline:
            from apps.map.models import MapVersion
            first = (MapVersion.objects.filter(floor_id=floor, published_at__isnull=False)
                     .order_by('published_at').values_list('published_at', flat=True).first())
            self._baseline[floor] = first.timestamp() if first else math.inf
        return self._baseline[floor]

    def ages(self, version, now):
        """{(a, b): seconds since last observed} for every edge of the version."""
        mc = self.d.map_changes
        seen = mc.seen.setdefault(version.floor_id, {})
        base = None
        for pair, *_ in mc.edges_of(version).edges:
            if pair not in seen:
                base = min(self.baseline(version.floor_id), now) if base is None else base
                seen[pair] = base
                mc._seen_dirty.setdefault(version.floor_id, set()).add(pair)
        return {pair: now - seen[pair] for pair, *_ in mc.edges_of(version).edges}

    def due(self, version, now):
        limit = PATROL_FROM * max_unobserved_s()
        return {pair: age for pair, age in self.ages(version, now).items() if age >= limit}

    # Starting and ending.

    def patrolling(self):
        return {m.robot_id: m for m in Mission.objects.filter(kind=Mission.Kind.PATROL, status__in=(
            Status.ASSIGNED, Status.PATROLLING))}

    def instead_of_parking(self, view, now):
        """Called for an idle robot about to be sent to park. True if it went on patrol instead."""
        if energy.level(view.robot.model, view.live.get('battery')) != energy.Level.FINE:
            return False
        floor = view.version.floor_id
        if any(m.floor_id == floor for m in self._active.values()):
            return False
        if floor in self._waiting_floors:
            return False
        due = self.due(view.version, now)
        if not due:
            return False
        route = self._route(view, due)
        if route is None:
            return False
        path, edges = route
        self._send(view, path, edges, due, now)
        return True

    def _route(self, view, due):
        """A path from the robot through the stalest due edges it can reach, nearest first."""
        r = view.routes
        stalest = sorted(due, key=lambda pair: -due[pair])[:PATROL_MAX_EDGES * 3]
        here, path, edges, travel = view.node, [view.node], [], 0.0
        todo = [p for p in stalest if r.has(p[0]) or r.has(p[1])]
        while todo and len(edges) < PATROL_MAX_EDGES and travel < PATROL_MAX_S:
            options = []
            for a, b in todo:
                for start, end in ((a, b), (b, a)):
                    s = r.seconds(here, start)
                    if s < math.inf:
                        options.append((s, start, end, (a, b)))
            if not options:
                break
            s, start, end, pair = min(options)
            leg = r.path(here, start)
            if leg is None:
                break
            path.extend(leg[1:])
            travel += s
            here = start
            if r.graph.has_edge(start, end):   # along it if the robot may; else its end is in view enough
                path.append(end)
                travel += r.graph[start][end]['seconds']
                here = end
            edges.append(list(pair))
            todo.remove(pair)
        if len(path) < 2:
            return None
        return path, edges

    def _send(self, view, path, edges, due, now):
        at = _dt(now)
        oldest = max(due[tuple(e)] for e in edges)
        why = f'{len(edges)} edge(s) unobserved, the longest for {oldest / 3600:.0f} h'
        with transaction.atomic():
            mission = Mission.objects.create(kind=Mission.Kind.PATROL, priority=Mission.Priority.LOW,
                                             floor_id=view.version.floor_id, requested_via=Mission.Via.FMS,
                                             requested_at=at, robot=view.robot, note=why)
            StatusLog.objects.create(mission=mission, to_status=Status.REQUESTED, at=at, robot=view.robot, reason=why)
            Task.objects.create(mission=mission, sequence=1, kind=Task.Kind.NAVIGATE,
                                parameters={'through': path, 'edges': edges})
            order_id = f'm{mission.pk}-{int(now * 1000)}'
            transition(mission, Status.ASSIGNED, at=at, reason=f'{view.robot.name} on patrol')
            mission.order_id, mission.order_sent_at, mission.assigned_at = order_id, at, at
            mission.map_version = view.version
            mission.save()
        self._active[view.robot.pk] = mission
        self.d.parking.pop(view.robot.pk, None)
        self.d.idle_since.pop(view.robot.pk, None)
        self.d.traffic.start(view.key, Plan(order_id, path, priority='park', kind='patrol'), now)
        fleetlog.log(logger, logging.INFO, 'patrol sent', robot=view.key, mission=mission.pk, edges=len(edges),
                     oldest_h=round(oldest / 3600, 1))

    def new_step(self, now, active=None):
        """active: the dispatcher's missions with a robot, read this step (read here if not given)."""
        self._active = self.patrolling() if active is None else {
            m.robot_id: m for m in active
            if m.kind == Mission.Kind.PATROL and m.status in (Status.ASSIGNED, Status.PATROLLING)}
        self._waiting_floors = set()

    def pre_empt(self, views, now):
        """After allocation: a real mission still waiting on a floor ends the patrol there."""
        waiting = {m.floor_id for m in self.d.queued() if m.kind != Mission.Kind.PATROL}
        self._waiting_floors = waiting
        for robot_id, mission in list(self._active.items()):
            if mission.floor_id not in waiting:
                continue
            view = views.get(robot_id)
            with transaction.atomic():
                mission = Mission.objects.select_for_update().get(pk=mission.pk)
                if mission.status not in (Status.ASSIGNED, Status.PATROLLING):
                    continue
                if view is not None:
                    self.d.traffic.cancel(view.key, now, mission.order_id)
                self.d._end(mission, Status.CLOSED, _dt(now), 'ended early: a mission is waiting')
            self._active.pop(robot_id, None)
            fleetlog.log(logger, logging.INFO, 'patrol ended for a waiting mission', mission=mission.pk)

    # Following.

    def follow(self, mission, view, now, at):
        if mission.status == Status.ASSIGNED:
            transition(mission, Status.PATROLLING, at=at)
            mission.tasks.filter(sequence=1).update(status=Task.State.RUNNING, started_at=at)
        if view.order_done and not self.d.traffic.busy(view.key):
            mission.tasks.filter(sequence=1).update(status=Task.State.DONE, ended_at=at)
            return self.d._end(mission, Status.CLOSED, at, 'patrol done')
        mission.save()
