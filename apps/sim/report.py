"""How a live simulator run went, for choosing a site's layout and fleet size: per run, the robots, the time
simulated, the missions closed, and how much time robots lost to each other; per path (source to destination),
the loaded trips' shortest, average and longest times against the time on an empty floor.

Time lost is measured on the loaded trip: from leaving the source loaded (in_transit) to arriving at the
destination (at_destination), from the missions' status log on the FMS clock. The empty-floor time is the same
trip by one robot alone on the quickest route of the map it ran on, worked out tick by tick with the
simulator's own motion rules (apps.sim.agent: turning on the spot where the route changes direction,
accelerating and braking at the model's rate, the edges' speed limits). It starts with the smallest turn at
the source that any way of arriving there needs: at a dead-end station, the half turn the robot must make to
leave. Anything above it is lost to other robots: waiting for reservations, detours, giving way. The status log
is written on fleetcore's one-second tick, so a single trip can read up to a second either way. Efficiency is total empty-floor time over total actual time, 100% when
nothing was lost."""
import math
from collections import defaultdict

from django.utils import timezone

from .agent import wrap
from .engine import DT

TURN_TOLERANCE = 0.02   # as the agent: a smaller change of heading needs no stop


def empty_floor_seconds(points, tops, accel, turn_rate, arrivals=()):
    """points: the route's node positions; tops: each edge's top speed (the lower of the robot's and the edge's);
    arrivals: the headings the robot could have arrived at the first point on (none: it starts facing the
    first edge). The time, in seconds, for one robot alone that starts stopped."""
    if len(points) < 2:
        return 0.0
    heading = math.atan2(points[1][1] - points[0][1], points[1][0] - points[0][0])
    t = min((abs(wrap(heading - a)) for a in arrivals), default=0.0) / turn_rate
    i = 0
    while i < len(points) - 1:
        # One straight run: edges on until the heading changes; the robot stops at its end.
        j = i + 1
        while j < len(points) - 1:
            onward = math.atan2(points[j + 1][1] - points[j][1], points[j + 1][0] - points[j][0])
            if abs(wrap(onward - heading)) > TURN_TOLERANCE:
                break
            j += 1
        lengths = [math.dist(points[k], points[k + 1]) for k in range(i, j)]
        t += _straight(lengths, tops[i:j], accel)
        if j < len(points) - 1:
            onward = math.atan2(points[j + 1][1] - points[j][1], points[j + 1][0] - points[j][0])
            t += abs(wrap(onward - heading)) / turn_rate
            heading = onward
        i = j
    return t


def _straight(lengths, tops, accel):
    """Ticks of DT along edges in a line, from stopped to stopped, as the agent drives them."""
    remaining = sum(lengths)
    v = ticks = 0
    edge, into = 0, 0.0
    while remaining > 1e-9:
        v = min(v + accel * DT, tops[edge], math.sqrt(2 * accel * remaining))
        move = max(v * DT, 1e-6)
        ticks += 1
        remaining -= move
        into += move
        while edge < len(lengths) - 1 and into >= lengths[edge]:
            into -= lengths[edge]
            edge += 1
    return ticks * DT


class _Routes:
    """Empty-floor times by map version, robot model and path, worked out once each."""

    def __init__(self, scenario):
        self.scenario = scenario
        self.cache = {}
        self.maps = {}

    def _map(self, version):
        if version.pk not in self.maps:
            from apps.map.models import MapEdge, MapNode
            nodes = {n.key: (n.x_m, n.y_m) for n in MapNode.objects.filter(version=version)}
            speed = {}
            into = defaultdict(set)   # node: the nodes a robot can arrive from
            for e in MapEdge.objects.filter(version=version).select_related('from_node', 'to_node'):
                a, b = e.from_node.key, e.to_node.key
                speed[(a, b)] = e.max_speed_mps
                into[b].add(a)
                if not e.one_way:
                    speed[(b, a)] = e.max_speed_mps
                    into[a].add(b)
            self.maps[version.pk] = (nodes, speed, into)
        return self.maps[version.pk]

    def seconds(self, version, model, source_id, destination_id):
        key = (version.pk, model.pk, source_id, destination_id)
        if key not in self.cache:
            self.cache[key] = self._work_out(version, model, source_id, destination_id)
        return self.cache[key]

    def _work_out(self, version, model, source_id, destination_id):
        from apps.mission import routing
        r = routing.routes(version, model)
        a, b = r.station_node.get(source_id), r.station_node.get(destination_id)
        if a is None or b is None:
            return None
        path = r.path(a, b)
        if not path:
            return None
        try:
            spec = self.scenario.model(model.name)
        except StopIteration:
            return None
        nodes, speed, into = self._map(version)
        tops = [min(spec.max_speed_mps, speed.get((path[k], path[k + 1]), spec.max_speed_mps))
                for k in range(len(path) - 1)]
        start = nodes[path[0]]
        arrivals = [math.atan2(start[1] - nodes[n][1], start[0] - nodes[n][0]) for n in into[path[0]]]
        return empty_floor_seconds([nodes[n] for n in path], tops, spec.accel_mps2, spec.turn_rate_rps, arrivals)


def _gap(times, a, b):
    return (times[b] - times[a]).total_seconds() if a in times and b in times else None


def _mean(values):
    return sum(values) / len(values) if values else None


def build(run, paths=True):
    """The run's report. paths: with the per-path rows (the run's detail) or the totals only (the list)."""
    from apps.mission.models import Mission, Status

    from .scenario import ScenarioError
    from .scenario_services import run_scenario

    try:
        scenario = run_scenario(run)
    except ScenarioError:
        scenario = None
    robots = run.result.get('robots') or (len(scenario.robot_list()) if scenario else None)   # as it ran
    if run.result.get('sim_seconds') is not None:
        sim_seconds = run.result['sim_seconds']
    elif run.started_at and run.status == run.Status.RUNNING:
        sim_seconds = min((timezone.now() - run.started_at).total_seconds() * run.speed, run.duration_s)
    else:
        sim_seconds = None
    out = {'robots': robots, 'sim_seconds': round(sim_seconds, 1) if sim_seconds is not None else None,
           'missions': 0, 'closed': 0, 'trips': 0, 'empty_floor_s': None, 'actual_s': None, 'lost_s': None,
           'efficiency': None}
    if run.mode != run.Mode.LIVE or scenario is None:
        return out
    missions = list(Mission.objects.filter(sim_runs=run).select_related('robot__model', 'map_version', 'source',
                                                                         'destination').prefetch_related('log'))
    out['missions'] = len(missions)
    routes = _Routes(scenario)
    by_path = defaultdict(list)
    waits, approaches = [], []
    for m in missions:
        times = {}
        for entry in m.log.all():
            times.setdefault(entry.to_status, entry.at)
        wait = _gap(times, 'queued', 'assigned')
        if wait is not None:
            waits.append(wait)
        if m.status != Status.CLOSED:
            continue
        out['closed'] += 1
        approach = _gap(times, 'assigned', 'at_source')
        if approach is not None:
            approaches.append(approach)
        actual = _gap(times, 'in_transit', 'at_destination')
        if actual is None or m.robot is None or m.map_version is None or m.source is None or m.destination is None:
            continue
        empty = routes.seconds(m.map_version, m.robot.model, m.source_id, m.destination_id)
        if empty is None:
            continue
        by_path[(m.source.name, m.destination.name)].append((actual, empty))
    trips = [t for rows in by_path.values() for t in rows]
    if trips:
        actual = sum(a for a, _ in trips)
        empty = sum(min(e, a) for a, e in trips)   # a trip a shade quicker than worked out lost nothing
        out.update(trips=len(trips), actual_s=round(actual, 1), empty_floor_s=round(empty, 1),
                   lost_s=round(actual - empty, 1), efficiency=round(empty / actual, 3) if actual else None)
    out['wait_for_robot_s'] = round(_mean(waits), 1) if waits else None
    out['to_source_s'] = round(_mean(approaches), 1) if approaches else None
    if paths:
        rows = []
        for (src, dst), trips in by_path.items():
            actuals = [a for a, _ in trips]
            empty = trips[0][1]
            lost = [max(0.0, a - e) for a, e in trips]
            rows.append({'source': src, 'destination': dst, 'trips': len(trips),
                         'shortest_s': round(min(actuals), 1), 'average_s': round(_mean(actuals), 1),
                         'longest_s': round(max(actuals), 1), 'empty_floor_s': round(empty, 1),
                         'lost_average_s': round(_mean(lost), 1), 'lost_total_s': round(sum(lost), 1),
                         'efficiency': round(sum(min(e, a) for a, e in trips) / sum(actuals), 3)})
        out['paths'] = sorted(rows, key=lambda r: -r['lost_total_s'])
    return out


LIVE_EVERY_S = 10.0
_live = {}   # run id: (worked out at, totals), for a run still going


def summary(run):
    """The totals for the runs list. Kept in the run's result once it has ended (it no longer changes);
    worked out at most every LIVE_EVERY_S while it runs (the page asks every two seconds)."""
    if run.active:
        import time
        at, totals = _live.get(run.pk, (0.0, None))
        if totals is None or time.monotonic() - at >= LIVE_EVERY_S:
            totals = build(run, paths=False)
            _live[run.pk] = (time.monotonic(), totals)
        return totals
    _live.pop(run.pk, None)
    if 'report' not in run.result:
        run.result = {**run.result, 'report': build(run, paths=False)}
        type(run).objects.filter(pk=run.pk).update(result=run.result)
    return run.result['report']
