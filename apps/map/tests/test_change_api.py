"""Deciding on map changes through the API (FMS-MCH-02, 03), observed edges, and signed map packages."""
import base64
import hashlib
import io

from django.utils import timezone
from PIL import Image
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map import grid as grids
from apps.map import signing
from apps.map.models import MapChange, MapCurrent, MapEdge, MapEdgeSeen
from apps.mission import routing
from apps.mission.tests.helpers import ask
from apps.site.models import Station
from apps.sim.scenario import load
from apps.sim.setup import prepare


class ChangeApiTest(ApiMixin, APITestCase):

    def setUp(self):
        routing.forget()
        self.version, self.robots = prepare(load('moved_shelf')[0])
        _, self.admin = make_user(functions=['SITE_ADMIN'])
        _, self.operator = make_user(functions=['OPERATOR'])
        _, self.requester = make_user(functions=['REQUESTER'])
        self.stations = {s.name: s for s in Station.objects.filter(floor=self.version.floor)}

    def proposed(self, edges=(('G01', 'ST', 0.1),), kind='obstacle', status='proposed'):
        now = timezone.now()
        return MapChange.objects.create(floor=self.version.floor, version=self.version, kind=kind, klass='static',
                                        status=status, x_m=4.0, y_m=10.25, radius_m=0.5,
                                        edges=[list(e) for e in edges], first_seen=now, last_seen=now, passes=3,
                                        robots=['MS01', 'MS02'], proposed_at=now)

    def test_anyone_signed_in_sees_changes_with_their_evidence(self):
        c = self.proposed()
        self.as_user(self.requester)
        res = self.client.get(f'/api/map/changes/?floor={self.version.floor_id}&open=1')
        self.assertEqual([r['id'] for r in res.data], [c.pk])
        res = self.client.get(f'/api/map/changes/{c.pk}/')
        self.assertEqual((res.data['klass'], res.data['evidence']), ('static', []))

    def test_approving_publishes_a_version_with_the_change_made(self):
        store_trip = ask(self.stations, source='Store', destination='West 2')
        self.assertEqual(store_trip.status, 'queued')
        c = self.proposed(edges=(('G01', 'ST', 0.1), ('G01', 'G01_11', 1.0)))
        self.as_user(self.requester)
        self.assertEqual(self.post(f'/api/map/changes/{c.pk}/approve/', {}).status_code, 403)
        self.as_user(self.operator)
        res = self.post(f'/api/map/changes/{c.pk}/approve/', {})
        self.assertEqual(res.status_code, 400, 'the store becomes unreachable: a warning to acknowledge')
        self.assertTrue(res.data['findings'])
        self.assertEqual(MapCurrent.objects.get(floor=self.version.floor).version_id, self.version.pk, 'nothing kept')
        res = self.post(f'/api/map/changes/{c.pk}/approve/', {'acknowledge_warnings': True})
        self.assertEqual(res.status_code, 200, res.data)
        current = MapCurrent.objects.select_related('version').get(floor=self.version.floor)
        v2 = current.version
        self.assertEqual((v2.number, current.sequence), (self.version.number + 1, 2))
        self.assertEqual(res.data['change']['status'], 'approved')
        self.assertEqual(res.data['change']['published_number'], v2.number)
        edges = {(e.from_node.key, e.to_node.key): e.width_m for e in
                 MapEdge.objects.filter(version=v2).select_related('from_node', 'to_node')}
        self.assertNotIn(('G01', 'ST'), edges, 'too narrow for any model: removed')
        self.assertEqual(edges[('G01', 'G01_11')], 1.0, 'narrowed: the tug still fits')
        g = grids.Grid.of(v2)
        self.assertEqual(g.value(4.0, 10.25), grids.OCCUPIED, 'the shelf is in the grid')
        self.assertNotEqual(grids.Grid.of(self.version).value(4.0, 10.25), grids.OCCUPIED)
        store_trip.refresh_from_db()
        self.assertEqual((store_trip.status, store_trip.rejection_code), ('rejected', 'unreachable'))
        self.assertIn(f'map v{v2.number}', store_trip.rejection)
        self.assertEqual(res.data['missions_rejected'], [store_trip.pk])
        self.assertTrue(AuditLog.objects.filter(object_type='map.mapchange', action='approve').exists())
        self.assertTrue(AuditLog.objects.filter(object_type='map.mapversion', action='publish').exists())

    def test_rejecting_leaves_the_map_and_keeps_the_block(self):
        c = self.proposed()
        self.as_user(self.operator)
        self.assertEqual(self.post(f'/api/map/changes/{c.pk}/reject/', {}).status_code, 400, 'a reason is needed')
        res = self.post(f'/api/map/changes/{c.pk}/reject/', {'reason': 'the shelf goes back on Monday'})
        self.assertEqual(res.data['change']['status'], 'rejected')
        self.assertEqual(MapCurrent.objects.get(floor=self.version.floor).version_id, self.version.pk)
        from apps.map.changes import MapChanges
        engine = MapChanges()
        engine.step(timezone.now().timestamp(), {}, [])
        self.assertIn(('G01', 'ST', 0.1), engine.narrowed[self.version.floor_id], 'still in the dynamic layer')
        self.assertEqual(self.post(f'/api/map/changes/{c.pk}/approve/', {}).status_code, 400, 'no longer proposed')

    def test_clearing_needs_maps_or_mission_control(self):
        c = self.proposed(status='blocking', kind='hazard')
        self.as_user(self.requester)
        self.assertEqual(self.post(f'/api/map/changes/{c.pk}/clear/', {'reason': 'mopped'}).status_code, 403)
        self.as_user(self.operator)
        res = self.post(f'/api/map/changes/{c.pk}/clear/', {'reason': 'mopped'})
        self.assertEqual(res.data['change']['status'], 'cleared')
        self.assertTrue(AuditLog.objects.filter(object_type='map.mapchange', action='clear').exists())
        self.assertEqual(self.post(f'/api/map/changes/{c.pk}/clear/', {'reason': 'again'}).status_code, 400)

    def test_staleness_lists_edges_stalest_first(self):
        floor = self.version.floor_id
        MapEdgeSeen.objects.create(floor_id=floor, a='G01', b='S_W1', seen_at=timezone.now())
        self.as_user(self.requester)
        res = self.client.get(f'/api/map/floors/{floor}/staleness/')
        self.assertEqual(res.data['max_unobserved_s'], 7 * 86400)
        self.assertEqual(len(res.data['edges']), self.version.edges.count())
        seen = [e for e in res.data['edges'] if e['seen_at'] is not None]
        self.assertEqual([(e['a'], e['b']) for e in seen], [('G01', 'S_W1')])
        self.assertLessEqual(seen[0]['age_s'], min(e['age_s'] for e in res.data['edges']))
        self.assertEqual(res.data['over_limit'], 0)


class PackageTest(ApiMixin, APITestCase):

    def setUp(self):
        routing.forget()
        self.version, _ = prepare(load('moved_shelf')[0])
        _, token = make_user(functions=['REQUESTER'])
        self.as_user(token)

    def test_a_package_is_signed_with_the_key_robots_are_given(self):
        key = self.client.get('/api/map/signing-key/').data['public_key']
        res = self.client.get(f'/api/map/versions/{self.version.pk}/package/')
        body = res.data
        self.assertEqual((body['mapId'], body['mapHash']), (self.version.vda_map_id, self.version.content_sha256))
        self.assertTrue(signing.verify(key, body['mapId'], body['sequence'], body['mapHash'], body['signature']))
        self.assertFalse(signing.verify(key, body['mapId'], body['sequence'] + 1, body['mapHash'], body['signature']),
                         'a signature for one sequence is not good for another')
        png = base64.b64decode(body['grid']['png_base64'])
        self.assertEqual(hashlib.sha256(png).hexdigest(), self.version.grid_sha256)
        Image.open(io.BytesIO(png)).verify()
        self.assertEqual(len(body['graph']['edges']), self.version.edges.count())


    def test_stations_go_with_their_docking_pose_as_published(self):
        # ICD Draft 3: robots dock at a station's docking pose, sent in graph.stations and covered by the hash.
        import json
        body = self.client.get(f'/api/map/versions/{self.version.pk}/package/').data
        stations = {s['name']: s for s in body['graph']['stations']}
        on_nodes = {n.station.name: n for n in self.version.nodes.select_related('station').filter(station__isnull=False)}
        self.assertEqual(set(stations), set(on_nodes))
        name, node = sorted(on_nodes.items())[0]
        self.assertEqual(stations[name], {'name': name, 'kind': node.station.kind, 'node': node.key,
                                          'x_m': node.station.x_m, 'y_m': node.station.y_m,
                                          'theta_rad': node.station.theta_rad})
        # The hash rule, as a robot team would rebuild it from the package.
        rebuilt = json.dumps({'grid_sha256': hashlib.sha256(base64.b64decode(body['grid']['png_base64'])).hexdigest(),
                              'resolution_m': body['grid']['resolution_m'], 'origin': body['grid']['origin'],
                              'graph': body['graph']}, sort_keys=True)
        self.assertEqual(hashlib.sha256(rebuilt.encode()).hexdigest(), body['mapHash'])
        # Moved after publishing: robots get the move with the next published map, not this one's package.
        Station.objects.filter(name=name, floor=self.version.floor).update(theta_rad=1.0)
        again = self.client.get(f'/api/map/versions/{self.version.pk}/package/').data
        self.assertEqual(again['graph']['stations'], body['graph']['stations'])
