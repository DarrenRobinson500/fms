"""Map versions: drafts, publishing, immutability and rollback (S2 acceptance: a published version cannot
change; rollback under 60 s, FMS-MAP-01 and FMS-MAP-04)."""
import shutil
import tempfile
import time

from django.db import DatabaseError, connection, transaction
from django.test import override_settings
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map import services
from apps.map.models import MapCurrent, MapLocked, MapNode, MapVersion, MapZone

from .helpers import graph_document, make_floor, published_version, square, upload_files


class TempMediaMixin:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp()
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()


class DraftToPublishedTest(TempMediaMixin, ApiMixin, APITestCase):

    def setUp(self):
        self.floor, self.stations = make_floor()
        self.editor, token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)

    def upload(self):
        body = {'floor': self.floor.pk, 'reason': 'first scan', **upload_files()}
        return self.client.post('/api/map/versions/', body, format='multipart')

    def test_upload_import_check_and_publish(self):
        res = self.upload()
        self.assertEqual(res.status_code, 201, res.data)
        vid = res.data['id']
        self.assertEqual((res.data['status'], res.data['number'], res.data['width_cells']), ('draft', None, 100))
        self.assertEqual(res.data['editors'], ['ed@fleet.test'])

        grid = self.client.get(f'/api/map/versions/{vid}/grid/')
        self.assertEqual((grid.status_code, grid['Content-Type']), (200, 'image/png'))

        res = self.client.put(f'/api/map/versions/{vid}/graph/', graph_document(), format='json')
        self.assertEqual(res.data, {'nodes': 4, 'edges': 3, 'zones': 0})

        checks = self.client.get(f'/api/map/versions/{vid}/checks/').data
        self.assertEqual(checks['summary']['error'], 0, checks)

        res = self.post(f'/api/map/versions/{vid}/publish/', {'reason': 'go live', 'acknowledge_warnings': True})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual((res.data['status'], res.data['number'], res.data['is_current']), ('published', 1, True))
        self.assertEqual(len(res.data['content_sha256']), 64)
        current = self.client.get(f'/api/map/floors/{self.floor.pk}/current/').data
        self.assertEqual(current['version']['id'], vid)

    def test_a_floor_without_a_map_has_no_current_version(self):
        self.assertEqual(self.client.get(f'/api/map/floors/{self.floor.pk}/current/').status_code, 404)

    def test_bad_grid_files_are_refused_with_the_reason(self):
        body = {'floor': self.floor.pk, **upload_files(yaml_text='origin: [0, 0, 0]\n')}
        res = self.client.post('/api/map/versions/', body, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertIn('resolution', res.data['detail'])
        self.assertFalse(MapVersion.objects.exists())

    def test_publishing_is_refused_while_the_checks_find_errors(self):
        draft = MapVersion.objects.create(floor=self.floor)
        res = self.post(f'/api/map/versions/{draft.pk}/publish/', {'acknowledge_warnings': True})
        self.assertEqual(res.status_code, 400)
        self.assertEqual({f['code'] for f in res.data['findings'] if f['level'] == 'error'}, {'no_grid', 'no_nodes'})

    def test_warnings_must_be_acknowledged(self):
        vid = self.upload().data['id']
        doc = graph_document()
        doc['edges'].append({'from': 'A', 'to': 'B', 'width_m': 1.5})  # through the wall
        self.client.put(f'/api/map/versions/{vid}/graph/', doc, format='json')
        res = self.post(f'/api/map/versions/{vid}/publish/', {})
        self.assertEqual(res.status_code, 400)
        self.assertIn('edge_occupied', [f['code'] for f in res.data['findings']])
        res = self.post(f'/api/map/versions/{vid}/publish/', {'acknowledge_warnings': True})
        self.assertEqual(res.status_code, 200, res.data)
        row = AuditLog.objects.filter(action='publish').get()
        self.assertEqual(row.after['warnings_acknowledged'], 1)

    def test_published_numbers_count_up_per_floor(self):
        v1 = published_version(self.editor, self.floor)
        v2 = services.publish(self.editor, services.new_draft(self.editor, v1, 'tweak'), acknowledge_warnings=True)
        self.assertEqual((v1.number, v2.number), (1, 2))
        self.assertEqual(MapCurrent.objects.get(floor=self.floor).version, v2)

    def test_a_new_scan_keeps_the_current_graph(self):
        published_version(self.editor, self.floor)
        res = self.upload()
        self.assertEqual((res.data['node_count'], res.data['edge_count']), (4, 3))

    def test_moving_a_node_updates_its_edges(self):
        vid = self.upload().data['id']
        self.client.put(f'/api/map/versions/{vid}/graph/', graph_document(), format='json')
        node = MapNode.objects.get(version_id=vid, key='C')
        self.patch(f'/api/map/versions/{vid}/nodes/{node.pk}/', {'y_m': 4.0})
        lengths = sorted(round(e['length_m'], 3) for e in self.client.get(f'/api/map/versions/{vid}/edges/').data)
        self.assertEqual(lengths, [3.0, 4.0, 7.071])  # A-C now 3 m; C-D now from (1, 4) to (8, 5)

    def test_graph_import_lists_every_problem_and_changes_nothing(self):
        vid = self.upload().data['id']
        doc = graph_document()
        doc['nodes'].append({'key': 'A', 'x_m': 'far', 'y_m': 1})
        doc['nodes'][0]['station'] = 'Nowhere'
        doc['edges'].append({'from': 'A', 'to': 'Z', 'width_m': 0})
        doc['zones'].append({'name': 'Bad', 'kind': 'slow', 'polygon': square(0, 0, 1, 1)})
        res = self.client.put(f'/api/map/versions/{vid}/graph/', doc, format='json')
        self.assertEqual(res.status_code, 400)
        text = ' '.join(res.data['problems'])
        for expected in ('used twice', 'numbers of metres', 'no station "Nowhere"', 'must be node keys',
                         'width_m must be', 'max_speed_mps above zero'):
            self.assertIn(expected, text)
        self.assertFalse(MapNode.objects.filter(version_id=vid).exists())

    def test_the_graph_exports_as_it_was_imported(self):
        vid = self.upload().data['id']
        doc = graph_document(zones=[{'name': 'Theatre', 'kind': 'keep_out', 'polygon': square(2, 2, 3, 3),
                                     'parameters': {}}])
        self.client.put(f'/api/map/versions/{vid}/graph/', doc, format='json')
        out = self.client.get(f'/api/map/versions/{vid}/graph/').data
        self.assertEqual([n['key'] for n in out['nodes']], ['A', 'B', 'C', 'D'])
        self.assertEqual(out['zones'], doc['zones'])
        self.assertEqual(len(out['edges']), 3)

    def test_a_draft_can_be_deleted_and_the_deletion_is_audited(self):
        vid = self.upload().data['id']
        self.assertEqual(self.client.delete(f'/api/map/versions/{vid}/').status_code, 204)
        self.assertFalse(MapVersion.objects.filter(pk=vid).exists())
        self.assertTrue(AuditLog.objects.filter(object_type='map.mapversion', object_id=str(vid), action='delete').exists())


class SecondApproverTest(TempMediaMixin, ApiMixin, APITestCase):
    """FMS-SAF-10: a zone change needs someone other than its editor to publish it."""

    def setUp(self):
        self.floor, _ = make_floor()
        self.editor, self.editor_token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.other, self.other_token = make_user(email='op@fleet.test', functions=['OPERATOR'])
        self.v1 = published_version(self.other, self.floor)
        self.draft = services.new_draft(self.editor, self.v1, 'zones')

    def test_the_editor_of_a_zone_change_cannot_publish_it_but_someone_else_can(self):
        self.as_user(self.editor_token)
        res = self.post(f'/api/map/versions/{self.draft.pk}/zones/',
                        {'name': 'Theatre', 'kind': 'slow', 'polygon': square(2, 2, 3, 3),
                         'parameters': {'max_speed_mps': 0.3}})
        self.assertEqual(res.status_code, 201, res.data)
        checks = self.client.get(f'/api/map/versions/{self.draft.pk}/checks/').data
        self.assertEqual((checks['zones_changed'], checks['edited_by_you']), (True, True))
        res = self.post(f'/api/map/versions/{self.draft.pk}/publish/', {'acknowledge_warnings': True})
        self.assertEqual(res.status_code, 400)
        self.assertIn('someone who did not edit it', res.data['detail'])

        self.as_user(self.other_token)
        self.assertFalse(self.client.get(f'/api/map/versions/{self.draft.pk}/checks/').data['edited_by_you'])
        res = self.post(f'/api/map/versions/{self.draft.pk}/publish/', {'acknowledge_warnings': True})
        self.assertEqual(res.status_code, 200, res.data)

    def test_without_a_zone_change_the_editor_may_publish(self):
        self.as_user(self.editor_token)
        node = self.draft.nodes.get(key='C')
        self.patch(f'/api/map/versions/{self.draft.pk}/nodes/{node.pk}/', {'x_m': 1.5})
        res = self.post(f'/api/map/versions/{self.draft.pk}/publish/', {'acknowledge_warnings': True})
        self.assertEqual(res.status_code, 200, res.data)


class PublishedNeverChangesTest(TempMediaMixin, ApiMixin, APITestCase):
    """S2 acceptance: a published version cannot change, through the API, the models or the database."""

    def setUp(self):
        self.floor, _ = make_floor()
        self.user, token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)
        zone = {'name': 'Store', 'kind': 'keep_out', 'polygon': square(6, 2, 7, 3), 'parameters': {}}
        self.v1 = published_version(self.user, self.floor, graph_document(zones=[zone]))
        self.node = self.v1.nodes.get(key='A')
        self.edge = self.v1.edges.first()
        self.zone = self.v1.zones.get()

    def test_the_api_refuses_with_409(self):
        v = self.v1.pk
        calls = [
            ('patch', f'/api/map/versions/{v}/', {'reason': 'rewrite history'}),
            ('delete', f'/api/map/versions/{v}/', None),
            ('put', f'/api/map/versions/{v}/graph/', graph_document()),
            ('post', f'/api/map/versions/{v}/nodes/', {'key': 'X', 'x_m': 1, 'y_m': 1}),
            ('patch', f'/api/map/versions/{v}/nodes/{self.node.pk}/', {'x_m': 2}),
            ('delete', f'/api/map/versions/{v}/nodes/{self.node.pk}/', None),
            ('patch', f'/api/map/versions/{v}/edges/{self.edge.pk}/', {'width_m': 3}),
            ('delete', f'/api/map/versions/{v}/zones/{self.zone.pk}/', None),
            ('post', f'/api/map/versions/{v}/publish/', {}),
        ]
        for method, url, body in calls:
            with self.subTest(f'{method} {url}'):
                res = getattr(self.client, method)(url, body, format='json')
                self.assertEqual(res.status_code, 409, getattr(res, 'data', None))
        res = self.client.put(f'/api/map/versions/{v}/grid/', upload_files(), format='multipart')
        self.assertEqual(res.status_code, 409)
        self.assert_unchanged()

    def test_the_models_refuse(self):
        self.v1.reason = 'rewritten'
        attempts = [
            lambda: self.v1.save(),
            lambda: self.v1.delete(),
            lambda: MapNode.objects.create(version=self.v1, key='X', x_m=1, y_m=1),
            lambda: (setattr(self.node, 'x_m', 9), self.node.save()),
            lambda: self.edge.delete(),
            lambda: (setattr(self.zone, 'name', 'Open'), self.zone.save()),
        ]
        for i, attempt in enumerate(attempts):
            with self.subTest(i):
                with self.assertRaises(MapLocked):
                    attempt()
        self.assert_unchanged()

    def test_the_database_refuses(self):
        v = self.v1.pk
        statements = [
            f"UPDATE map_version SET reason = 'rewritten' WHERE id = {v}",
            f"DELETE FROM map_version WHERE id = {v}",
            f"INSERT INTO map_node (version_id, key, x_m, y_m, kind) VALUES ({v}, 'X', 1, 1, 'waypoint')",
            f"UPDATE map_node SET x_m = 9 WHERE version_id = {v}",
            f"DELETE FROM map_edge WHERE version_id = {v}",
            f"UPDATE map_zone SET name = 'Open' WHERE version_id = {v}",
            f"INSERT INTO map_version_editors (mapversion_id, user_id) VALUES ({v}, {self.user.pk})",
        ]
        for sql in statements:
            with self.subTest(sql=sql):
                with self.assertRaisesMessage(DatabaseError, 'published'), transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(sql)
        self.assert_unchanged()

    def test_the_current_pointer_cannot_point_at_a_draft(self):
        draft = services.new_draft(self.user, self.v1)
        with self.assertRaisesMessage(DatabaseError, 'published version'), transaction.atomic():
            MapCurrent.objects.filter(floor=self.floor).update(version=draft)

    def test_a_new_draft_from_it_is_a_copy_that_can_change(self):
        res = self.post(f'/api/map/versions/{self.v1.pk}/draft/', {'reason': 'move a node'})
        self.assertEqual(res.status_code, 201)
        draft = MapVersion.objects.get(pk=res.data['id'])
        self.assertEqual((draft.based_on, draft.grid_image.name), (self.v1, self.v1.grid_image.name))
        node = draft.nodes.get(key='A')
        self.assertEqual(self.patch(f'/api/map/versions/{draft.pk}/nodes/{node.pk}/', {'x_m': 1.2}).status_code, 200)
        self.assert_unchanged()

    def assert_unchanged(self):
        v1 = MapVersion.objects.get(pk=self.v1.pk)
        self.assertEqual((v1.status, v1.number, v1.reason), ('published', 1, 'first map'))
        self.assertEqual(services.content_hash(v1), v1.content_sha256)
        self.assertEqual(MapNode.objects.get(pk=self.node.pk).x_m, 1.0)
        self.assertEqual(MapZone.objects.get(pk=self.zone.pk).name, 'Store')


class RollbackTest(TempMediaMixin, ApiMixin, APITestCase):
    """FMS-MAP-04: roll back to an earlier version in under 60 seconds, audited."""

    def setUp(self):
        self.floor, _ = make_floor()
        self.user, token = make_user(email='op@fleet.test', functions=['OPERATOR', 'SITE_ADMIN'])
        self.as_user(token)
        self.v1 = published_version(self.user, self.floor)
        self.v2 = services.publish(self.user, services.new_draft(self.user, self.v1), acknowledge_warnings=True)

    def test_rollback_moves_the_floor_back_in_under_60_seconds(self):
        started = time.monotonic()
        res = self.post(f'/api/map/floors/{self.floor.pk}/rollback/',
                        {'version': self.v1.pk, 'reason': 'v2 sends robots into the store'})
        elapsed = time.monotonic() - started
        self.assertEqual(res.status_code, 200, res.data)
        self.assertLess(elapsed, 60)
        self.assertEqual(MapCurrent.objects.get(floor=self.floor).version, self.v1)
        row = AuditLog.objects.filter(action='rollback').get()
        self.assertEqual((row.user, row.before, row.after, row.reason),
                         (self.user, {'version': self.v2.pk}, {'version': self.v1.pk}, 'v2 sends robots into the store'))
        # Both versions are as they were: rolling back changes only which one is current.
        self.assertEqual(MapVersion.objects.get(pk=self.v2.pk).status, 'published')

    def test_rollback_is_refused_when_it_makes_no_sense(self):
        other_floor = self.floor.site.floors.create(name='Level 1', level=1)
        draft = services.new_draft(self.user, self.v1)
        cases = [
            ('Say why', {'version': self.v1.pk}),
            ('Only a published version', {'version': draft.pk, 'reason': 'x'}),
            ('already the current', {'version': self.v2.pk, 'reason': 'x'}),
        ]
        for message, body in cases:
            with self.subTest(message):
                res = self.post(f'/api/map/floors/{self.floor.pk}/rollback/', body)
                self.assertEqual(res.status_code, 400)
                self.assertIn(message, res.data['detail'])
        res = self.post(f'/api/map/floors/{other_floor.pk}/rollback/', {'version': self.v1.pk, 'reason': 'x'})
        self.assertIn('another floor', res.data['detail'])
        self.assertEqual(MapCurrent.objects.get(floor=self.floor).version, self.v2)


class DraftAfterPublishingTest(TempMediaMixin, ApiMixin, APITestCase):
    """Publishing is followed by a draft identical to what was published (CONVENTIONS 155)."""

    def setUp(self):
        self.floor, _ = make_floor()
        self.user, token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)
        zone = {'name': 'Store', 'kind': 'keep_out', 'polygon': square(6, 2, 7, 3), 'parameters': {}}
        self.v1 = published_version(self.user, self.floor, graph_document(zones=[zone]))

    def draft(self):
        return MapVersion.objects.get(floor=self.floor, status='draft')   # there is exactly one

    def change(self, draft, x=1.2):
        node = draft.nodes.get(key='C')
        self.assertEqual(self.patch(f'/api/map/versions/{draft.pk}/nodes/{node.pk}/', {'x_m': x}).status_code, 200)

    def test_the_draft_is_the_same_map(self):
        draft = self.draft()
        self.assertEqual((draft.based_on, draft.number, draft.editors.count()), (self.v1, None, 0))
        self.assertEqual(services.content_hash(draft), self.v1.content_sha256)

    def test_publishing_the_draft_is_followed_by_another(self):
        first = self.draft()
        self.change(first)
        res = self.post(f'/api/map/versions/{first.pk}/publish/', {'acknowledge_warnings': True})
        self.assertEqual((res.status_code, res.data['number']), (200, 2))
        draft = self.draft()
        self.assertEqual((draft.based_on_id, draft.nodes.get(key='C').x_m), (first.pk, 1.2))

    def test_an_untouched_draft_is_replaced_when_another_is_published(self):
        other = services.new_draft(self.user, self.v1, 'a map change')
        v2 = services.publish(self.user, other, acknowledge_warnings=True)
        self.assertEqual(self.draft().based_on, v2)

    def test_a_changed_draft_is_kept_when_another_is_published(self):
        mine = self.draft()
        self.change(mine)
        services.publish(self.user, services.new_draft(self.user, self.v1, 'a map change'), acknowledge_warnings=True)
        self.assertEqual(self.draft(), mine)
        self.assertEqual(mine.nodes.get(key='C').x_m, 1.2)

    def test_after_a_rollback_the_untouched_draft_is_of_the_map_in_use(self):
        services.publish(self.user, self.draft(), acknowledge_warnings=True)
        services.rollback(self.user, self.floor, self.v1, 'v2 was wrong')
        self.assertEqual(self.draft().based_on, self.v1)


class EveryMapChangeIsAuditedTest(TempMediaMixin, ApiMixin, APITestCase):

    def setUp(self):
        self.floor, _ = make_floor()
        self.user, token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)

    def test_every_write_endpoint_leaves_one_row(self):
        res = self.client.post('/api/map/versions/', {'floor': self.floor.pk, **upload_files()}, format='multipart')
        self.assertEqual(AuditLog.objects.filter(action='create', object_type='map.mapversion').count(), 1)
        vid = res.data['id']
        steps = [
            ('put', f'/api/map/versions/{vid}/graph/', graph_document(), 'map.mapversion'),
            ('patch', f'/api/map/versions/{vid}/', {'reason': 'better reason'}, 'map.mapversion'),
            ('post', f'/api/map/versions/{vid}/nodes/', {'key': 'E', 'x_m': 3, 'y_m': 5}, 'map.mapnode'),
            ('post', f'/api/map/versions/{vid}/zones/',
             {'name': 'Z', 'kind': 'no_stop', 'polygon': square(2, 2, 3, 3)}, 'map.mapzone'),
        ]
        for method, url, body, object_type in steps:
            with self.subTest(url):
                count = AuditLog.objects.count()
                res = getattr(self.client, method)(url, body, format='json')
                self.assertLess(res.status_code, 300, res.data)
                self.assertEqual(AuditLog.objects.count(), count + 1)
                row = AuditLog.objects.order_by('-id').first()
                self.assertEqual((row.user, row.object_type), (self.user, object_type))
        node = MapNode.objects.get(version_id=vid, key='E')
        edge = self.post(f'/api/map/versions/{vid}/edges/', {'from_node': node.pk, 'to_node': MapNode.objects.get(
            version_id=vid, key='C').pk, 'width_m': 1.2})
        self.assertEqual(edge.status_code, 201, edge.data)
        count = AuditLog.objects.count()
        self.assertEqual(self.client.delete(f'/api/map/versions/{vid}/nodes/{node.pk}/').status_code, 204)
        row = AuditLog.objects.order_by('-id').first()
        self.assertEqual((AuditLog.objects.count(), row.action, row.before['edges_removed']), (count + 1, 'delete', 1))

    def test_a_grid_replacement_is_audited(self):
        res = self.client.post('/api/map/versions/', {'floor': self.floor.pk, **upload_files()}, format='multipart')
        count = AuditLog.objects.count()
        from .helpers import ros_yaml
        res = self.client.put(f'/api/map/versions/{res.data["id"]}/grid/',
                              upload_files(yaml_text=ros_yaml(origin=(1.0, 0.0, 0.0))), format='multipart')
        self.assertEqual(res.status_code, 200, res.data)
        row = AuditLog.objects.order_by('-id').first()
        self.assertEqual((AuditLog.objects.count(), row.action, row.after['origin_x_m']), (count + 1, 'replace_grid', 1.0))


class RollbackLooseningZonesTest(TempMediaMixin, ApiMixin, APITestCase):
    """FMS-SAF-10 for rollbacks: one that loosens zones needs a second person, as a publish does; one that
    only tightens goes through at once."""

    def setUp(self):
        self.floor, _ = make_floor()
        self.first, self.first_token = make_user(email='one@fleet.test', functions=['SITE_ADMIN'])
        self.second, self.second_token = make_user(email='two@fleet.test', functions=['SITE_ADMIN'])
        self.open = published_version(self.first, self.floor)
        theatre = {'name': 'Theatre', 'kind': 'uv_prohibited', 'polygon': square(2, 2, 4, 4)}
        self.guarded = published_version(self.first, self.floor, graph_document(zones=[theatre]), reason='theatre')

    def roll(self, token, version):
        self.as_user(token)
        return self.post(f'/api/map/floors/{self.floor.pk}/rollback/', {'version': version.pk, 'reason': 'bad map'})

    def current(self):
        return MapCurrent.objects.get(floor=self.floor).version

    def test_loosening_needs_someone_else_to_confirm(self):
        res = self.roll(self.first_token, self.open)
        self.assertEqual(res.status_code, 400)
        self.assertIn('second person', res.data['detail'])
        self.assertIn('uv prohibited area reduced by 4.0 m²', res.data['detail'])
        self.assertEqual(self.current(), self.guarded)
        self.assertEqual(AuditLog.objects.filter(action='rollback_requested', user=self.first).count(), 1)
        res = self.roll(self.first_token, self.open)
        self.assertEqual(res.status_code, 400, 'asking twice is not a second person')
        self.assertEqual(self.current(), self.guarded)
        res = self.roll(self.second_token, self.open)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self.current(), self.open)
        self.assertEqual(AuditLog.objects.get(action='rollback').user, self.second)

    def test_a_request_lapses_once_the_map_moves(self):
        self.roll(self.first_token, self.open)
        later = published_version(self.first, self.floor, graph_document(zones=[
            {'name': 'Theatre', 'kind': 'uv_prohibited', 'polygon': square(2, 2, 4, 4)}]), reason='redrawn')
        self.assertEqual(self.current(), later)
        res = self.roll(self.second_token, self.open)
        self.assertEqual(res.status_code, 400, 'the request was for a map no longer current')
        self.assertEqual(self.current(), later)

    def test_tightening_goes_through_at_once(self):
        self.roll(self.first_token, self.open)
        self.roll(self.second_token, self.open)
        res = self.roll(self.first_token, self.guarded)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self.current(), self.guarded)

    def test_taking_away_a_no_camera_zone_is_loosening(self):
        ward = {'name': 'Ward', 'kind': 'no_camera', 'polygon': square(2, 2, 4, 4)}
        guarded = published_version(self.first, self.floor, graph_document(zones=[ward]), reason='ward')
        self.assertIn('no camera pictures area reduced by 4.0 m²', services.loosened(guarded, self.open))

    def test_what_counts_as_loosening(self):
        def version(*zones):
            return published_version(self.first, self.floor, graph_document(zones=list(zones)), reason='z')

        slow = {'name': 'Ward', 'kind': 'slow', 'polygon': square(2, 2, 4, 4), 'parameters': {'max_speed_mps': 0.5}}
        faster = {**slow, 'parameters': {'max_speed_mps': 0.8}}
        bigger = {**slow, 'polygon': square(1, 1, 5, 5)}
        uv = {'name': 'Bay', 'kind': 'uv_permitted', 'polygon': square(2, 2, 4, 4)}
        uv_big = {**uv, 'polygon': square(2, 2, 6, 4)}
        keep = {'name': 'Store', 'kind': 'keep_out', 'polygon': square(5, 2, 6, 3)}
        cases = [
            ((slow,), (faster,), 'slow zone Ward'),
            ((slow,), (bigger,), ''),
            ((slow,), (), 'slow zone Ward'),
            ((uv,), (uv_big,), 'UV-permitted area grown by 4.0'),
            ((uv_big,), (uv,), ''),
            ((keep,), (keep, slow), ''),
            ((keep,), (), 'keep out area reduced by 1.0'),
        ]
        for before, after, expected in cases:
            with self.subTest(before=before, after=after):
                found = services.loosened(version(*before), version(*after))
                if expected:
                    self.assertIn(expected, found)
                else:
                    self.assertEqual(found, '')
