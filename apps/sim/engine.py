"""The simulation: a scenario's virtual robots, stepped together with a fixed time step.

Everything that happens in a run comes from the scenario and the seed: each robot draws from its own
generator seeded with (seed, serial), robots are stepped in serial order, scripted events fire in script
order, and time advances in whole steps of DT. So the same scenario and seed give the same messages, byte
for byte; trace_sha256 hashes every message the robots send, which is how a test proves it (build spec S4).

The engine does no I/O. runner.py carries its messages: straight back into it (headless, where the runner
also plays the FMS's heartbeat) or over MQTT to the real bridge (live).

Scripted orders, faults and obstacles are the scenario's director acting on the world, not the FMS: they go
straight to the robot, as a person standing by it would. The FMS sends its own orders from S5.
"""
import hashlib
import json
import random
from collections import Counter
from datetime import datetime, timezone

from apps.bridge.vda5050 import vda_time

from .agent import VirtualRobot

DT = 0.05
EPOCH = 1767225600.0   # 2026-01-01T00:00:00Z: when a headless run starts, so its timestamps repeat too
MANUFACTURER = 'fleetsim'


class World:
    """What the robots share: chargers and the obstacles present now."""

    def __init__(self, scenario):
        self.chargers = {s.node for s in scenario.floor.stations if s.kind == 'charger'}
        self.obstacles = {}   # name -> (x, y, radius, until or None)
        self.now = 0.0

    def is_charger(self, node):
        return node in self.chargers

    def obstacles_at(self):
        return [(name, x, y, r) for name, (x, y, r, until) in sorted(self.obstacles.items())
                if until is None or self.now < until]


class Simulation:

    def __init__(self, scenario, seed=None, map_id='sim', t0=EPOCH):
        self.scenario = scenario
        self.seed = scenario.seed if seed is None else seed
        self.map_id = map_id
        self.t0 = t0
        self.tick = 0
        self.world = World(scenario)
        self.world.now = t0
        nodes = scenario.floor.nodes
        self.robots = {}
        for spec in sorted(scenario.robot_list(), key=lambda r: r.serial):
            rng = random.Random(f'{self.seed}:{spec.serial}')
            self.robots[spec.serial] = VirtualRobot(spec.serial, scenario.model(spec.model), spec.node,
                                                    nodes[spec.node], map_id, rng, MANUFACTURER,
                                                    spec.battery_pct, self.world)
        self.script = sorted(enumerate(scenario.script), key=lambda pair: (pair[1].at, pair[0]))
        self.next_step = 0
        self.inbox = {serial: [] for serial in self.robots}
        self.edges = {}
        for a, b, _width, options in scenario.floor.edge_list():
            self.edges[(a, b)] = options
            if not options.get('one_way'):
                self.edges[(b, a)] = options
        self.trace = hashlib.sha256()
        self.counts = Counter()
        self.orders_sent = 0

    @property
    def now(self):
        return self.t0 + self.tick * DT

    @property
    def elapsed(self):
        return self.tick * DT

    def done(self):
        return self.elapsed >= self.scenario.duration_s - 1e-9

    def deliver(self, serial, kind, body):
        """A message for a robot (order or instantActions), taken at the start of the next step."""
        if serial in self.inbox:
            self.inbox[serial].append((kind, body))

    def _header(self, serial):
        self.orders_sent += 1
        return {'headerId': self.orders_sent, 'timestamp': vda_time(datetime.fromtimestamp(self.now, timezone.utc)),
                'version': '2.0.0', 'manufacturer': MANUFACTURER, 'serialNumber': serial}

    def order(self, serial, route, actions=None, order_id=None):
        """A VDA 5050 order along route (node keys), every node and edge released."""
        actions = actions or {}
        nodes, edges = [], []
        for i, key in enumerate(route):
            x, y = self.scenario.floor.nodes[key]
            node_actions = [{'actionType': a.type, 'actionId': f'{serial}-{self.orders_sent + 1}-{i}-{j}',
                             'blockingType': a.blocking,
                             'actionParameters': [{'key': k, 'value': v} for k, v in sorted(a.params.items())]}
                            for j, a in enumerate(actions.get(key, []))]
            nodes.append({'nodeId': key, 'sequenceId': 2 * i, 'released': True,
                          'nodePosition': {'x': x, 'y': y, 'mapId': self.map_id}, 'actions': node_actions})
        for i, (a, b) in enumerate(zip(route, route[1:])):
            edge = {'edgeId': f'{a}-{b}', 'sequenceId': 2 * i + 1, 'released': True, 'startNodeId': a,
                    'endNodeId': b, 'actions': []}
            if self.edges.get((a, b), {}).get('max_speed'):
                edge['maxSpeed'] = float(self.edges[(a, b)]['max_speed'])
            edges.append(edge)
        header = self._header(serial)
        return {**header, 'orderId': order_id or f'{serial}-order-{header["headerId"]}', 'orderUpdateId': 0,
                'nodes': nodes, 'edges': edges}

    def instant(self, serial, kind, params=None, action_id=None):
        header = self._header(serial)
        return {**header, 'actions': [{'actionType': kind, 'actionId': action_id or f'{kind}-{header["headerId"]}',
                                       'blockingType': 'NONE',
                                       'actionParameters': [{'key': k, 'value': v}
                                                            for k, v in sorted((params or {}).items())]}]}

    def _fire(self, step):
        robot = self.robots.get(step.robot) if step.robot else None
        if step.order is not None:
            self.deliver(step.robot, 'order', self.order(step.robot, step.order, step.actions))
        elif step.instant is not None:
            self.deliver(step.robot, 'instantActions', self.instant(step.robot, step.instant, step.params))
        elif step.fault is not None:
            robot.inject(step.fault, self.now, step.duration_s, step.params)
        elif step.obstacle is not None:
            o = step.obstacle
            until = self.t0 + step.until if step.until is not None else None
            self.world.obstacles[o.name] = (o.x, o.y, o.radius, until)

    def step(self):
        """Advances one DT. Returns the robots' messages: [(serial, kind, body)]."""
        self.tick += 1
        now = self.now
        self.world.now = now
        while self.next_step < len(self.script) and self.script[self.next_step][1].at <= self.elapsed + 1e-9:
            self._fire(self.script[self.next_step][1])
            self.next_step += 1
        robots = list(self.robots.values())
        for serial, robot in self.robots.items():
            inbox, self.inbox[serial] = self.inbox[serial], []
            if robot.link_up:   # comms_loss: what the FMS sends is lost too
                for kind, body in inbox:
                    robot.receive(kind, body, now)
        for robot in robots:
            robot.step(DT, now, robots)
        out = []
        for serial, robot in self.robots.items():
            for kind, body in robot.outbound(now):
                self.trace.update(f'{serial}/{kind}:'.encode())
                self.trace.update(json.dumps(body, sort_keys=True, separators=(',', ':')).encode())
                self.counts[kind] += 1
                out.append((serial, kind, body))
        return out

    def stats(self):
        return {'sim_seconds': round(self.elapsed, 3), 'robots': len(self.robots),
                'messages': dict(sorted(self.counts.items())), 'trace_sha256': self.trace.hexdigest()}


def run_headless(scenario, seed=None, duration_s=None, on_messages=None):
    """Runs a scenario with nothing outside it: the runner plays the FMS by sending each robot fmsHeartbeat
    once a simulated second. Returns the simulation (stats(), robots) when it has run duration_s."""
    sim = Simulation(scenario, seed)
    end = scenario.duration_s if duration_s is None else duration_s
    beat_every = round(1.0 / DT)
    beats = 0
    while sim.elapsed < end - 1e-9:
        if sim.tick % beat_every == 0:
            beats += 1
            for serial in sim.robots:
                sim.deliver(serial, 'instantActions',
                            sim.instant(serial, 'fmsHeartbeat', action_id=f'hb-{beats}'))
        messages = sim.step()
        if on_messages:
            on_messages(sim, messages)
    return sim
