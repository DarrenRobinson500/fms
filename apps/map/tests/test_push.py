"""Sending robots a new map (FMS-MCH-03, build spec rule 6): signed, newer, and only when the robot is idle;
and traffic going round what the dynamic layer closes."""
import random

from django.test import TestCase
from django.utils import timezone

from apps.core.tests.helpers import make_user
from apps.map import change_services, services, signing
from apps.map.models import MapChange, MapCurrent
from apps.map.push import map_actions
from apps.mission.models import Mission, Status
from apps.mission.tests.harness import FleetHarness
from apps.mission.tests.helpers import ask, at
from apps.robot.live import robot_key
from apps.sim.agent import VirtualRobot
from apps.sim.scenario import load


def shelf_world(**overrides):
    scenario = load('moved_shelf')[0]
    data = scenario.model_dump()
    data.update(missions=[], script=[], **overrides)
    return FleetHarness(type(scenario).model_validate(data))


def propose(h):
    now = timezone.now()
    return MapChange.objects.create(floor=h.version.floor, version=h.version, kind='obstacle', klass='static',
                                    status='proposed', x_m=4.0, y_m=10.25, radius_m=0.5, edges=[['G01', 'ST', 0.1]],
                                    first_seen=now, last_seen=now, passes=3, robots=['MS01', 'MS02'], proposed_at=now)


class RobotRefusesTest(TestCase):
    """What a robot checks, as the simulator does it."""

    def setUp(self):
        self.h = shelf_world()
        self.current = MapCurrent.objects.select_related('version').get(floor=self.h.version.floor)

    def robot(self, key=None):
        model = load('moved_shelf')[0].model('Sim tug 20 kWh')
        return VirtualRobot('T1', model, 'P1', (6, 1), 'floor-old', random.Random(1),
                            map_key=signing.public_key_b64() if key is None else key)

    def send(self, robot, body):
        for action in body['actions']:
            robot._instant(action, 0.0)
        return {a['actionType']: robot.action_states[a['actionId']]['actionStatus'] for a in body['actions']}

    def test_takes_a_signed_newer_map(self):
        r = self.robot()
        self.assertEqual(self.send(r, map_actions(self.current, 'x')), {'downloadMap': 'FINISHED', 'enableMap': 'FINISHED'})
        self.assertEqual((r.map_id, r.map_sequence), (self.current.version.vda_map_id, self.current.sequence))
        self.assertEqual(self.send(r, map_actions(self.current, 'y'))['downloadMap'], 'FAILED', 'not newer')

    def test_refuses_a_map_not_signed_by_the_fms(self):
        body = map_actions(self.current, 'x')
        for p in body['actions'][0]['actionParameters']:
            if p['key'] == 'mapHash':
                p['value'] = '0' * 64
        r = self.robot()
        self.assertEqual(self.send(r, body), {'downloadMap': 'FAILED', 'enableMap': 'FAILED'})
        self.assertEqual(r.map_id, 'floor-old')
        self.assertIn('mapDownloadRefused', [e['errorType'] for e in r.errors()])
        self.assertEqual(self.send(self.robot(key=''), map_actions(self.current, 'z'))['downloadMap'], 'FAILED',
                         'no key provisioned: nothing is trusted')


class PushTest(TestCase):

    def test_a_busy_robot_gets_the_new_map_when_its_mission_is_done(self):
        h = shelf_world(robots=[{'serial': 'MS01', 'model': 'Sim tug 20 kWh', 'node': 'P1'},
                                {'serial': 'MS02', 'model': 'Sim tug 20 kWh', 'node': 'P4'}])
        h.run(3)
        trip = ask(h.stations, source='West 1', destination='East 3', now=at(h.now))
        h.missions.append(trip.pk)
        h.run(30, until=lambda h: Mission.objects.get(pk=trip.pk).status == Status.TO_SOURCE)
        busy = Mission.objects.get(pk=trip.pk).robot.serial
        user, _ = make_user(functions=['SITE_ADMIN'])
        version, _ = change_services.approve(user, propose(h), acknowledge_warnings=True)
        h.run(5)
        sent = {serial for _, serial, _ in h.map_sent}
        self.assertNotIn(busy, sent, 'under way: not yet')
        self.assertEqual(len(sent), 1, 'the idle one at once')
        self.assertNotIn(Mission.objects.get(pk=trip.pk).status, ('cancelled', 'queued'),
                         'its mission carries on, on the old map')
        h.run(600, until=lambda h: h.sim.robots[busy].map_id == version.vda_map_id)
        self.assertEqual(Mission.objects.get(pk=trip.pk).status, Status.CLOSED)
        self.assertEqual({r.map_id for r in h.sim.robots.values()}, {version.vda_map_id})
        self.assertFalse([s for s in h.map_sent if s[2]], 'nothing sent to a robot on the move')
        # Orders sent while it was on the old map named the old map.
        old = h.version.vda_map_id
        orders = [b for _, key, kind, b in h.sent if kind == 'order' and key == robot_key('fleetsim', busy)]
        self.assertEqual({n['nodePosition']['mapId'] for n in orders[0]['nodes']}, {old})

    def test_a_rollback_is_newer_too(self):
        h = shelf_world()
        user, _ = make_user(functions=['SITE_ADMIN'])
        v2, _ = change_services.approve(user, propose(h), acknowledge_warnings=True)
        h.run(30)
        self.assertEqual({r.map_id for r in h.sim.robots.values()}, {v2.vda_map_id})
        services.rollback(user, h.version.floor, h.version, 'shelf moved back')
        self.assertEqual(MapCurrent.objects.get(floor=h.version.floor).sequence, 3)
        h.run(30)
        self.assertEqual({r.map_id for r in h.sim.robots.values()}, {h.version.vda_map_id})


class DynamicLayerTest(TestCase):

    def test_a_route_not_yet_released_goes_round_a_hazard(self):
        h = shelf_world(robots=[{'serial': 'MS01', 'model': 'Sim tug 20 kWh', 'node': 'P1'},
                                {'serial': 'MS02', 'model': 'Sim tug 20 kWh', 'node': 'P4'}])
        h.run(3)
        trip = ask(h.stations, source='West 1', destination='West 3', now=at(h.now))
        h.missions.append(trip.pk)
        h.run(10, until=lambda h: Mission.objects.get(pk=trip.pk).robot_id is not None)
        key = robot_key('fleetsim', Mission.objects.get(pk=trip.pk).robot.serial)
        plan = h.traffic.plans[key]
        self.assertIn(('G01', 'G01_02'), list(zip(plan.nodes, plan.nodes[1:])), 'the way it means to go')
        # A spill reported on the aisle it has yet to reach: closed at once.
        h.reports.append((robot_key('fleetsim', 'MS02'), {'geometry': {'type': 'Point', 'coordinates': [6.0, 16.0]},
                                                         'kind': 'hazard', 'extentM': 0.3, 'confidence': 0.9}))
        h.run(2)
        plan = h.traffic.plans[key]
        self.assertNotIn(('G01', 'G01_02'), list(zip(plan.nodes, plan.nodes[1:])))
        h.run(600, until=lambda h: Mission.objects.get(pk=trip.pk).status == Status.CLOSED)
        self.assertEqual(Mission.objects.get(pk=trip.pk).status, Status.CLOSED)
        self.assertEqual(h.sim.collisions, [])
