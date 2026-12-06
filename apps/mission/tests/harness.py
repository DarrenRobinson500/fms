"""The simulator and the dispatcher in one process, in step: the FMS's side of the loop without MQTT or
Redis, so a whole day of missions runs in seconds and repeats exactly.

Each simulated second the harness plays fleetcore: it sends every robot fmsHeartbeat and runs the real
dispatcher, and five times a second real traffic management, on live state built, as the bridge builds it, from the robots' own messages (decoded and checked
by the bridge's code). The scenario's missions go through the real intake at their times. With record_events,
robot_event is written as the bridge writes it (apps.robot.events.after_state), for the KPIs (S10)."""
import hashlib
import json
import re
from datetime import datetime, timezone

from django.conf import settings

from apps.bridge.bridge import live_fields
from apps.bridge.messages import decode, topic_for
from apps.mission import routing
from apps.mission.dispatcher import DISPATCH_EVERY_S, Dispatcher
from apps.mission.intake import Request, submit
from apps.mission.models import Mission
from apps.robot import events
from apps.robot.live import robot_key
from apps.robot.models import RobotEvent
from apps.sim.engine import DT, EPOCH, MANUFACTURER, Building, Simulation
from apps.sim.setup import prepare
from apps.traffic import graph
from apps.traffic.manager import TRAFFIC_EVERY_S
from apps.site.models import Station

OFFLINE_AFTER_S = 2.5
MISSION_ID = re.compile(r'\bm(\d+)-')


class FleetHarness:
    """scenario: one, or a list of several on different floors of one site, all run by the one FMS (S11).
    keep_sent=False keeps no list of what the FMS sent (a week of it does not fit in memory)."""

    def __init__(self, scenario, seed=None, record_events=False, keep_sent=True):
        routing.forget()
        graph.forget()
        scenarios = list(scenario) if isinstance(scenario, (list, tuple)) else [scenario]
        from apps.map.signing import public_key_b64
        self.versions, self.robots, sims = [], {}, []
        for one in scenarios:
            version, robots = prepare(one)
            self.versions.append(version)
            self.robots.update(robots)
            sims.append(Simulation(one, seed, map_id=version.vda_map_id, t0=EPOCH, map_key=public_key_b64()))
        self.version = self.versions[0]
        self.sim = sims[0] if len(sims) == 1 else Building(sims)
        self.reports = []   # change candidates since the dispatcher last ran: [(robot key, candidate)]
        self.map_sent = []  # (elapsed, serial, whether the robot was busy) for each map sent (apps.map.push)
        self.dispatcher = Dispatcher()
        self.traffic = self.dispatcher.traffic
        self.live, self.seen = {}, {}
        floor_stations = [{s.name: s for s in Station.objects.filter(floor=v.floor)} for v in self.versions]
        self.stations = floor_stations[0]
        # (spec, its floor's stations), in time order; on one floor, as the scenario lists them.
        self.workload = sorted(((spec, stations) for one, stations in zip(scenarios, floor_stations)
                                for spec in one.mission_list(seed)), key=lambda pair: pair[0].at)
        self.missions = []
        self._index = {}   # mission pk -> order asked, for the trace
        self.keep_sent = keep_sent
        self.sent = []
        # Every message both ways, with mission ids as their order of arrival: two runs in one database give
        # their missions different primary keys, which the order ids carry (the simulator's own trace has them).
        self.trace = hashlib.sha256()
        # A bridge that has fallen behind: robots still count as heard from (online), but their live state
        # stops changing, as when the bridge's backlog grows.
        self.bridge_behind = False
        self.stopped = set()   # robot keys under a fleet stop, as fleetcore keeps them
        # Each robot's lowest battery (%), from the simulator's own energy, not from what the FMS was told.
        self.lowest = {serial: 100.0 for serial in self.sim.robots}
        self.record_events = record_events
        self._last_snapshot = {}
        self._offline = set()

    @property
    def now(self):
        return self.sim.now

    def live_view(self):
        out = {}
        for key, state in self.live.items():
            out[key] = {**state, 'online': self.now - self.seen.get(key, -1e9) <= OFFLINE_AFTER_S}
        return out

    def submit(self, spec, stations=None):
        stations = self.stations if stations is None else stations
        when = datetime.fromtimestamp(self.now, timezone.utc)
        latest = datetime.fromtimestamp(self.now + spec.window_s, timezone.utc) if spec.window_s else None
        mission = submit(None, Request(kind=spec.kind, source=stations.get(spec.source),
                                       destination=stations.get(spec.destination), priority=spec.priority,
                                       mass_kg=spec.mass_kg, handling=spec.handling, latest_delivery=latest,
                                       window_hard=spec.window_hard, duration_s=spec.duration_s),
                         via=Mission.Via.SIMULATOR, now=when)
        self._index[mission.pk] = len(self.missions)
        self.missions.append(mission.pk)
        return mission

    def run(self, seconds, until=None):
        """Runs for up to `seconds` simulated seconds, or until until(harness) is true (checked each second)."""
        per_second = round(1 / DT)
        end = self.sim.elapsed + seconds
        while self.sim.elapsed < end - 1e-9:
            if self.sim.tick % per_second == 0:
                while self.workload and self.workload[0][0].at <= self.sim.elapsed + 1e-9:
                    self.submit(*self.workload.pop(0))
                for serial, robot in self.sim.robots.items():
                    self.sim.deliver(serial, 'instantActions', self.sim.instant(serial, 'fmsHeartbeat'))
                    pct = 100 * robot.energy_wh / robot.model.battery.capacity_wh
                    if pct < self.lowest[serial]:
                        self.lowest[serial] = pct
                if self.record_events:
                    self._watchdog()
                if self.sim.tick % round(DISPATCH_EVERY_S / DT) == 0:
                    reports, self.reports = self.reports, []
                    self._send(self.dispatcher.step(self.now, self.live_view(), reports))
                if until and until(self):
                    return True
            if self.sim.tick % round(TRAFFIC_EVERY_S / DT) == 0:
                self._send(self.traffic.step(self.now, self.live_view()))
            for serial, kind, body in self.sim.step():
                self._trace(f'{serial}/{kind}', body)
                if kind not in ('state', 'visualization', 'mapChanges'):
                    continue
                _, message = decode(str(topic_for(MANUFACTURER, serial, kind)), json.dumps(body).encode())
                key = robot_key(MANUFACTURER, serial)
                if kind == 'mapChanges':   # as the bridge queues them for fleetcore
                    self.reports.extend((key, c.model_dump(mode='json')) for c in message.candidates)
                    continue
                came_online = self.now - self.seen.get(key, -1e9) > OFFLINE_AFTER_S
                self.seen[key] = self.now
                if not self.bridge_behind:
                    previous = dict(self.live.get(key, {}))
                    self.live.setdefault(key, {}).update(live_fields(message))
                    if self.record_events:
                        self._record(serial, key, kind, came_online, previous)
        return False

    def _watchdog(self):
        """fleetcore's watchdog: a robot silent for longer than OFFLINE_AFTER_S goes offline, once."""
        for serial in self.sim.robots:
            key = robot_key(MANUFACTURER, serial)
            heard = self.seen.get(key)
            if heard is not None and key not in self._offline and self.now - heard > OFFLINE_AFTER_S:
                self._offline.add(key)
                events.record(self.robots[serial].pk, RobotEvent.Kind.OFFLINE,
                              {'reason': 'watchdog', 'silent_for_s': round(self.now - heard, 2)},
                              datetime.fromtimestamp(self.now, timezone.utc))

    def _record(self, serial, key, kind, came_online, previous):
        robot_id = self.robots[serial].pk
        at = datetime.fromtimestamp(self.now, timezone.utc)
        if came_online or key in self._offline:
            self._offline.discard(key)
            events.record(robot_id, RobotEvent.Kind.ONLINE, {'by': kind}, at)
        if kind != 'state':
            return
        current = self.live[key]
        for event_kind, payload in events.after_state(previous, current, self._last_snapshot.get(key, -1e9),
                                                      self.now, settings.FLEET_SNAPSHOT_EVERY_S):
            if event_kind == RobotEvent.Kind.STATE:
                self._last_snapshot[key] = self.now
            events.record(robot_id, event_kind, payload, at)

    def fleet_stop(self):
        """A fleet stop, as the API sends it (apps.fleet.stop) and fleetcore then holds it."""
        from apps.fleet.stop import stop_messages
        for serial in self.sim.robots:
            key = robot_key(MANUFACTURER, serial)
            self._send([(key, 'instantActions', stop_messages(key, self.live.get(key, {}), self.now))])
            self.stopped.add(key)
        self.dispatcher.stopped = self.traffic.stopped = self.stopped

    def resume(self, *serials):
        """Resuming robots, as fleetcore does when an operator asks."""
        for serial in serials or list(self.sim.robots):
            key = robot_key(MANUFACTURER, serial)
            self.stopped.discard(key)
            self._send([(key, 'instantActions', {'actions': [{'actionType': 'stopPause', 'actionId': f'resume-{serial}',
                                                               'blockingType': 'NONE', 'actionParameters': []}]})])

    def _send(self, messages):
        for key, kind, body in messages:
            if self.keep_sent:
                self.sent.append((self.sim.elapsed, key, kind, body))
            if kind == 'instantActions' and any(a['actionType'] == 'downloadMap' for a in body['actions']):
                robot = self.sim.robots[key.split('/', 1)[1]]
                busy = robot.next_i < len(robot.nodes) or bool(robot.running or robot.pending) or robot.v != 0
                self.map_sent.append((self.sim.elapsed, robot.serial, busy))
            self._trace(f'fms>{key}/{kind}', body)
            self.sim.deliver(key.split('/', 1)[1], kind, json.loads(json.dumps(body)))

    def _trace(self, where, body):
        text = json.dumps(body, sort_keys=True, separators=(',', ':'))
        text = MISSION_ID.sub(lambda m: f'm#{self._index.get(int(m.group(1)), m.group(1))}-', text)
        self.trace.update(f'{where}:{text}'.encode())

    def mission_states(self):
        return dict(Mission.objects.filter(pk__in=self.missions).values_list('pk', 'status'))
