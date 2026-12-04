"""Sites, floors and stations: create, list, update, and the rules on each."""
from rest_framework.test import APITestCase

from apps.core.tests.helpers import ApiMixin, make_user
from apps.site.models import Floor, Site, Station


class SiteSetupTest(ApiMixin, APITestCase):

    def setUp(self):
        _, token = make_user(functions=['SITE_ADMIN'])
        self.as_user(token)
        self.site = Site.objects.create(name='Hospital')
        self.floor = Floor.objects.create(site=self.site, name='Ground', level=0)

    def station(self, **over):
        body = {'floor': self.floor.pk, 'name': 'Pharmacy', 'kind': 'pickup', 'x_m': 12.5, 'y_m': -3.25,
                'theta_rad': 1.57, **over}
        return self.post('/api/site/stations/', body)

    def test_a_site_has_a_time_zone_sydney_unless_set(self):
        res = self.post('/api/site/sites/', {'name': 'Warehouse'})
        self.assertEqual((res.status_code, res.data['time_zone']), (201, 'Australia/Sydney'))

    def test_an_unknown_time_zone_is_refused(self):
        self.assertEqual(self.post('/api/site/sites/', {'name': 'W', 'time_zone': 'Mars/Olympus'}).status_code, 400)

    def test_site_names_are_unique(self):
        self.assertEqual(self.post('/api/site/sites/', {'name': 'Hospital'}).status_code, 400)

    def test_floor_names_and_levels_are_unique_within_a_site(self):
        self.assertEqual(self.post('/api/site/floors/', {'site': self.site.pk, 'name': 'Ground', 'level': 3}).status_code, 400)
        self.assertEqual(self.post('/api/site/floors/', {'site': self.site.pk, 'name': 'Other', 'level': 0}).status_code, 400)
        other = Site.objects.create(name='Clinic')
        self.assertEqual(self.post('/api/site/floors/', {'site': other.pk, 'name': 'Ground', 'level': 0}).status_code, 201)

    def test_floors_list_by_site_in_level_order(self):
        Floor.objects.create(site=self.site, name='Basement', level=-1)
        Floor.objects.create(site=Site.objects.create(name='Clinic'), name='Ground', level=0)
        res = self.client.get(f'/api/site/floors/?site={self.site.pk}')
        self.assertEqual([f['name'] for f in res.data], ['Basement', 'Ground'])

    def test_a_floor_cannot_move_to_another_site(self):
        other = Site.objects.create(name='Clinic')
        self.assertEqual(self.patch(f'/api/site/floors/{self.floor.pk}/', {'site': other.pk}).status_code, 400)

    def test_a_station_has_a_pose_and_a_kind(self):
        res = self.station()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['kind'], res.data['x_m'], res.data['y_m'], res.data['is_active']),
                         ('pickup', 12.5, -3.25, True))

    def test_station_rules(self):
        cases = {
            'unknown kind': {'kind': 'teleporter'},
            'heading over pi': {'theta_rad': 4},
            'no position': {'x_m': None},
        }
        for label, over in cases.items():
            with self.subTest(label):
                self.assertEqual(self.station(**over).status_code, 400)
        self.station()
        self.assertEqual(self.station().status_code, 400, 'names are unique on a floor')

    def test_a_station_cannot_move_floors_but_can_be_made_inactive(self):
        pk = self.station().data['id']
        upstairs = Floor.objects.create(site=self.site, name='Level 1', level=1)
        self.assertEqual(self.patch(f'/api/site/stations/{pk}/', {'floor': upstairs.pk}).status_code, 400)
        self.assertEqual(self.patch(f'/api/site/stations/{pk}/', {'is_active': False}).data['is_active'], False)

    def test_stations_filter_by_floor_kind_and_active(self):
        self.station(name='A', kind='charger')
        self.station(name='B', kind='pickup')
        self.station(name='C', kind='charger', is_active=False)
        res = self.client.get(f'/api/site/stations/?floor={self.floor.pk}&kind=charger&active=1')
        self.assertEqual([s['name'] for s in res.data], ['A'])

    def test_nothing_is_deleted(self):
        pk = self.station().data['id']
        for url in (f'/api/site/sites/{self.site.pk}/', f'/api/site/floors/{self.floor.pk}/', f'/api/site/stations/{pk}/'):
            with self.subTest(url):
                self.assertEqual(self.client.delete(url).status_code, 405)
        self.assertTrue(Station.objects.filter(pk=pk).exists())

    def test_unknown_records_are_404(self):
        self.assertEqual(self.client.get('/api/site/stations/999/').status_code, 404)
        self.assertEqual(self.patch('/api/site/floors/999/', {'name': 'x'}).status_code, 404)
