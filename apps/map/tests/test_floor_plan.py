"""The picture of a floor behind its map (models.FloorPlan), and drafts started before a floor is scanned."""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from PIL import Image
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map.models import FloorPlan, MapVersion
from apps.site.models import Floor

from .helpers import graph_document, make_floor, published_version, upload_files
from .test_versions import TempMediaMixin

ALIGNED = {'m_per_px': 0.01, 'x_m': -1.5, 'y_m': 6.0, 'theta_rad': 0.1}


def picture(colour='white', size=(40, 20)):
    out = io.BytesIO()
    Image.new('RGB', size, colour).save(out, 'PNG')
    return out.getvalue()


class FloorPlanTest(TempMediaMixin, ApiMixin, APITestCase):

    def setUp(self):
        self.floor, _ = make_floor()
        self.user, token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)
        self.url = f'/api/map/floors/{self.floor.pk}/plan/'

    def put(self, data=None, name='floor plan.png'):
        return self.client.put(self.url, {'file': SimpleUploadedFile(name, data or picture())}, format='multipart')

    def test_a_floor_starts_without_one(self):
        res = self.client.get(self.url)
        self.assertEqual((res.status_code, res.data), (200, {'plan': None}))
        self.assertEqual(self.client.get(self.url + 'image/').status_code, 404)
        self.assertEqual(self.client.patch(self.url, ALIGNED, format='json').status_code, 404)

    def test_upload_line_up_and_remove(self):
        res = self.put()
        self.assertEqual(res.status_code, 200, res.data)
        plan = res.data['plan']
        self.assertEqual((plan['width_px'], plan['height_px'], plan['m_per_px']), (40, 20, None))
        image = self.client.get(f'{self.url}image/?v={plan["sha256"]}')
        self.assertEqual((image.content, image['Content-Type']), (picture(), 'image/png'))
        self.assertIn('immutable', image['Cache-Control'])
        self.assertEqual(self.client.get(self.url + 'image/?v=old')['Cache-Control'], 'no-store')

        res = self.client.patch(self.url, ALIGNED, format='json')
        self.assertEqual({k: res.data['plan'][k] for k in ALIGNED}, ALIGNED)
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.assertEqual(self.client.get(self.url).data, {'plan': None})
        rows = AuditLog.objects.filter(object_type='map.floorplan').order_by('pk')
        self.assertEqual([r.action for r in rows], ['create', 'update', 'delete'])
        self.assertNotIn('data', rows[0].after)
        self.assertEqual(rows[1].after, ALIGNED)

    def test_the_same_picture_again_keeps_the_alignment_and_another_does_not(self):
        self.put()
        self.client.patch(self.url, ALIGNED, format='json')
        self.assertEqual(self.put().data['plan']['m_per_px'], 0.01)
        self.assertIsNone(self.put(picture('red')).data['plan']['m_per_px'])
        self.assertEqual(FloorPlan.objects.count(), 1)

    def test_refuses_what_is_not_a_picture_or_an_alignment(self):
        self.assertEqual(self.put(b'%PDF-1.4', 'plan.pdf').status_code, 400)
        self.assertEqual(self.client.put(self.url, {}, format='multipart').status_code, 400)
        self.put()
        for bad in ({'m_per_px': 0}, {'m_per_px': -1}, {'x_m': 'nan'}, {'theta_rad': 4}, {'y_m': None}):
            self.assertEqual(self.client.patch(self.url, {**ALIGNED, **bad}, format='json').status_code, 400, bad)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FloorPlan.objects.update(m_per_px=1.0)   # an alignment is all of it or none

    def test_does_not_touch_what_robots_receive(self):
        version = published_version(self.user, self.floor)
        before = MapVersion.objects.values().get(pk=version.pk)
        self.put()
        self.assertEqual(self.client.patch(self.url, ALIGNED, format='json').status_code, 200)
        self.assertEqual(MapVersion.objects.values().get(pk=version.pk), before)

    def test_everyone_may_look_but_changing_needs_site_maps(self):
        self.put()
        _, token = make_user(email='req@fleet.test', functions=['REQUESTER'])
        self.as_user(token)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(self.url + 'image/').status_code, 200)
        self.assertEqual(self.put().status_code, 403)
        self.assertEqual(self.client.patch(self.url, ALIGNED, format='json').status_code, 403)
        self.assertEqual(self.client.delete(self.url).status_code, 403)

    def test_outside_a_person_s_scope_it_is_not_found(self):
        self.put()
        other = Floor.objects.create(site=self.floor.site, name='First', level=1)
        self.user.staff_profile.floors.add(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(self.url + 'image/').status_code, 404)
        self.assertEqual(self.put().status_code, 404)

    def test_a_draft_before_the_scan(self):
        res = self.client.post('/api/map/versions/', {'floor': self.floor.pk, 'without_scan': True}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        vid = res.data['id']
        self.assertEqual((res.data['status'], res.data['width_cells'], res.data['resolution_m']), ('draft', 0, None))
        self.assertEqual(self.client.put(f'/api/map/versions/{vid}/graph/', graph_document(), format='json').status_code, 200)
        self.assertEqual(self.client.get(f'/api/map/versions/{vid}/graph/yaml/').status_code, 200)
        found = self.client.get(f'/api/map/versions/{vid}/checks/').data['findings']
        self.assertEqual([f['code'] for f in found if f['level'] == 'error'], ['no_grid'])
        publish = f'/api/map/versions/{vid}/publish/'
        self.assertEqual(self.client.post(publish, {'acknowledge_warnings': True}, format='json').status_code, 400)

        # The scan goes into the same draft, which keeps its route graph and can then be published.
        res = self.client.put(f'/api/map/versions/{vid}/grid/', upload_files(), format='multipart')
        self.assertEqual((res.data['width_cells'], res.data['node_count']), (100, 4))
        self.assertEqual(self.client.post(publish, {'acknowledge_warnings': True}, format='json').status_code, 200)
        again = self.client.post('/api/map/versions/', {'floor': self.floor.pk, 'without_scan': True}, format='json')
        self.assertEqual(again.status_code, 400)
