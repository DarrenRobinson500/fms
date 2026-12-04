"""Traffic API: the mirrored reservations, and an operator releasing an offline robot's (audited; refused
for a robot that is online)."""
import json
import time

from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.robot.live import ONLINE, SEEN, TRAFFIC, TRAFFIC_RELEASE, state_key
from apps.robot.tests.helpers import RedisMixin, make_robot


class TrafficApiTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        self.robot = make_robot()
        _, token = make_user(email='ops@fleet.test', functions=['OPERATOR'])
        self.as_user(token)

    def test_reservations_are_read_from_the_mirror(self):
        self.assertEqual(self.client.get('/api/traffic/reservations/').data['robots'], {})
        self.redis.set(TRAFFIC, json.dumps({'at': 1.0, 'robots': {'acme/R1': {'held': ['1|n:A']}}, 'stats': {}}))
        self.assertEqual(self.client.get('/api/traffic/reservations/').data['robots']['acme/R1']['held'], ['1|n:A'])

    def test_releasing_an_offline_robot_asks_fleetcore_and_is_audited(self):
        url = f'/api/traffic/robots/{self.robot.pk}/release/'
        self.assertEqual(self.post(url, {}).status_code, 400)   # a reason is needed
        res = self.post(url, {'reason': 'pushed to the side by hand'})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(self.redis.smembers(TRAFFIC_RELEASE), {'acme/R1'})
        row = AuditLog.objects.get(action='release_reservations')
        self.assertEqual((row.object_id, row.reason), (str(self.robot.pk), 'pushed to the side by hand'))

    def test_an_online_robot_is_not_released(self):
        self.redis.set(state_key('acme/R1'), json.dumps({'x': 1.0, 'received_at': time.time()}))
        self.redis.zadd(SEEN, {'acme/R1': time.time()})
        self.redis.sadd(ONLINE, 'acme/R1')
        res = self.post(f'/api/traffic/robots/{self.robot.pk}/release/', {'reason': 'try'})
        self.assertEqual(res.status_code, 409)
        self.assertFalse(self.redis.smembers(TRAFFIC_RELEASE))
        self.assertEqual(self.post('/api/traffic/robots/999999/release/', {'reason': 'x'}).status_code, 404)
