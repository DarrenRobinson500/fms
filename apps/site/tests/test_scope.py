"""Scope: where a person works (apps.site.scope). An administrator gives them whole sites or single floors on
the People page; with neither they work everywhere. Outside their scope floors, maps, missions, robots and
alerts are not found, lists leave them out, a fleet stop reaches only their robots and the live feed refuses
the floor."""
import json

from django.utils import timezone
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.fleet.alerts import raise_alert
from apps.map.models import MapCurrent, MapVersion
from apps.mission.models import Mission
from apps.robot.live import OUTBOUND
from apps.robot.tests.helpers import RedisMixin, make_robot
from apps.site import scope
from apps.site.models import Floor, Site, Station


class ScopeTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        self.north = Site.objects.create(name='North')
        self.south = Site.objects.create(name='South')
        self.n0 = Floor.objects.create(site=self.north, name='Ground', level=0)
        self.n1 = Floor.objects.create(site=self.north, name='First', level=1)
        self.s0 = Floor.objects.create(site=self.south, name='Ground', level=0)
        self.maps = {f: MapVersion.objects.create(floor=f, status='published', number=1, published_at=timezone.now())
                     for f in (self.n0, self.s0)}
        for floor, version in self.maps.items():
            MapCurrent.objects.create(floor=floor, version=version, since=timezone.now())
        self.station = {f: Station.objects.create(floor=f, name=f'{f.site.name} {f.name}', kind='pickup', x_m=0, y_m=0)
                        for f in (self.n0, self.n1, self.s0)}
        self.north_robot = make_robot(name='North tug', serial='N1', current_map_version=self.maps[self.n0])
        self.south_robot = make_robot(name='South tug', serial='S1', current_map_version=self.maps[self.s0])
        self.new_robot = make_robot(name='New tug', serial='X1')   # on no map yet
        self.missions = {f: Mission.objects.create(kind='transport', status='queued', floor=f, source=self.station[f],
                                                   destination=self.station[f], requested_at=timezone.now())
                         for f in (self.n0, self.s0)}
        self.alerts = {
            'north': raise_alert('n', 'offline', 'warning', 'North tug is offline', floor=self.n0),
            'south': raise_alert('s', 'offline', 'warning', 'South tug is offline', floor=self.s0),
            'fleet': raise_alert('f', 'offline', 'warning', 'Broker is down'),
        }
        self.user, token = make_user(email='ops@fleet.test', functions=['OPERATOR', 'SITE_ADMIN'])
        self.as_user(token)

    def work(self, sites=(), floors=()):
        self.user.staff_profile.sites.set(sites)
        self.user.staff_profile.floors.set(floors)

    def ids(self, url):
        body = self.client.get(url).data
        rows = body['results'] if isinstance(body, dict) else body
        return {r['id'] for r in rows}

    def test_no_scope_is_everywhere(self):
        self.assertIsNone(scope.floor_ids(self.user))
        self.assertEqual(self.ids('/api/site/floors/'), {self.n0.pk, self.n1.pk, self.s0.pk})

    def test_a_whole_site_covers_its_floors_and_a_floor_only_itself(self):
        self.work(sites=[self.north])
        self.assertEqual(self.ids('/api/site/floors/'), {self.n0.pk, self.n1.pk})
        self.assertEqual(self.ids('/api/site/sites/'), {self.north.pk})
        self.work(floors=[self.s0])
        self.assertEqual(self.ids('/api/site/floors/'), {self.s0.pk})
        self.assertEqual(self.ids('/api/site/sites/'), {self.south.pk})
        self.assertEqual(self.client.get(f'/api/site/floors/{self.n0.pk}/').status_code, 404)
        self.assertEqual(self.ids('/api/site/stations/'), {self.station[self.s0].pk})

    def test_everyone_sees_the_simulator_s_floors_whatever_their_scope(self):
        sim = Site.objects.create(name='Sim charging', is_simulated=True)
        hall = Floor.objects.create(site=sim, name='Grid hall', level=0)
        self.work(floors=[self.s0])
        self.assertEqual(self.ids('/api/site/floors/'), {self.s0.pk, hall.pk})
        self.assertEqual(self.client.get(f'/api/site/floors/{hall.pk}/').status_code, 200)
        self.assertEqual(self.client.get(f'/api/site/floors/{self.n0.pk}/').status_code, 404, 'real sites stay limited')
        self.assertTrue(scope.whole_site(self.user, sim.pk))
        later = Floor.objects.create(site=sim, name='Upstairs', level=1)   # a scenario's next floor
        self.user = type(self.user).objects.get(pk=self.user.pk)          # a new request
        self.assertTrue(scope.allows(self.user, later.pk))

    def test_site_setup_stays_inside_the_scope(self):
        self.work(floors=[self.n0])
        self.assertEqual(self.post('/api/site/sites/', {'name': 'East'}).status_code, 403)
        # A floor on North needs the whole of North.
        self.assertEqual(self.post('/api/site/floors/', {'site': self.north.pk, 'name': 'Roof', 'level': 9}).status_code, 403)
        self.work(sites=[self.north])
        self.assertEqual(self.post('/api/site/floors/', {'site': self.north.pk, 'name': 'Roof', 'level': 9}).status_code, 201)
        body = {'name': 'Ward 9', 'kind': 'dropoff', 'x_m': 1, 'y_m': 1}
        self.assertEqual(self.post('/api/site/stations/', {**body, 'floor': self.s0.pk}).status_code, 403)
        self.assertEqual(self.post('/api/site/stations/', {**body, 'floor': self.n1.pk}).status_code, 201)

    def test_maps_outside_the_scope_are_not_found(self):
        self.work(sites=[self.north])
        self.assertEqual(self.client.get(f'/api/map/floors/{self.n0.pk}/current/').status_code, 200)
        self.assertEqual(self.client.get(f'/api/map/floors/{self.s0.pk}/current/').status_code, 404)
        self.assertEqual(self.client.get(f'/api/map/versions/{self.maps[self.s0].pk}/graph/').status_code, 404)
        self.assertEqual(self.ids('/api/map/versions/'), {self.maps[self.n0].pk})

    def test_missions_outside_the_scope_are_not_found_or_asked_for(self):
        self.work(sites=[self.north])
        north, south = self.missions[self.n0], self.missions[self.s0]
        self.assertEqual(self.ids('/api/mission/missions/'), {north.pk})
        self.assertEqual(self.client.get(f'/api/mission/missions/{south.pk}/').status_code, 404)
        self.assertEqual(self.post(f'/api/mission/missions/{south.pk}/cancel/', {'reason': 'x'}).status_code, 404)
        body = {'kind': 'transport', 'source': self.station[self.s0].pk, 'destination': self.station[self.s0].pk}
        self.assertEqual(self.post('/api/mission/missions/', body).status_code, 403)
        self.assertEqual({s['id'] for s in self.client.get('/api/mission/stations/').data},
                         {self.station[self.n0].pk, self.station[self.n1].pk})
        # Cancel all, with no floor named, cancels only in the scope.
        self.assertEqual(self.post('/api/mission/missions/cancel-all/', {'reason': 'drill'}).data,
                         {'cancelled': 1, 'stopping': 0})
        self.assertEqual(Mission.objects.get(pk=south.pk).status, 'queued')
        res = self.post('/api/mission/missions/cancel-all/', {'reason': 'drill', 'floor': self.s0.pk})
        self.assertEqual(res.status_code, 404)

    def test_robots_alerts_and_a_fleet_stop_keep_to_the_scope(self):
        self.work(sites=[self.north])
        self.assertEqual(self.ids('/api/robot/robots/'), {self.north_robot.pk, self.new_robot.pk})
        self.assertEqual(self.client.get(f'/api/robot/robots/{self.south_robot.pk}/').status_code, 404)
        self.assertEqual(self.ids('/api/fleet/alerts/'), {self.alerts['north'].pk, self.alerts['fleet'].pk})
        self.assertEqual(self.post(f'/api/fleet/alerts/{self.alerts["south"].pk}/acknowledge/', {}).status_code, 404)
        res = self.post('/api/fleet/stop/', {})
        self.assertEqual(res.data['robots'], 2)   # North tug, and the new one on no floor: stopping is safe
        stopped = {f['robot'] for _, f in self.redis.xrange(OUTBOUND)}
        self.assertEqual(stopped, {'acme/N1', 'acme/X1'})
        self.assertEqual(self.client.get('/api/fleet/status/').data['alerts_open'], 3)   # north, fleet, the stop
        self.assertEqual(self.post(f'/api/fleet/floors/{self.s0.pk}/resume/', {'reason': 'ok'}).status_code, 404)
        self.assertEqual(self.post(f'/api/fleet/robots/{self.south_robot.pk}/resume/', {'reason': 'ok'}).status_code, 404)

    def test_the_scope_limits_every_kind_of_person_not_only_operators(self):
        north, south = self.missions[self.n0], self.missions[self.s0]
        people = [make_user(functions=[f]) for f in ('REQUESTER', 'MAINTENANCE', 'INFECTION_CONTROL', 'SITE_ADMIN')]
        people.append(make_user(admin=True))   # the Admin access level, a superuser even
        for user, token in people:
            with self.subTest(user=user.email):
                user.staff_profile.sites.set([self.north])
                self.as_user(token)
                self.assertEqual(self.ids('/api/site/floors/'), {self.n0.pk, self.n1.pk})
                self.assertEqual(self.client.get(f'/api/map/floors/{self.s0.pk}/current/').status_code, 404)
                missions = self.client.get('/api/mission/missions/')
                if missions.status_code == 200:   # those whose functions may read missions
                    self.assertEqual({m['id'] for m in missions.data['results']}, {north.pk})
                self.assertEqual(self.client.get(f'/api/mission/missions/{south.pk}/').status_code,
                                 404 if missions.status_code == 200 else 403)

    def test_an_admin_sets_where_a_person_works_and_it_is_audited(self):
        admin, admin_token = make_user(email='boss@fleet.test', admin=True)
        self.as_user(admin_token)
        res = self.patch(f'/api/core/users/{self.user.pk}/', {'sites': [self.north.pk], 'floors': [self.s0.pk]})
        self.assertEqual((res.status_code, res.data['sites'], res.data['floors']), (200, [self.north.pk], [self.s0.pk]))
        row = AuditLog.objects.filter(object_type='core.user', action='update').last()
        self.assertEqual((row.before['sites'], row.after['sites']), ([], [self.north.pk]))
        registry = self.client.get('/api/core/registry/').data
        self.assertEqual([s['name'] for s in registry['sites']], ['North', 'South'])
        self.assertEqual([f['name'] for f in registry['sites'][0]['floors']], ['Ground', 'First'])

    def test_no_one_but_an_admin_changes_where_they_work(self):
        me, token = make_user(email='people@fleet.test', functions=['SITE_ADMIN'])   # manages people
        me.staff_profile.sites.set([self.north])
        self.as_user(token)
        res = self.patch(f'/api/core/users/{me.pk}/', {'sites': []})
        self.assertEqual(res.status_code, 400, res.data)
        self.assertIn('where they work', json.dumps(res.data))
        self.assertEqual(list(me.staff_profile.sites.all()), [self.north])
        # They may still set it for someone else.
        self.assertEqual(self.patch(f'/api/core/users/{self.user.pk}/', {'floors': [self.n0.pk]}).status_code, 200)
