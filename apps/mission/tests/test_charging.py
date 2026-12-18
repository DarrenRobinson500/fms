"""Charging (S8, FMS spec 10) in the charging_day world: the 3 x 3 grid with chargers C1 and C2 off G12 and C3
off G10, run in-process with the simulator (harness.py)."""
from django.test import TestCase, override_settings, tag

import yaml

from apps.fleet.models import Alert
from apps.mission import energy
from apps.mission.allocator import INF, Need, Offer, can_do
from apps.mission.models import Mission, Status, StatusLog
from apps.robot.models import RobotModel
from apps.sim.scenario import load, parse_world

from .harness import FleetHarness
from .helpers import ask, at

MODEL = 'Sim small tug'


def charging_world(robots, chargers=('C1', 'C2', 'C3'), missions=(), **levels):
    """robots: [(serial, start node, battery %)]. chargers: which of the three stay chargers (the rest become
    pickups). levels: the model's charge levels (opportunistic_pct, must_pct, critical_pct, reserve_pct)."""
    data = load('charging_day')[0].model_dump(mode='json')
    for station in data['floor']['stations']:
        if station['kind'] == 'charger' and station['node'] not in chargers:
            station['kind'] = 'pickup'
    data['robots'] = [{'serial': s, 'model': MODEL, 'node': n, 'battery_pct': b} for s, n, b in robots]
    data['missions'] = list(missions)
    if levels:
        data['robot_models'][0]['charge'] = levels
    return FleetHarness(parse_world(yaml.safe_dump(data, sort_keys=False), 'test'))


def charges(serial=None):
    qs = Mission.objects.filter(kind=Mission.Kind.CHARGE)
    return qs.filter(robot__serial=serial) if serial else qs


def statuses(mission):
    return list(StatusLog.objects.filter(mission=mission).values_list('to_status', flat=True))


def key(serial):
    return f'fleetsim/{serial}'


class EnergyTest(TestCase):

    def setUp(self):
        self.model = RobotModel(battery_capacity_wh=300, power_idle_w=25, power_drive_w=180, power_lamp_w=300,
                                charge_power_w=600)

    def test_levels_follow_the_models_thresholds(self):
        level = energy.level
        self.assertEqual([level(self.model, p) for p in (None, 80, 59, 24, 14)],
                         [energy.Level.FINE, energy.Level.FINE, energy.Level.OPPORTUNISTIC, energy.Level.MUST,
                          energy.Level.CRITICAL])

    def test_a_trip_costs_idle_and_full_drive_power_and_the_lamp_its_own(self):
        self.assertAlmostEqual(energy.wh(self.model, travel_s=3600), 205)
        self.assertAlmostEqual(energy.wh(self.model, still_s=3600, lamp_s=600), 25 + 50)
        self.assertEqual(energy.wh(self.model, travel_s=INF), INF)

    def test_a_mission_must_leave_the_reserve_at_a_charger(self):
        # 300 Wh: 3 Wh is 1%. 30% less 9% for the mission and 6% to the charger leaves 15%: just enough.
        self.assertTrue(energy.enough(self.model, 30, 27, 18))
        self.assertFalse(energy.enough(self.model, 30, 27, 21))
        self.assertTrue(energy.enough(self.model, None, 1000, 1000))

    def test_the_allocator_uses_each_models_must_charge_level(self):
        need = Need(id=1, priority='normal', capabilities=frozenset({'transport'}), floor_id=1)
        offer = Offer(id=1, capabilities=frozenset({'transport'}), payload_kg=10, battery_pct=30, floor_id=1,
                      must_pct=35)
        self.assertFalse(can_do(need, offer))
        self.assertTrue(can_do(need, Offer(**{**offer.__dict__, 'must_pct': 25})))


class ChargingTest(TestCase):

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_an_idle_robot_below_the_opportunistic_level_charges_then_parks(self):
        h = charging_world([('CT01', 'G11', 50)])
        h.run(300)
        [mission] = charges('CT01')
        self.assertEqual(mission.destination.name, 'Charger 1')   # C1 and C2 tie for nearest; C3 is further
        self.assertEqual(mission.requested_via, 'fms')
        self.assertTrue(h.sim.robots['CT01'].charging)
        self.assertEqual(mission.status, Status.CHARGING)
        docks = [a for _, _, kind, body in h.sent if kind == 'order' for n in body['nodes'] for a in n['actions']
                 if a['actionType'] == 'finePositioning']
        self.assertEqual(docks[0]['actionParameters'], [{'key': 'stationName', 'value': 'Charger 1'},
                                                        {'key': 'stationType', 'value': 'charger'}])
        h.run(2400)   # 50% to 98% of 300 Wh at 575 W net: about 15 minutes
        mission.refresh_from_db()
        self.assertEqual(statuses(mission), ['requested', 'assigned', 'to_charger', 'charging', 'closed'])
        self.assertEqual(list(mission.tasks.values_list('kind', 'status')),
                         [('navigate', 'done'), ('dock', 'done'), ('charge', 'done')])
        robot = h.sim.robots['CT01']
        self.assertFalse(robot.charging)
        self.assertIn(robot.last_node_id, {'P1', 'P2', 'P3', 'P4', 'P5', 'P6'}, 'charged, it parked')

    def test_setting_a_position_on_the_way_to_a_charger_is_not_a_failed_charge(self):
        h = charging_world([('A', 'G00', 20)])
        self.assertTrue(h.run(60, until=lambda h: charges('A').filter(status='to_charger').exists()))
        h.run(2)
        # As fleetcore does it: the cancel goes out, and the robot may answer before the dispatcher's next step.
        order, robot = charges('A').get().order_id, h.sim.robots['A']
        robot.receive('instantActions', {'actions': [{'actionType': 'cancelOrder', 'actionId': f'{order}-cancel'}]}, h.now)
        h.run(0.5)   # its answer is in, the next dispatch step is not yet
        h.dispatcher.positioned.add(key('A'))
        h.run(60)
        self.assertEqual(charges('A').order_by('pk').first().status, 'closed')
        self.assertFalse(Alert.objects.filter(kind=Alert.Kind.MISSION_FAILED).exists())
        self.assertGreater(charges('A').count(), 1, 'sent to charge again')

    def test_a_robot_above_the_opportunistic_level_parks_without_charging(self):
        h = charging_world([('CT01', 'G11', 70)])
        h.run(120)
        self.assertFalse(charges().exists())

    def test_a_robot_below_must_charge_charges_before_working_then_takes_the_mission(self):
        h = charging_world([('CT01', 'G11', 20)])
        h.run(3)
        mission = ask(h.stations, source='West 1', destination='East 1', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(60)
        mission.refresh_from_db()
        self.assertEqual(mission.status, Status.QUEUED, 'no mission below must-charge')
        [charge] = charges('CT01')
        self.assertEqual(charge.note, 'must charge')
        h.run(1200, until=lambda h: Mission.objects.get(pk=mission.pk).robot_id is not None)
        charge.refresh_from_db()
        self.assertEqual(charge.status, Status.CLOSED)
        self.assertIn(f'for mission {mission.pk}', charge.log.last().reason)
        self.assertGreaterEqual(h.live[key('CT01')]['battery'], 60, 'charged to its opportunistic level first')
        self.assertIn(('fleetsim/CT01', 'stopCharging'), [(robot, a['actionType']) for _, robot, kind, body in h.sent
                                                          if kind == 'instantActions' for a in body['actions']])
        h.run(600, until=lambda h: Mission.objects.get(pk=mission.pk).status == Status.CLOSED)
        self.assertEqual(Mission.objects.get(pk=mission.pk).status, Status.CLOSED)

    def test_a_robot_gone_critical_gives_back_unstarted_work_and_charges(self):
        h = charging_world([('CT01', 'G00', 90)])
        h.run(3)
        mission = ask(h.stations, source='East 3', destination='West 1', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(4, until=lambda h: Mission.objects.get(pk=mission.pk).status == Status.TO_SOURCE)
        h.sim.robots['CT01'].inject('battery', h.sim.now, params={'pct': 12})
        h.run(10)
        mission.refresh_from_db()
        self.assertEqual(mission.status, Status.QUEUED)
        self.assertIn('battery critical (12%), gone to charge', mission.log.last().reason)
        [charge] = charges('CT01')
        self.assertEqual((charge.priority, charge.note), ('high', 'battery critical'))
        alert = Alert.objects.get(key='battery:fleetsim/CT01')
        self.assertEqual((alert.severity, alert.cleared_at), ('critical', None))
        h.run(600)
        alert.refresh_from_db()
        self.assertIsNotNone(alert.cleared_at, 'cleared once charged above critical')

    def test_no_mission_that_would_leave_less_than_the_reserve_at_a_charger(self):
        h = charging_world([('CT01', 'G11', 41)], reserve_pct=40)
        h.run(3)
        mission = ask(h.stations, source='West 1', destination='East 3', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(15)
        mission.refresh_from_db()
        self.assertEqual(mission.status, Status.QUEUED, 'the trip and the way to a charger leave under 40%')
        self.assertTrue(charges('CT01').exists(), 'it went to charge instead')

    @override_settings(FLEET_PEAK_CHARGING_FRACTION=0.25)
    def test_while_missions_wait_only_a_fraction_of_the_fleet_charges_for_opportunity(self):
        h = charging_world([('CT01', 'P1', 50), ('CT02', 'P2', 50), ('CT03', 'P3', 50), ('CT04', 'P4', 50)])
        h.run(3)
        # Waiting work: a mission for a time far ahead stays queued, undispatched.
        ask(h.stations, source='West 1', destination='East 1', now=at(h.now), earliest_pickup=at(h.now + 86400))
        h.run(60)
        self.assertEqual(charges().count(), 1, 'a quarter of four robots')
        Mission.objects.filter(kind='transport').update(status=Status.CANCELLED)
        h.run(30)
        self.assertEqual(charges().count(), 3, 'with no work waiting, every free charger is used')

    def test_a_robot_that_must_charge_takes_the_charger_of_one_charging_for_opportunity(self):
        h = charging_world([('CT01', 'G12', 40), ('CT02', 'G00', 50)], chargers=('C1',))
        h.run(200, until=lambda h: charges('CT01').filter(status=Status.CHARGING).exists())
        h.run(30)
        self.assertEqual(charges('CT02').count(), 0, 'at 50% CT02 is only opportunistic: it waits')
        h.sim.robots['CT02'].inject('battery', h.sim.now, params={'pct': 20})
        h.run(300, until=lambda h: charges('CT02').filter(status=Status.CHARGING).exists())
        first = charges('CT01').get()
        self.assertEqual(first.status, Status.CLOSED)
        self.assertIn('made way for Sim CT02', first.log.last().reason)
        self.assertTrue(charges('CT02').filter(status=Status.CHARGING).exists())
        self.assertTrue(h.sim.robots['CT02'].charging)

    def test_a_robot_that_must_charge_but_can_reach_no_charger_is_an_alert(self):
        h = charging_world([('CT01', 'G11', 20)], chargers=())
        h.run(20)
        alert = Alert.objects.get(key='charger:fleetsim/CT01')
        self.assertEqual(alert.severity, 'critical')
        self.assertIn('can reach no charger', alert.message)


class ParkingTest(TestCase):

    def test_an_idle_robot_parks_near_where_missions_have_lately_begun(self):
        h = charging_world([('CT01', 'G11', 100)])
        h.run(3)
        for _ in range(5):   # recent work all on the west side
            m = ask(h.stations, source='West 2', destination='West 3', now=at(h.now))
            Mission.objects.filter(pk=m.pk).update(status=Status.CLOSED)
        h.run(120)
        self.assertEqual(h.sim.robots['CT01'].last_node_id, 'P5', 'P5 is beside West 2')

    def test_with_no_recent_work_it_parks_at_the_nearest_space(self):
        h = charging_world([('CT01', 'G21', 100)])
        h.run(120)
        self.assertEqual(h.sim.robots['CT01'].last_node_id, 'P6')


class FloorsFromOneLayoutTest(TestCase):
    """Two floors of the week, built from one layout, so their node names are the same: a robot on one floor does
    not take a charger or a parking space on the other (the first 7-day run, CONVENTIONS 121)."""

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_each_floor_charges_and_parks_its_own_robots(self):
        floors = [load(f'week_level{level}')[0].model_copy(update={'missions': [], 'script': []}) for level in (0, 1)]
        h = FleetHarness(floors)
        h.run(900)
        for level in (0, 1):   # T3 to T5 start at 55, 40 and 25%: below the opportunistic level, three chargers each
            for n in (3, 4, 5):
                self.assertTrue(charges(f'L{level}T{n}').exists(), f'L{level}T{n} was never sent to charge')
        h.run(1800)
        for serial, robot in h.sim.robots.items():   # charged, then parked on a space of its own floor's six
            self.assertRegex(robot.last_node_id, r'^P\d$', f'{serial} left at {robot.last_node_id}')
        for level in (0, 1):
            nodes = [r.last_node_id for s, r in h.sim.robots.items() if s.startswith(f'L{level}')]
            self.assertEqual(len(set(nodes)), 5, nodes)
