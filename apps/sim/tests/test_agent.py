"""The virtual robot's behaviour (build spec S4: kinematics, battery, docking, lamp state, injected faults,
change candidates), on the corridor world in helpers.py."""
import math

from django.test import SimpleTestCase

from apps.bridge.vda5050 import MapChanges
from apps.sim.engine import Simulation
from apps.sim.scenario import ActionSpec

from .helpers import Driver, scenario


def errors(state):
    return {(e['errorType'], e['errorLevel']) for e in state['errors']}


class MotionTest(SimpleTestCase):

    def test_drives_its_order_and_stops_on_the_last_node(self):
        d = Driver(scenario()).order(['A', 'B', 'C']).run(20)
        self.assertEqual(d.where(), (9.0, 1.0))
        state = d.last_state()
        self.assertEqual((state['lastNodeId'], state['driving'], state['nodeStates']), ('C', False, []))
        self.assertEqual(state['agvPosition']['mapId'], 'sim')

    def test_keeps_to_its_top_speed_and_the_edges(self):
        sc = scenario(floor={**scenario().floor.model_dump(), 'edges': [['A', 'B', 1.5, {'max_speed': 0.5}],
                                                                       ['B', 'C', 1.5]]})
        d = Driver(sc).order(['A', 'B', 'C']).run(30)
        speeds = [(b['agvPosition']['x'], b['velocity']['vx']) for _, _, k, b in d.messages if k == 'visualization']
        self.assertLessEqual(max(v for x, v in speeds if x < 5), 0.5)
        self.assertLessEqual(max(v for x, v in speeds), 1.2)
        self.assertEqual(d.where(), (9.0, 1.0))

    def test_turns_on_the_spot_at_a_corner(self):
        d = Driver(scenario()).order(['A', 'B', 'CH']).run(25)
        self.assertEqual(d.where(), (5.0, 3.0))
        off_path = [b for _, _, k, b in d.messages if k == 'visualization'
                    and abs(b['agvPosition']['y'] - 1) > 1e-6 and abs(b['agvPosition']['x'] - 5) > 1e-6]
        self.assertEqual(off_path, [], 'it left the route graph')

    def test_never_drives_past_the_last_released_node(self):
        d = Driver(scenario())
        order = d.sim.order('R1', ['A', 'B', 'C', 'D'])
        for item in order['nodes'][2:] + order['edges'][1:]:
            item['released'] = False   # C and D are the horizon
        d.send('order', order).run(30)
        self.assertEqual(d.where(), (5.0, 1.0))
        horizon = [n['nodeId'] for n in d.last_state()['nodeStates'] if not n['released']]
        self.assertEqual(horizon, ['C', 'D'])
        # The update releases C and D: it goes on.
        update = {**d.sim.order('R1', ['B', 'C', 'D']), 'orderId': order['orderId'], 'orderUpdateId': 1}
        for i, node in enumerate(update['nodes']):
            node['sequenceId'] = 2 + 2 * i
        for i, edge in enumerate(update['edges']):
            edge['sequenceId'] = 3 + 2 * i
        d.send('order', update).run(20)
        self.assertEqual(d.where(), (13.0, 1.0))

    def test_refuses_an_order_that_does_not_start_where_it_is(self):
        d = Driver(scenario()).order(['C', 'D']).run(3)
        self.assertIn(('noRouteError', 'WARNING'), errors(d.last_state()))
        self.assertEqual(d.where(), (1.0, 1.0))

    def test_cancel_order_stops_it(self):
        d = Driver(scenario()).order(['A', 'B', 'C', 'D', 'E']).run(4)
        d.instant('cancelOrder')
        d.run(10)
        x, _ = d.where()
        self.assertLess(x, 6)
        self.assertEqual(d.robot.v, 0)


class HeartbeatTest(SimpleTestCase):
    """FMS-TRF-07: without fmsHeartbeat for 3 s the robot finishes its edge, stops at the next node and turns
    its lamp off."""

    def test_stops_at_the_next_node_when_the_heartbeat_stops(self):
        d = Driver(scenario()).run(0.1).order(['A', 'B', 'C', 'D', 'E'])   # one heartbeat first
        lamp = d.instant('startIrradiation', duration_s=600)
        d.run(5.5)
        self.assertTrue(d.robot.lamp_on)
        self.assertEqual(d.action_status(lamp), 'RUNNING')
        d.heartbeat = False
        while d.robot.heartbeat_ok(d.sim.now):
            d.run(0.05)
        d.run(0.05)
        self.assertFalse(d.robot.lamp_on, 'the lamp goes off the moment the heartbeat is lost')
        x_when_lost = d.robot.x
        next_node = min(x for x in (5, 9, 13, 17) if x > x_when_lost)
        self.assertLess(next_node, 17, 'the test needs a node to stop at before the end of the order')
        d.run(30)
        self.assertEqual(d.where(), (float(next_node), 1.0), 'it should finish its edge and stop on the next node')
        self.assertFalse(d.robot.lamp_on)
        # Heartbeats return: it goes on, but the lamp stays off until asked again.
        d.heartbeat = True
        d.run(20)
        self.assertEqual(d.where(), (17.0, 1.0))
        self.assertFalse(d.robot.lamp_on)

    def test_will_not_start_the_lamp_without_a_heartbeat(self):
        d = Driver(scenario())
        d.heartbeat = False
        lamp = d.instant('startIrradiation', duration_s=600)
        d.run(1)
        self.assertEqual(d.action_status(lamp), 'FAILED')
        self.assertFalse(d.robot.lamp_on)


class LampTest(SimpleTestCase):

    def test_reports_the_lamp_and_its_irradiance(self):
        d = Driver(scenario()).run(0.1)
        d.instant('startIrradiation', duration_s=5)
        d.run(2)
        info = {i['infoType']: i['infoReferences'][0]['referenceValue'] for i in d.last_state()['information']}
        self.assertEqual(info['lampState'], 'ON')
        self.assertAlmostEqual(float(info['uvIrradiance']), 1.0, delta=0.03)
        d.run(5)
        self.assertEqual(d.robot.lamp_on, False, 'duration_s ends it')

    def test_the_action_runs_while_the_lamp_is_on(self):
        d = Driver(scenario()).run(0.1)
        lamp = d.instant('startIrradiation', duration_s=5)
        second = d.instant('startIrradiation', duration_s=5)
        d.run(2)
        self.assertEqual((d.action_status(lamp), d.action_status(second)), ('RUNNING', 'FAILED'))
        d.run(5)
        self.assertEqual(d.action_status(lamp), 'FINISHED')

    def test_stop_irradiation_fails_the_cycle_it_cuts_short(self):
        d = Driver(scenario()).run(0.1)
        lamp = d.instant('startIrradiation', duration_s=60)
        d.run(2)
        stop = d.instant('stopIrradiation')
        d.run(0.2)
        self.assertEqual((d.action_status(lamp), d.action_status(stop)), ('FAILED', 'FINISHED'))
        self.assertFalse(d.robot.lamp_on)

    def test_each_interlock_cuts_the_lamp_and_refuses_it(self):
        def pause(r): r.paused = True
        def manual(r): r.take_over('MANUAL')
        def battery(r): r.energy_wh = r.model.battery.capacity_wh * 0.2   # at the reserve is not above it
        trips = {'e-stop': lambda r: r.inject('estop', d.sim.now), 'person': lambda r: r.inject('person', d.sim.now),
                 'lamp has failed': lambda r: r.inject('lamp_failure', d.sim.now), 'paused': pause,
                 'taken the robot over': manual, 'lamp reserve': battery}
        for words, trip in trips.items():
            with self.subTest(words):
                d = Driver(scenario()).run(0.1)
                lamp = d.instant('startIrradiation', duration_s=60)
                d.run(2)
                trip(d.robot)
                d.run(0.2)
                again = d.instant('startIrradiation', duration_s=60)
                d.run(0.2)
                self.assertFalse(d.robot.lamp_on)
                for action in (lamp, again):
                    state = d.robot.action_states[action]
                    self.assertEqual(state['actionStatus'], 'FAILED')
                    self.assertIn(words, state['resultDescription'])

    def test_a_person_ends_the_irradiation(self):
        sc = scenario([{'at': 3, 'robot': 'R1', 'fault': 'person', 'duration_s': 2}])
        d = Driver(sc).run(0.1)
        d.instant('startIrradiation', duration_s=600)
        d.run(2.8)
        self.assertTrue(d.robot.lamp_on)
        d.run(0.2)
        self.assertFalse(d.robot.lamp_on)
        d.run(5)
        self.assertFalse(d.robot.lamp_on, 'it must not come back on by itself')

    def test_a_lamp_failure_is_fatal(self):
        sc = scenario([{'at': 1, 'robot': 'R1', 'fault': 'lamp_failure', 'duration_s': 60}])
        d = Driver(sc).run(0.1)
        d.instant('startIrradiation', duration_s=600)
        d.run(2)
        self.assertFalse(d.robot.lamp_on)
        self.assertIn(('lampFailure', 'FATAL'), errors(d.last_state()))

    def test_lamp_draws_power(self):
        on, off = Driver(scenario()).run(0.1), Driver(scenario()).run(0.1)
        on.instant('startIrradiation', duration_s=600)
        on.run(60)
        off.run(60)
        self.assertAlmostEqual(off.robot.energy_wh - on.robot.energy_wh, 300 / 60, places=1)


class DockingAndBatteryTest(SimpleTestCase):

    def test_docks_and_charges_at_a_charger(self):
        d = Driver(scenario())
        d.order(['A', 'B', 'CH'], {'CH': [ActionSpec(type='finePositioning'), ActionSpec(type='startCharging')]})
        d.run(25)
        self.assertTrue(d.robot.docked)
        self.assertTrue(d.robot.charging)
        self.assertLessEqual(math.hypot(d.robot.x - 5, d.robot.y - 3), 0.05, 'docked within its precision')
        before = d.robot.energy_wh
        d.run(60)
        self.assertAlmostEqual(d.robot.energy_wh - before, (400 - 20) / 60, places=1)
        state = d.last_state()
        self.assertTrue(state['batteryState']['charging'])

    def test_cannot_charge_away_from_a_charger(self):
        d = Driver(scenario())
        action = d.instant('startCharging')
        d.run(1)
        self.assertEqual(d.action_status(action), 'FAILED')
        self.assertIn(('chargingNotPossible', 'WARNING'), errors(d.last_state()))

    def test_an_empty_battery_is_fatal_and_stops_it(self):
        sc = scenario([{'at': 1, 'robot': 'R1', 'fault': 'battery', 'params': {'pct': 0.001}}])
        d = Driver(sc).order(['A', 'B', 'C']).run(10)
        self.assertIn(('batteryEmpty', 'FATAL'), errors(d.last_state()))
        self.assertLess(d.robot.x, 2)
        self.assertEqual(d.last_state()['batteryState']['batteryCharge'], 0)


class FaultTest(SimpleTestCase):

    def test_bumper_stops_it_until_cleared(self):
        sc = scenario([{'at': 4, 'robot': 'R1', 'fault': 'bumper', 'duration_s': 5}])
        d = Driver(sc).order(['A', 'B', 'C', 'D']).run(6)
        self.assertIn(('bumperContact', 'FATAL'), errors(d.last_state()))
        self.assertEqual(d.robot.v, 0)
        held = d.robot.x
        d.run(2.9)
        self.assertEqual(d.robot.x, held)
        d.run(20)
        self.assertEqual(d.where(), (13.0, 1.0))
        self.assertNotIn('bumperContact', {e for e, _ in errors(d.last_state())})

    def test_estop_and_localisation(self):
        sc = scenario([{'at': 1, 'robot': 'R1', 'fault': 'estop', 'duration_s': 2},
                       {'at': 5, 'robot': 'R1', 'fault': 'localisation_lost', 'duration_s': 2}])
        d = Driver(sc).run(1.5)
        self.assertEqual(d.last_state()['safetyState']['eStop'], 'MANUAL')
        d.run(4)
        state = d.last_state()
        self.assertEqual(state['safetyState']['eStop'], 'NONE')
        self.assertFalse(state['agvPosition']['positionInitialized'])
        self.assertIn(('localisationLost', 'FATAL'), errors(state))

    def test_comms_loss_silences_it_both_ways(self):
        sc = scenario([{'at': 2, 'robot': 'R1', 'fault': 'comms_loss', 'duration_s': 5}])
        d = Driver(sc).run(3)
        action = d.instant('startPause')
        d.run(5)
        during = [t for t, _, _, _ in d.messages if 2.05 < t < 7]
        self.assertEqual(during, [])
        self.assertIsNone(d.action_status(action), 'what the FMS sent during the loss never arrived')
        self.assertGreater(len([t for t, *_ in d.messages if t >= 7]), 0)

    def test_pause(self):
        d = Driver(scenario()).order(['A', 'B', 'C']).run(3)
        d.instant('startPause')
        d.run(3)
        held = d.robot.x
        d.run(2)
        self.assertEqual(d.robot.x, held)
        self.assertTrue(d.last_state()['paused'])
        d.instant('stopPause')
        d.run(20)
        self.assertEqual(d.where(), (9.0, 1.0))


class ObstacleTest(SimpleTestCase):

    def test_stops_short_of_an_obstacle_and_reports_it_as_a_change_candidate(self):
        sc = scenario([{'at': 0, 'obstacle': {'name': 'trolley', 'x': 7, 'y': 1, 'radius': 0.3}, 'until': 40}])
        d = Driver(sc).order(['A', 'B', 'C']).run(30)
        self.assertLess(d.robot.x, 7 - 0.3)
        self.assertGreater(d.robot.x, 5)
        self.assertIn(('pathBlocked', 'WARNING'), errors(d.last_state()))
        changes = [b for _, _, k, b in d.messages if k == 'mapChanges']
        self.assertGreaterEqual(len(changes), 2)
        times = [t for t, _, k, _ in d.messages if k == 'mapChanges']
        self.assertGreaterEqual(min(b - a for a, b in zip(times, times[1:])), 1 - 1e-6, 'at most once a second')
        for body in changes:
            message = MapChanges.model_validate(body)
            x, y = message.candidates[0].geometry['coordinates']
            self.assertLess(math.hypot(x - 7, y - 1), 0.5)
        d.run(20)   # the trolley goes at 40 s
        self.assertEqual(d.where(), (9.0, 1.0))

    def test_stops_behind_another_robot(self):
        sc = scenario(robots=[{'serial': 'R1', 'model': 'UV', 'node': 'A'}, {'serial': 'R2', 'model': 'UV', 'node': 'C'}])
        d = Driver(sc).order(['A', 'B', 'C', 'D']).run(30)
        self.assertLess(d.robot.x, 9 - 0.7)
        self.assertEqual(d.robot.blocked_by, 'robot R2')


class SeededTest(SimpleTestCase):

    def test_the_seed_decides_the_noise(self):
        def run(seed):
            d = Driver(Simulation(scenario(), seed))
            d.order(['A', 'B', 'CH'], {'CH': [ActionSpec(type='finePositioning')]}).run(25)
            return d.robot.x, d.robot.y, d.sim.trace.hexdigest()
        self.assertEqual(run(3), run(3))
        self.assertNotEqual(run(3), run(4))
