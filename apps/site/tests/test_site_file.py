"""Site files (apps.site.site_file): a site exported whole, and imported by plan then apply. An import adds
and updates the site, floors and stations, and makes a draft map where a route graph differs; it never
publishes a map, deletes anything or touches robots."""
from django.test import TestCase
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map.models import MapCurrent, MapVersion
from apps.map.tests.helpers import make_floor, published_version
from apps.map.tests.test_versions import TempMediaMixin
from apps.site import site_file
from apps.site.models import Floor, Site, Station


class SiteFileTest(TempMediaMixin, TestCase):

    def setUp(self):
        self.user, _ = make_user(email='ad@fleet.test', functions=['SITE_ADMIN'])
        self.floor, _ = make_floor()
        self.version = published_version(self.user, self.floor)
        self.text = site_file.export(self.floor.site)

    def test_an_export_imports_as_no_change(self):
        self.assertIn('site: Hospital', self.text)
        self.assertIn('      - {name: Pharmacy, kind: pickup, x: 1, y: 1, heading: 0}', self.text)
        self.assertIn('    route_graph:           # from map v1', self.text)
        result = site_file.plan(self.user, self.text)
        self.assertEqual(result['errors'], [])
        self.assertEqual({a['do'] for a in result['actions']}, {'unchanged'})

    def test_plan_changes_nothing_and_apply_makes_exactly_its_changes(self):
        text = (self.text.replace('{name: Pharmacy, kind: pickup, x: 1, y: 1', '{name: Pharmacy, kind: pickup, x: 1.5, y: 1')
                .replace('    stations:\n', '    stations:\n      - {name: Ward 4, kind: dropoff, x: 8, y: 5}\n', 1)
                .replace('  - [A, C, 1.5]', '  - [A, C, 2]'))
        audits, versions = AuditLog.objects.count(), MapVersion.objects.count()
        result = site_file.plan(self.user, text)
        self.assertEqual(result['errors'], [])
        did = {(a['what'], a['do']) for a in result['actions']}
        self.assertLessEqual({('Station Pharmacy on Ground', 'update'), ('Station Ward 4 on Ground', 'create'),
                              ('Route graph of Ground', 'draft')}, did)
        self.assertEqual((AuditLog.objects.count(), Station.objects.filter(name='Ward 4').exists(),
                          MapVersion.objects.count()), (audits, False, versions), 'a plan changes nothing')
        site_file.apply(self.user, text, result['token'])
        self.assertEqual(Station.objects.get(name='Pharmacy').x_m, 1.5)
        draft = MapVersion.objects.get(status='draft')
        self.assertEqual(draft.edges.get(from_node__key='A').width_m, 2)
        self.assertEqual(MapCurrent.objects.get(floor=self.floor).version, self.version, 'never published')
        self.assertTrue(AuditLog.objects.filter(reason='site file').exists())

    def test_apply_is_refused_if_things_changed_since_the_plan(self):
        text = self.text.replace('x: 1, y: 1', 'x: 2, y: 1', 1)
        token = site_file.plan(self.user, text)['token']
        Station.objects.filter(name='Pharmacy').update(x_m=2)   # someone else made the change meanwhile
        with self.assertRaises(site_file.SiteFileError):
            site_file.apply(self.user, text, token)

    def test_nothing_is_deleted_and_a_new_site_can_be_made(self):
        text = self.text.replace('      - {name: Ward 3, kind: pickup, x: 8, y: 1, heading: 0}\n', '')
        result = site_file.plan(self.user, text)
        self.assertIn(('Station Ward 3 on Ground', 'keep'), {(a['what'], a['do']) for a in result['actions']})
        new = 'site: Clinic\nfloors:\n  - name: Level 1\n    level: 1\n    stations:\n      - {name: Lab, kind: pickup, x: 2, y: 3}\n'
        result = site_file.plan(self.user, new)
        site_file.apply(self.user, new, result['token'])
        self.assertEqual(Station.objects.get(name='Lab').floor.site.name, 'Clinic')

    def test_problems_are_listed_and_nothing_is_applied(self):
        bad = self.text.replace('kind: pickup, x: 1', 'kind: teleporter, x: 1').replace('  - [A, C, 1.5]', '  - [A, Q, 1.5]')
        result = site_file.plan(self.user, bad)
        self.assertEqual(len(result['errors']), 2, result['errors'])
        self.assertIsNone(result['token'])
        with self.assertRaises(site_file.SiteFileError):
            site_file.apply(self.user, bad, None)

    def test_a_simulator_site_is_left_to_its_scenario(self):
        Site.objects.filter(pk=self.floor.site.pk).update(is_simulated=True)
        self.assertIn('simulator site', site_file.plan(self.user, self.text)['errors'][0])


class SiteFileApiTest(TempMediaMixin, ApiMixin, APITestCase):

    def test_download_plan_and_apply(self):
        user, admin = make_user(email='ad@fleet.test', functions=['SITE_ADMIN'])
        _, operator = make_user(email='op@fleet.test', functions=['OPERATOR'])
        floor, _ = make_floor()
        published_version(user, floor)
        self.as_user(operator)
        res = self.client.get(f'/api/site/sites/{floor.site.pk}/file/')
        self.assertEqual(res['Content-Disposition'], 'attachment; filename="hospital.site.yaml"')
        text = res.content.decode()
        self.assertEqual(self.post('/api/site/site-file/plan/', {'yaml': text}).status_code, 403)
        self.as_user(admin)
        changed = text.replace('level: 0', 'level: 2')
        plan = self.post('/api/site/site-file/plan/', {'yaml': changed}).data
        self.assertIn({'what': 'Floor Ground', 'do': 'update', 'detail': 'level 2'}, plan['actions'])
        res = self.post('/api/site/site-file/apply/', {'yaml': changed, 'token': 'stale'})
        self.assertEqual(res.status_code, 409)
        res = self.post('/api/site/site-file/apply/', {'yaml': changed, 'token': plan['token']})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(Floor.objects.get(pk=floor.pk).level, 2)
