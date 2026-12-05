"""Small worlds for traffic tests, each built for one situation, and a harness run with plans given straight
to traffic (no missions), with the simulator as referee."""
import yaml

from apps.mission.tests.harness import FleetHarness
from apps.sim.scenario import parse_world
from apps.traffic.manager import Plan

TUG = {'name': 'Sim tug', 'footprint_length_m': 1.0, 'footprint_width_m': 0.6, 'max_speed_mps': 1.2,
       'min_run_width_m': 0.9, 'payload_kg': 100,
       'battery': {'capacity_wh': 20000, 'idle_w': 25, 'drive_w': 180, 'charge_w': 600}}

# A wide aisle A - L - M - R - B (2 m: robots may pass in it, one per direction per edge), with a 1.2 m spur
# from M to a passing place X.
AISLE = {'nodes': {'A': [2, 5], 'L': [6, 5], 'M': [10, 5], 'R': [14, 5], 'B': [18, 5], 'X': [10, 9]},
         'passing': ['X'],
         'edges': [['A', 'L', 2.0], ['L', 'M', 2.0], ['M', 'R', 2.0], ['R', 'B', 2.0], ['M', 'X', 1.2]]}

# Two rooms joined by a 1 m corridor WC - K1 - K2 - EC: one robot in it at a time, whichever way it goes.
CORRIDOR = {'nodes': {'W1': [2, 3], 'W2': [2, 7], 'WC': [6, 5], 'K1': [10, 5], 'K2': [14, 5], 'EC': [18, 5],
                      'E1': [22, 3], 'E2': [22, 7]},
            'edges': [['W1', 'WC', 2.0], ['W2', 'WC', 2.0], ['WC', 'K1', 1.0], ['K1', 'K2', 1.0],
                      ['K2', 'EC', 1.0], ['EC', 'E1', 2.0], ['EC', 'E2', 2.0]]}


def world(layout, robots):
    """robots: {serial: start node}."""
    data = {'name': 'traffic_test', 'duration_min': 10, 'site': 'Traffic test',
            'floor': {'name': 'Hall', 'map': {'width_m': 24, 'height_m': 12, 'resolution_m': 0.2}, **layout},
            'robot_models': [TUG],
            'robots': [{'serial': s, 'model': 'Sim tug', 'node': n} for s, n in robots.items()]}
    return FleetHarness(parse_world(yaml.safe_dump(data, sort_keys=False), 'test'))


def key(serial):
    return f'fleetsim/{serial}'


def go(h, serial, nodes, priority='normal', at=None):
    """Gives a robot a route, as the dispatcher would."""
    h.traffic.start(key(serial), Plan(f'{serial}-{len(h.sent)}-{round(h.now)}', list(nodes), priority=priority),
                    h.now if at is None else at)


def arrived(h, *serials):
    return all(not h.traffic.busy(key(s)) and h.live.get(key(s), {}).get('last_node_id') == node
               for s, node in serials)


def collisions(h):
    return h.sim.stats()['collisions']
