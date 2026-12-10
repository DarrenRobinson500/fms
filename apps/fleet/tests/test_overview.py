"""The overview page's figures: counts only for apps the person may open, kept to their scope, and whether
each part of the fleet engine is up from what it last wrote to Redis."""
import json
import time

from rest_framework.test import APITestCase

from apps.core.tests.helpers import ApiMixin, make_user
from apps.fleet.alerts import raise_alert
from apps.map.models import MapVersion
from apps.robot.live import BRIDGE, FLEETCORE, ONLINE, SEEN, STOPPED, WORKERS, state_key
from apps.robot.tests.helpers import RedisMixin, make_robot
from apps.site.models import Floor, Site


class OverviewTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        north, south = Site.objects.create(name='North'), Site.objects.create(name='South')
        self.n0 = Floor.objects.create(site=north, name='Ground', level=0)
        self.s0 = Floor.objects.create(site=south, name='Ground', level=0)
        make_robot(name='North tug', serial='N1', current_map_version=MapVersion.objects.create(floor=self.n0))
        make_robot(name='South tug', serial='S1', current_map_version=MapVersion.objects.create(floor=self.s0))
        make_robot(name='Sim tug', serial='V1', is_virtual=True)
        now = time.time()
        for key in ('acme/N1', 'acme/S1'):
            self.redis.set(state_key(key), json.dumps({'received_at': now}))
            self.redis.zadd(SEEN, {key: now})
            self.redis.sadd(ONLINE, key)
        self.redis.hset(STOPPED, 'acme/S1', json.dumps({'since': now}))
        raise_alert('n', 'offline', 'warning', 'North', floor=self.n0)
        raise_alert('s', 'offline', 'warning', 'South', floor=self.s0)
        self.user, token = make_user(email='ops@fleet.test', functions=['OPERATOR'])
        self.as_user(token)

    def get(self):
        res = self.client.get('/api/fleet/overview/')
        self.assertEqual(res.status_code, 200)
        return res.data

    def test_counts_only_for_the_apps_the_person_opens(self):
        data = self.get()
        self.assertEqual(data['works_on'], 'Everywhere')
        self.assertEqual(data['counts']['operator'], {'robots_online': 2, 'alerts_open': 2, 'robots_stopped': 1})
        self.assertEqual(data['counts']['robots'], {'real': 2, 'simulated': 1})
        self.assertEqual(data['counts']['docs'], {'documents': 0, 'published': 0})
        self.assertEqual(set(data['counts']) - {'robots'}, set(data['apps']) - {'people'} | {'operator'})
        self.assertNotIn('people', data['apps'])
        self.assertNotIn('people', data['counts'])
        _, token = make_user(email='people@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)
        self.assertEqual(self.get()['counts']['people'], {'active': 2})

    def test_counts_keep_to_the_scope(self):
        self.user.staff_profile.sites.set([self.n0.site])
        data = self.get()
        self.assertEqual(data['works_on'], 'North')
        # North tug, and the simulated one on no floor yet; South's alert and stopped robot are left out.
        self.assertEqual(data['counts']['operator'], {'robots_online': 1, 'alerts_open': 1, 'robots_stopped': 0})
        self.assertEqual(data['counts']['robots'], {'real': 1, 'simulated': 1})
        self.user.staff_profile.sites.set([])
        self.user.staff_profile.floors.set([self.s0])
        self.assertEqual(self.get()['works_on'], 'South / Ground')

    def test_each_process_is_up_only_while_it_keeps_saying_so(self):
        down = {k: v['state'] for k, v in self.get()['processes'].items()}
        self.assertEqual(down, {'web': 'running', 'fleetcore': 'down', 'vdabridge': 'down', 'broker': 'unknown',
                                'workers': 'down'})
        now = time.time()
        self.redis.hset(FLEETCORE, mapping={'instance': 'a', 'tick_at': now})
        self.redis.hset(BRIDGE, mapping={'at': now, 'broker': 'connected'})
        self.redis.hset(WORKERS, 'celery@here', now)
        self.redis.hset(WORKERS, 'celery@gone', now - 300)
        up = self.get()['processes']
        self.assertEqual({k: v['state'] for k, v in up.items()}, dict.fromkeys(up, 'running'))
        self.assertEqual(up['workers']['detail'], '1 worker(s)')
        self.redis.hset(FLEETCORE, 'halted', 'RuntimeError: boom')
        self.redis.hset(BRIDGE, 'broker', 'lost')
        later = self.get()['processes']
        self.assertEqual((later['fleetcore']['state'], later['broker']['state']), ('halted', 'down'))
        self.redis.hset(BRIDGE, 'at', now - 60)
        self.assertEqual(self.get()['processes']['vdabridge']['state'], 'down')

    def test_needs_signing_in(self):
        self.client.credentials()
        self.assertEqual(self.client.get('/api/fleet/overview/').status_code, 401)
