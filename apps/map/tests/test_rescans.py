"""Re-scanning a floor that has a robot map (ICD Draft 6; apps.map.scans, apps.map.compare): the comparison of a
re-scan with the map it started from, starting one from the API, its upload compared rather than written into the
draft, deciding on its differences, and a simulated robot re-scanning a floor end to end."""
import io
import json
import math
from pathlib import Path

import numpy as np
from django.test import SimpleTestCase, TestCase
from PIL import Image
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map import compare, scans, services
from apps.map.grid import FREE, OCCUPIED, UNKNOWN, Grid
from apps.map.models import MapScan
from apps.robot.live import SCANS, robot_key
from apps.robot.tests.helpers import RedisMixin, make_robot

from .helpers import HEIGHT, RESOLUTION, WIDTH, graph_document, make_floor, pgm, published_version, ros_yaml
from .test_scans import commands, online

META = {'resolution_m': RESOLUTION, 'origin_x_m': 0.0, 'origin_y_m': 0.0, 'origin_theta_rad': 0.0,
        'width_cells': WIDTH, 'height_cells': HEIGHT}


def cells_of(data):
    with Image.open(io.BytesIO(data)) as img:
        return np.asarray(img.convert('L'), dtype=np.uint8).copy()


def base_cells():
    """The helpers' floor, as the FMS stores it: walls round the edge and across the middle from y 0 to 4 m."""
    return np.where(cells_of(pgm()) < 128, OCCUPIED, FREE).astype(np.uint8)


def at(cells, x1, y1, x2, y2, value):
    """cells with the box from (x1, y1) to (x2, y2) metres set to value."""
    out = cells.copy()
    c1, c2 = int(round(x1 / RESOLUTION)), int(round(x2 / RESOLUTION))
    b1, b2 = int(round(y1 / RESOLUTION)), int(round(y2 / RESOLUTION))
    out[HEIGHT - b2:HEIGHT - b1, c1:c2] = value
    return out


def as_pgm(cells):
    buf = io.BytesIO()
    h, w = cells.shape
    buf.write(f'P5\n{w} {h}\n255\n'.encode())
    buf.write(cells.astype(np.uint8).tobytes())
    return buf.getvalue()


NODES = {'A': (1.0, 1.0), 'C': (1.0, 5.0), 'D': (8.0, 5.0), 'B': (8.0, 1.0)}
EDGES = [('A', 'C'), ('C', 'D'), ('D', 'B')]


class CompareTest(SimpleTestCase):

    def differences(self, scan, **kwargs):
        return compare.compare(base_cells(), META, scan, META, NODES, EDGES, **kwargs)

    def test_the_same_walls_a_cell_out_are_no_difference(self):
        scan = at(base_cells(), 5.0, 0.1, 5.1, 4.0, FREE)
        scan = at(scan, 5.2, 0.1, 5.3, 4.0, OCCUPIED)   # the middle wall two cells to the right
        found, summary = self.differences(scan)
        self.assertEqual(found, [])
        self.assertGreater(summary['compared_m2'], 50)

    def test_a_new_object_in_the_top_corridor_is_found_with_the_edge_it_blocks(self):
        [found], _ = self.differences(at(base_cells(), 3.0, 4.8, 3.5, 5.3, OCCUPIED))
        self.assertEqual((found['kind'], found['area_m2'], found['decision']), ('added', 0.25, 'pending'))
        self.assertEqual(found['box'], [3.0, 4.8, 3.5, 5.3])
        self.assertEqual(found['edges'], [['C', 'D']])
        self.assertEqual(found['nodes'], [])

    def test_a_wall_gone_is_found_less_its_ends(self):
        [found], _ = self.differences(at(base_cells(), 5.0, 1.0, 5.1, 2.0, FREE))
        self.assertEqual(found['kind'], 'removed')
        self.assertEqual(len(found['cells']), 6)   # two cells at each end are near the wall that is left

    def test_only_what_the_scan_saw_is_compared(self):
        scan = at(base_cells(), 5.0, 0.0, 10.0, 6.0, UNKNOWN)   # the right half not scanned
        scan = at(scan, 2.0, 2.0, 2.5, 2.5, OCCUPIED)
        found, summary = self.differences(scan)
        self.assertEqual([d['kind'] for d in found], ['added'])
        self.assertLess(summary['compared_m2'], 31)

    def test_specks_are_noise(self):
        found, _ = self.differences(at(base_cells(), 3.0, 3.0, 3.1, 3.1, OCCUPIED))
        self.assertEqual(found, [])

    def test_area_beyond_the_map_is_counted_not_compared(self):
        meta = {**META, 'origin_x_m': 5.0}   # the same picture, moved 5 m right: half of it beyond the map
        _, summary = compare.compare(base_cells(), META, np.full((HEIGHT, WIDTH), FREE, np.uint8), meta)
        self.assertAlmostEqual(summary['new_area_m2'], 30.0, delta=0.5)

    def test_accepted_differences_are_written_onto_the_map(self):
        found, _ = self.differences(at(at(base_cells(), 3.0, 4.8, 3.5, 5.3, OCCUPIED), 5.0, 1.0, 5.1, 2.0, FREE))
        added = next(d for d in found if d['kind'] == 'added')
        added['decision'] = 'accepted'
        out = compare.apply(base_cells(), found)
        self.assertEqual(out[HEIGHT - 51, 32], OCCUPIED)   # (3.25, 5.05)
        self.assertEqual(out[HEIGHT - 16, 50], OCCUPIED)   # the removed one was not accepted: the wall stays


    def test_a_scan_a_degree_turned_is_lined_up_before_comparing(self):
        """A robot localised a degree out turns its whole scan: far walls land a cell or two off. Lined up first,
        nothing has changed."""
        from unittest import mock
        meta = compare._turned(META, math.radians(1.5), (0.0, 0.0), (0.0, 0.0))
        with mock.patch.object(compare, 'align', lambda b, bm, s, sm: (sm, None)):
            unaligned, _ = compare.compare(base_cells(), META, base_cells(), meta, NODES, EDGES)
        self.assertTrue(unaligned)   # 0.26 m out at the far corner: past the tolerance
        found, summary = compare.compare(base_cells(), META, base_cells(), meta, NODES, EDGES)
        self.assertEqual(found, [])
        self.assertAlmostEqual(summary['aligned']['turn_deg'], -1.5, delta=0.3)   # walls a cell thick: a little play

    def test_a_finer_scan_keeps_its_thin_walls(self):
        """A 5 cm wall line in a scan onto a 10 cm map: every map cell it crosses is a wall, wherever the line falls
        in the cell."""
        fine = {**META, 'resolution_m': 0.05, 'width_cells': WIDTH * 2, 'height_cells': HEIGHT * 2}
        scan = np.full((HEIGHT * 2, WIDTH * 2), FREE, np.uint8)
        scan[HEIGHT * 2 - 40:HEIGHT * 2 - 30, 61] = OCCUPIED   # x 3.05 to 3.1, y 1.5 to 2.0
        out = compare.resample(scan, fine, META)
        self.assertTrue((out[HEIGHT - 20:HEIGHT - 15, 30] == OCCUPIED).all())
        self.assertEqual(out[HEIGHT - 17, 29], FREE)


DATA = Path(__file__).parent / 'data' / 'grid_hall'


class GridHallReScanTest(SimpleTestCase):
    """Two live re-scans of Grid hall by GZ01 in Gazebo, 18 December 2026, against map floor9-v9 (0.2 m cells; the
    scans are 0.05 m). The first with nothing changed; the second the blind test, after Nitro changed the world
    without saying where. Her answer key: A, a 0.8 m box added at (14.0, 14.0) on edge G11-G11_12; B, a 0.6 m box
    added at (26.5, 16.0) away from every edge; C, a 1.0 m corner of a rack removed, x 11.6-12.6, y 17.6-18.6. The
    blind scan started 0.8 degrees out, which without lining up gave seven false differences. Both scans also see
    something 0.3 m in from the south wall at (18.1, 0.5) that the map does not have."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.doc = json.loads((DATA / 'grid_hall.json').read_text())
        cls.base = compare.read_png((DATA / 'floor9-v9.png').read_bytes())

    def differences(self, name):
        doc = self.doc
        found, summary = compare.compare(self.base, doc['base'], compare.read_png((DATA / f'{name}.png').read_bytes()),
                                         doc[name], {k: tuple(v) for k, v in doc['nodes'].items()}, doc['edges'])
        return found, summary

    def near(self, found, kind, x, y, within=0.3):
        return [d for d in found if d['kind'] == kind and math.hypot(d['centre'][0] - x, d['centre'][1] - y) <= within]

    def test_nothing_changed_finds_only_the_south_wall_object(self):
        found, summary = self.differences('rescan_unchanged')
        self.assertEqual(len(found), 1)
        self.assertEqual(len(self.near(found, 'added', 18.1, 0.5)), 1)
        self.assertGreater(summary['compared_m2'], 550)

    def test_the_blind_test_finds_the_three_changes_and_nothing_false(self):
        found, summary = self.differences('rescan_blind')
        [a] = self.near(found, 'added', 14.0, 14.0)
        self.assertEqual(a['edges'], [['G11', 'G11_12']])
        [b] = self.near(found, 'added', 26.5, 16.0)
        self.assertEqual(b['edges'], [])
        [c] = self.near(found, 'removed', 12.1, 18.1, within=0.5)
        self.assertTrue(11.6 <= c['box'][0] and c['box'][2] <= 12.6 + 0.01)
        self.assertEqual(len(self.near(found, 'added', 18.1, 0.5)), 1)
        self.assertEqual(len(found), 4)
        self.assertAlmostEqual(summary['aligned']['turn_deg'], -0.55, delta=0.3)


class ReScanApiTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        self.floor, _ = make_floor()
        self.editor, token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.published = published_version(self.editor, self.floor)
        self.draft = self.published.drafts.get()
        self.robot = make_robot(current_map_version=self.published)
        online(self.redis, map_id=self.published.vda_map_id, position_initialized=True)
        self.as_user(token)

    def post(self, url, body):
        with self.captureOnCommitCallbacks(execute=True):
            return super().post(url, body)

    def start(self, **body):
        return self.post(f'/api/map/versions/{self.draft.pk}/scans/', {'robot': self.robot.pk, 'mode': 'explore', **body})

    def finished(self, scan_cells):
        """A re-scan started, run and its grid uploaded by the robot."""
        self.assertEqual(self.start().status_code, 201)
        scan = MapScan.objects.get()
        MapScan.objects.filter(pk=scan.pk).update(status='saving')
        scans.receive_grid(None, scan.scan_id, ros_yaml(), as_pgm(scan_cells))
        scan.refresh_from_db()
        return scan

    def test_a_floor_with_a_published_map_is_re_scanned_from_it_by_default(self):
        res = self.client.get(f'/api/map/versions/{self.draft.pk}/scans/')
        self.assertEqual(res.data['rescan'], {'from_map': {'id': self.published.pk, 'number': 1,
                                                           'map_id': self.published.vda_map_id}, 'why_not': None})
        self.assertIsNone(res.data['robots'][0]['why_not_rescan'])
        res = self.start()
        self.assertEqual(res.status_code, 201, res.data)
        scan = MapScan.objects.get()
        self.assertEqual(scan.from_map, self.published)
        [command] = commands(self.redis)
        self.assertEqual(command['params'], {'scanId': scan.scan_id, 'mode': 'explore', 'maxSpeed_mps': 0.5,
                                             'maxDuration_s': 7200.0, 'fromMap': self.published.vda_map_id})

    def test_a_draft_is_numbered_as_it_would_be_published(self):
        res = self.client.get(f'/api/map/versions/{self.draft.pk}/')
        self.assertEqual((res.data['number'], res.data['next_number']), (None, 2))
        self.assertIsNone(self.client.get(f'/api/map/versions/{self.published.pk}/').data['next_number'])

    def test_a_re_scan_takes_no_starting_pose_and_a_marked_one_means_a_first_scan(self):
        self.assertEqual(self.start(rescan=True, x_m=1.0, y_m=1.0, theta_rad=0.0).status_code, 400)
        self.assertEqual(self.start(x_m=1.0, y_m=1.0, theta_rad=0.0).status_code, 201)
        self.assertIsNone(MapScan.objects.get().from_map)

    def test_the_robot_must_be_on_the_map_and_localised(self):
        online(self.redis, map_id=self.published.vda_map_id, position_initialized=False)
        self.assertEqual(self.client.get(f'/api/map/versions/{self.draft.pk}/scans/').data['robots'][0]['why_not_rescan'],
                         'not localised')
        self.assertIn('not localised', self.start().data['detail'])
        online(self.redis, map_id='', position_initialized=True)
        self.assertIn(f'not on map {self.published.vda_map_id}', self.start().data['detail'])
        self.assertEqual(self.start(rescan=False).status_code, 201)   # a first scan needs neither

    def test_a_draft_whose_grid_has_changed_takes_no_re_scan(self):
        services.replace_grid(self.editor, self.draft, ros_yaml(), as_pgm(at(base_cells(), 2, 2, 3, 3, OCCUPIED)))
        res = self.client.get(f'/api/map/versions/{self.draft.pk}/scans/')
        self.assertIn('no longer map version 1', res.data['rescan']['why_not'])
        self.assertIn('No re-scan', self.start().data['detail'])

    def test_its_grid_is_compared_not_written_and_accepted_differences_go_into_the_draft(self):
        before = self.draft.grid_sha256
        scan = self.finished(at(at(base_cells(), 3.0, 4.8, 3.5, 5.3, OCCUPIED), 5.0, 1.0, 5.1, 2.0, FREE))
        self.draft.refresh_from_db()
        self.assertEqual((scan.status, self.draft.grid_sha256), ('done', before))   # the draft is untouched so far
        res = self.client.get(f'/api/map/scans/{scan.pk}/')
        self.assertEqual([(d['id'], d['kind'], d['edges']) for d in res.data['differences']],
                         [(1, 'added', [['C', 'D']]), (2, 'removed', [])])
        self.assertNotIn('cells', res.data['differences'][0])
        self.assertTrue(res.data['differences_png'])
        self.assertEqual(res.data['from_map']['map_id'], self.published.vda_map_id)

        res = self.post(f'/api/map/scans/{scan.pk}/decide/', {'ids': [1], 'decision': 'accepted'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual([d['decision'] for d in res.data['differences']], ['accepted', 'pending'])
        self.draft.refresh_from_db()
        grid = Grid.of(self.draft)
        self.assertEqual(grid.value(3.25, 5.05), OCCUPIED)   # the new object
        self.assertEqual(grid.value(5.05, 1.5), OCCUPIED)    # the wall gone: not accepted, so still there
        self.assertTrue(AuditLog.objects.filter(action='decide_scan_differences', object_id=str(scan.pk)).exists())

        self.post(f'/api/map/scans/{scan.pk}/decide/', {'ids': [1, 2], 'decision': 'rejected'})
        self.draft.refresh_from_db()
        self.assertEqual(Grid.of(self.draft).value(3.25, 5.05), FREE)

    def test_a_retried_upload_changes_nothing(self):
        cells = at(base_cells(), 3.0, 4.8, 3.5, 5.3, OCCUPIED)
        scan = self.finished(cells)
        self.post(f'/api/map/scans/{scan.pk}/decide/', {'ids': [1], 'decision': 'accepted'})
        scans.receive_grid(None, scan.scan_id, ros_yaml(), as_pgm(cells))
        scan.refresh_from_db()
        self.assertEqual(scan.differences[0]['decision'], 'accepted')

    def test_differences_no_longer_apply_once_the_draft_grid_is_changed_some_other_way(self):
        scan = self.finished(at(base_cells(), 3.0, 4.8, 3.5, 5.3, OCCUPIED))
        services.replace_grid(self.editor, self.draft, ros_yaml(), as_pgm(at(base_cells(), 2, 2, 3, 3, OCCUPIED)))
        res = self.post(f'/api/map/scans/{scan.pk}/decide/', {'ids': [1], 'decision': 'accepted'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('changed since', res.data['detail'])
        self.assertEqual(self.post(f'/api/map/scans/{scan.pk}/decide/', {'ids': [9], 'decision': 'accepted'}).status_code,
                         400)

    def test_a_first_scan_has_no_differences_to_decide(self):
        self.assertEqual(self.start(rescan=False).status_code, 201)
        scan = MapScan.objects.get()
        MapScan.objects.filter(pk=scan.pk).update(status='saving')
        scans.receive_grid(None, scan.scan_id, ros_yaml(), pgm())
        res = self.post(f'/api/map/scans/{scan.pk}/decide/', {'ids': [1], 'decision': 'accepted'})
        self.assertIn('Only a finished re-scan', res.data['detail'])


class SimulatedReScanTest(RedisMixin, TestCase):
    """A simulated robot re-scans the floor it is on, end to end: started from its map, sent by fleetcore's follower
    with fromMap, its grid uploaded and compared. Its walls are the map's, so nothing has changed."""

    def test_a_simulated_robot_re_scans_its_floor_and_finds_it_unchanged(self):
        from apps.mission.tests.harness import FleetHarness
        from apps.sim.tests.helpers import BASE, scenario

        class Harness(FleetHarness):
            uploads = []

            def _trace(self, where, body):
                if where.endswith('/scanUpload'):
                    self.uploads.append(body)
                super()._trace(where, body)

        floor = {**BASE['floor'], 'map': {'width_m': 20, 'height_m': 5, 'walls': [[11, 2.5, 11, 5]]}}
        h = Harness(scenario(floor=floor))
        robot = h.robots['R1']
        robot.current_map_version = h.version
        robot.save(update_fields=['current_map_version'])
        key = robot_key('fleetsim', 'R1')
        user, _ = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        draft = services.new_draft(user, h.version)
        follower = scans.ScanFollower()

        def tick():
            h.run(1)
            sent = [json.loads(c) for c in self.redis.lpop(SCANS, 100) or []]
            h._send(follower.step(sent, h.live_view(), h.now))
            h.dispatcher.scanning = follower.scanning

        h.run(2)
        online(self.redis, key, **{k: v for k, v in h.live_view()[key].items() if k != 'received_at'})
        with self.captureOnCommitCallbacks(execute=True):
            scan = scans.start(user, draft, robot, 'explore')
        self.assertEqual(scan.from_map, h.version)
        for _ in range(300):
            tick()
            scan.refresh_from_db()
            if scan.phase == 'explored':
                break
        self.assertEqual((scan.status, scan.phase), ('running', 'explored'))
        self.assertEqual(h.live_view()[key]['map_id'], h.version.vda_map_id)   # a re-scan keeps its map's mapId
        with self.captureOnCommitCallbacks(execute=True):
            scans.stop(user, scan, keep=True)
        for _ in range(5):
            tick()
        [upload] = h.uploads
        import base64
        scans.receive_grid(None, upload['scanId'], upload['yaml'], base64.b64decode(upload['image_base64']))
        scan.refresh_from_db()
        self.assertEqual(scan.status, 'done')
        self.assertEqual(scan.differences, [])
        self.assertGreater(scan.comparison['compared_m2'], 40)
