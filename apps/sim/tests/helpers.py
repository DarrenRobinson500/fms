"""A small world for agent tests: a straight corridor A-B-C-D-E along y = 1, a charger CH off B, and a UV
robot at A.

    y=3            CH
                   |
    y=1   A ------ B ------ C ------ D ------ E
         x=1      x=5      x=9      x=13     x=17
"""
import json

import yaml

from apps.sim.engine import DT, Simulation
from apps.sim.scenario import parse_world

BASE = {
    'name': 'corridor', 'duration_min': 10, 'site': 'Sim test',
    'floor': {'name': 'Ground', 'map': {'width_m': 20, 'height_m': 5},
              'nodes': {'A': [1, 1], 'B': [5, 1], 'C': [9, 1], 'D': [13, 1], 'E': [17, 1], 'CH': [5, 3]},
              'edges': [['A', 'B', 1.5], ['B', 'C', 1.5], ['C', 'D', 1.5], ['D', 'E', 1.5], ['B', 'CH', 1.2]],
              'stations': [{'name': 'Charger', 'node': 'CH', 'kind': 'charger'}]},
    'robot_models': [{'name': 'UV', 'footprint_length_m': 0.7, 'footprint_width_m': 0.6, 'max_speed_mps': 1.2,
                      'min_run_width_m': 0.8, 'capabilities': ['uv_surface'], 'lamp_irradiance_w_m2': 1.0,
                      'battery': {'capacity_wh': 500, 'idle_w': 20, 'drive_w': 100, 'lamp_w': 300,
                                  'charge_w': 400}}],
    'robots': [{'serial': 'R1', 'model': 'UV', 'node': 'A', 'battery_pct': 50}],
}


def scenario(script=(), **changes):
    data = {**BASE, **changes, 'script': list(script)}
    return parse_world(yaml.safe_dump(data), 'test')


class Driver:
    """Steps a simulation, playing the FMS's heartbeat (once a simulated second) unless told not to."""

    def __init__(self, sim_or_scenario, seed=None):
        self.sim = sim_or_scenario if isinstance(sim_or_scenario, Simulation) else Simulation(sim_or_scenario, seed)
        self.heartbeat = True
        self.messages = []   # (elapsed, serial, kind, body)

    @property
    def robot(self):
        return self.sim.robots['R1']

    def run(self, seconds):
        for _ in range(round(seconds / DT)):
            if self.heartbeat and self.sim.tick % round(1 / DT) == 0:
                for serial in self.sim.robots:
                    self.sim.deliver(serial, 'instantActions', self.sim.instant(serial, 'fmsHeartbeat'))
            for serial, kind, body in self.sim.step():
                self.messages.append((self.sim.elapsed, serial, kind, json.loads(json.dumps(body))))
        return self

    def send(self, kind, body, serial='R1'):
        self.sim.deliver(serial, kind, body)
        return self

    def order(self, route, actions=None, serial='R1'):
        return self.send('order', self.sim.order(serial, route, actions), serial)

    def instant(self, kind, serial='R1', **params):
        body = self.sim.instant(serial, kind, params)
        self.send('instantActions', body, serial)
        return body['actions'][0]['actionId']

    def last_state(self, serial='R1'):
        return next(b for _, s, k, b in reversed(self.messages) if s == serial and k == 'state')

    def action_status(self, action_id, serial='R1'):
        return self.sim.robots[serial].action_states.get(action_id, {}).get('actionStatus')

    def where(self):
        return round(self.robot.x, 3), round(self.robot.y, 3)
