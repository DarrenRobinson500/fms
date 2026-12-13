"""The live map's feed (/ws/fleet/<floor>/): only for someone signed in with the operator app; robots twice a
second with their live state; traffic, missions, alerts and fleet stops as they change."""
import asyncio
import json
import time

from channels.testing import WebsocketCommunicator
from django.test import TransactionTestCase, override_settings

from apps.core.tests.helpers import make_user
from apps.fleet.alerts import raise_alert
from apps.map.models import MapVersion
from apps.robot.live import ONLINE, SEEN, STOPPED, TRAFFIC, state_key
from apps.robot.tests.helpers import RedisMixin, make_robot
from apps.site.models import Floor, Site
from fleet.asgi import application

ORIGIN = [(b'origin', b'http://localhost')]


class LiveFeedTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        site = Site.objects.create(name='Hospital')
        self.floor = Floor.objects.create(site=site, name='Ground', level=0)
        other = Floor.objects.create(site=site, name='First', level=1)
        make_robot(current_map_version=MapVersion.objects.create(floor=self.floor))
        make_robot(name='Upstairs', serial='R9', current_map_version=MapVersion.objects.create(floor=other))
        _, self.token = make_user(email='ops@fleet.test', functions=['OPERATOR'])
        now = time.time()
        self.redis.set(state_key('acme/R1'), json.dumps({'x': 3.5, 'y': 2.0, 'theta': 1.57, 'battery': 81,
                                                         'driving': True, 'received_at': now}))
        self.redis.zadd(SEEN, {'acme/R1': now})
        self.redis.sadd(ONLINE, 'acme/R1')

    def connect(self, path):
        async def go():
            ws = WebsocketCommunicator(application, path, headers=ORIGIN)
            connected, _ = await ws.connect()
            return ws, connected
        return go()

    def collect(self, path, until, timeout=5):
        """Messages from the feed until until(messages) is true; and the close code if it closed."""
        async def go():
            ws, _ = await self.connect(path)
            messages = []
            try:
                while not until(messages):
                    out = await ws.receive_output(timeout=timeout)
                    if out['type'] == 'websocket.close':
                        return messages, out.get('code')
                    messages.append(json.loads(out['text']))
                return messages, None
            finally:
                await ws.disconnect()
        return asyncio.run(go())

    def test_without_signing_in_or_the_operator_app_or_a_real_floor_it_closes(self):
        _, no_apps = make_user(email='nobody@fleet.test')
        for path, code in ((f'/ws/fleet/{self.floor.pk}/', 4401), (f'/ws/fleet/{self.floor.pk}/?token=wrong', 4401),
                           (f'/ws/fleet/{self.floor.pk}/?token={no_apps}', 4403),
                           (f'/ws/fleet/999999/?token={self.token}', 4404)):
            with self.subTest(path=path):
                self.assertEqual(self.collect(path, lambda m: False), ([], code))

    def test_a_floor_outside_the_operators_scope_is_not_found(self):
        user, token = make_user(email='upstairs@fleet.test', functions=['OPERATOR'])
        user.staff_profile.floors.set(Floor.objects.filter(name='First'))
        self.assertEqual(self.collect(f'/ws/fleet/{self.floor.pk}/?token={token}', lambda m: False), ([], 4404))

    # The robot's one state, written in setUp, must still count as fresh by the last message: a loaded laptop
    # (the parallel suite on battery) took over 2.5 s, and this test is about the feed, not the offline rule.
    @override_settings(FLEET_OFFLINE_AFTER_S=60.0)
    def test_robots_on_the_floor_come_twice_a_second_with_traffic_missions_alerts_and_stops(self):
        self.redis.set(TRAFFIC, json.dumps({'robots': {'acme/R1': {
            'held': [f'{self.floor.pk}|n:A', f'{self.floor.pk}|e:A>B', '99|n:Z'],
            'plan': {'nodes': ['A', 'B', 'C', 'D'], 'progress': 1, 'released': 2, 'kind': 'mission'},
            'waiting_for': None, 'waiting_s': 0.0, 'windows': []}}}))
        self.redis.hset(STOPPED, 'acme/R1', '{}')
        raise_alert('offline:acme/R9', 'offline', 'warning', 'Upstairs is offline',
                    floor=Floor.objects.get(name='First'))
        raise_alert('fleet-stop', 'fleet_stop', 'critical', 'Fleet stopped')
        started = time.monotonic()
        messages, closed = self.collect(f'/ws/fleet/{self.floor.pk}/?token={self.token}',
                                        lambda m: sum(x['type'] == 'robots' for x in m) >= 3)
        took = time.monotonic() - started
        self.assertIsNone(closed)
        by_type = {}
        for m in messages:
            by_type.setdefault(m['type'], []).append(m)
        [robot] = by_type['robots'][-1]['robots']   # only this floor's
        self.assertEqual((robot['name'], robot['x'], robot['battery'], robot['online'], robot['stopped']),
                         ('Tug 1', 3.5, 81, True, True))
        # Twice a second: the gaps between robots messages, by their own times (connecting is not counted).
        times = [m['at'] for m in by_type['robots']]
        gaps = [b - a for a, b in zip(times, times[1:])]
        gaps = [g.total_seconds() if hasattr(g, 'total_seconds') else g for g in gaps]
        self.assertLess(sum(gaps) / len(gaps), 0.8, f'about 0.5 s apart, not once a second: {gaps}')
        self.assertLess(took, 5.0, 'and soon after connecting')
        traffic = by_type['traffic'][0]['robots']['acme/R1']
        self.assertEqual((traffic['held'], traffic['route'], traffic['released']), (['n:A', 'e:A>B'], ['B', 'C', 'D'], 1))
        self.assertEqual(by_type['fleet'][0]['stopped'], ['acme/R1'])
        self.assertEqual([a['message'] for a in by_type['alerts'][0]['alerts']], ['Fleet stopped'])   # not upstairs'
        self.assertEqual(by_type['missions'][0]['missions'], [])
        self.assertEqual(len(by_type['traffic']), 1, 'unchanged traffic is not sent again')
