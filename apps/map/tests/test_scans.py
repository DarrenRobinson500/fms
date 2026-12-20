"""Scanning a floor with a robot (ICD Draft 4, Maps: Scanning a floor; apps.map.scans): starting, finishing and
throwing away a scan from the API, the robot's upload into the draft, what fleetcore sends and follows, and a
simulated robot exploring a floor end to end."""
import json
import math

import numpy as np
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.core import clock
from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.fleet.models import Alert
from apps.map import scans, services
from apps.map.grid import FREE, OCCUPIED, Grid
from apps.map.models import MapScan
from apps.robot.live import ONLINE, SCANS, robot_key, scan_map_key, state_key
from apps.robot.tests.helpers import RedisMixin, make_robot

from .helpers import graph_document, make_floor, pgm, published_version, ros_yaml


def online(redis, key='acme/R1', **state):
    redis.set(state_key(key), json.dumps({'received_at': clock.now(), 'operating_mode': 'AUTOMATIC', 'driving': False,
                                          'nodes_left': 0, **state}))
    redis.sadd(ONLINE, key)


def commands(redis):
    return [json.loads(c) for c in redis.lrange(SCANS, 0, -1)]


class ScanApiTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        self.floor, _ = make_floor()
        self.editor, token = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        self.published = published_version(self.editor, self.floor)
        self.draft = self.published.drafts.get()   # the draft that follows a publish (CONVENTIONS 155)
        self.robot = make_robot(current_map_version=self.published)
        online(self.redis)
        self.as_user(token)

    def post(self, url, body):   # what is sent once the change is committed (fleet:scans) is sent here too
        with self.captureOnCommitCallbacks(execute=True):
            return super().post(url, body)

    def start(self, **body):
        body = {'rescan': False, **body}   # a first scan, from scratch (ReScanTest has re-scans)
        return self.post(f'/api/map/versions/{self.draft.pk}/scans/', {'robot': self.robot.pk, 'mode': 'explore', **body})

    def test_a_scan_starts_with_the_pose_marked_on_the_plan_and_goes_to_fleetcore(self):
        res = self.start(x_m=2.0, y_m=1.5, theta_rad=1.5708, reason='first scan of the ward')
        self.assertEqual(res.status_code, 201, res.data)
        scan = MapScan.objects.get()
        self.assertEqual((scan.status, scan.mode, scan.version_id, scan.started_by), ('starting', 'explore', self.draft.pk,
                                                                                      self.editor))
        [command] = commands(self.redis)
        self.assertEqual((command['robot'], command['do']), ('acme/R1', 'start'))
        self.assertEqual(command['params'], {'scanId': scan.scan_id, 'mode': 'explore', 'maxSpeed_mps': 0.5,
                                             'maxDuration_s': 7200.0, 'x': 2.0, 'y': 1.5, 'theta': 1.5708})
        self.assertTrue(AuditLog.objects.filter(action='start_scan', object_id=str(scan.pk)).exists())
        self.assertIn(self.editor, self.draft.editors.all())   # touched: not dropped as an unchanged copy

    def test_a_pose_is_given_in_full_or_not_at_all(self):
        self.assertEqual(self.start(x_m=2.0).status_code, 400)
        res = self.start()
        self.assertEqual(res.status_code, 201)
        self.assertNotIn('x', commands(self.redis)[0]['params'])

    def test_only_an_idle_robot_on_the_floor_in_automatic_scans(self):
        online(self.redis, nodes_left=3)
        self.assertIn('busy', self.start().data['detail'])
        online(self.redis, operating_mode='MANUAL')
        self.assertIn('manual mode', self.start().data['detail'])
        self.redis.srem(ONLINE, 'acme/R1')
        self.assertIn('offline', self.start().data['detail'])
        online(self.redis)
        from apps.site.models import Floor
        other_floor = Floor.objects.create(site=self.floor.site, name='First', level=1)
        from apps.map.models import MapVersion
        self.robot.current_map_version = MapVersion.objects.create(floor=other_floor)
        self.robot.save()
        self.assertIn('another floor', self.start().data['detail'])
        self.assertFalse(MapScan.objects.exists())

    def test_one_scan_at_a_time_on_a_floor_and_only_into_a_draft(self):
        self.assertEqual(self.start().status_code, 201)
        other = make_robot(name='Tug 2', serial='R2', current_map_version=self.published)
        online(self.redis, 'acme/R2')
        res = self.start(robot=other.pk)
        self.assertIn('already scanning this floor', res.data['detail'])
        res = self.post(f'/api/map/versions/{self.published.pk}/scans/', {'robot': other.pk, 'mode': 'drive'})
        self.assertIn('Only a draft', res.data['detail'])

    def test_the_form_lists_robots_on_the_floor_with_why_one_cannot_scan(self):
        make_robot(name='Tug 2', serial='R2', current_map_version=self.published)   # never heard from
        data = self.client.get(f'/api/map/versions/{self.draft.pk}/scans/').data
        self.assertEqual({r['name']: r['why_not'] for r in data['robots']}, {'Tug 1': None, 'Tug 2': 'offline'})

    def test_finishing_asks_the_robot_to_save_and_throwing_away_to_drop_it(self):
        scan = MapScan.objects.get(pk=self.start().data['id'])
        res = self.post(f'/api/map/scans/{scan.pk}/finish/', {})
        self.assertIn('not started scanning yet', res.data['detail'])   # nothing to keep before it runs
        MapScan.objects.filter(pk=scan.pk).update(status='running')
        self.assertEqual(self.post(f'/api/map/scans/{scan.pk}/finish/', {}).data['status'], 'saving')
        self.assertEqual(commands(self.redis)[-1], {'scan_id': scan.scan_id, 'robot': 'acme/R1', 'do': 'stop',
                                                    'params': {'keep': True}})
        res = self.post(f'/api/map/scans/{scan.pk}/discard/', {'reason': 'missed the east wing'})
        self.assertEqual((res.data['status'], res.data['why']), ('discarded', 'missed the east wing'))
        self.assertEqual(commands(self.redis)[-1]['params'], {'keep': False})
        self.assertIn('already thrown away', self.post(f'/api/map/scans/{scan.pk}/discard/', {}).data['detail'])

    def test_resume_is_for_an_exploring_scan_under_way(self):
        scan = MapScan.objects.get(pk=self.start(mode='drive').data['id'])
        MapScan.objects.filter(pk=scan.pk).update(status='running')
        self.assertIn('joystick', self.post(f'/api/map/scans/{scan.pk}/resume/', {}).data['detail'])
        MapScan.objects.filter(pk=scan.pk).update(mode='explore')
        self.assertEqual(self.post(f'/api/map/scans/{scan.pk}/resume/', {}).status_code, 200)
        sent = commands(self.redis)
        for phase, why in (('lowBattery', 'battery is low'), ('timeUp', 'time limit')):   # ICD Draft 6: it has stopped for good
            MapScan.objects.filter(pk=scan.pk).update(phase=phase)
            res = self.post(f'/api/map/scans/{scan.pk}/resume/', {})
            self.assertEqual((res.status_code, why in res.data['detail']), (400, True), res.data)
        self.assertEqual(commands(self.redis), sent)   # nothing more was sent
        self.assertEqual(commands(self.redis)[-1]['do'], 'resume')

    def test_a_draft_being_scanned_for_is_neither_published_nor_removed(self):
        self.start()
        self.draft.refresh_from_db()
        with self.assertRaisesMessage(services.MapError, 'scanning'):
            services.publish(self.editor, self.draft, acknowledge_warnings=True)
        res = self.client.delete(f'/api/map/versions/{self.draft.pk}/')
        self.assertEqual(res.status_code, 409)

    def test_the_robot_uploads_its_grid_into_the_draft_which_keeps_its_graph(self):
        scan = MapScan.objects.get(pk=self.start().data['id'])
        MapScan.objects.filter(pk=scan.pk).update(status='saving')
        _, robot_token = make_user(email='robot-r1@fleet.test')   # a robot's FMS API token (ICD, Maps: Fetch)
        self.as_user(robot_token)
        grid = pgm(walls=False)
        files = lambda: {'yaml': SimpleUploadedFile('scan.yaml', ros_yaml(origin=(0.5, 0.0, 0.0)).encode()),  # noqa: E731
                         'image': SimpleUploadedFile('scan.pgm', grid),
                         'pose_graph': SimpleUploadedFile('scan.posegraph', b'pose graph bytes')}
        res = self.client.post(f'/api/map/scans/{scan.scan_id}/grid/', files(), format='multipart')
        self.assertEqual((res.status_code, res.data['status']), (200, 'done'), res.data)
        self.draft.refresh_from_db()
        scan.refresh_from_db()
        self.assertEqual((self.draft.origin_x_m, Grid.of(self.draft).value(5.0, 2.0)), (0.5, FREE))   # no middle wall now
        self.assertEqual(self.draft.nodes.count(), len(graph_document()['nodes']))
        self.assertEqual((bytes(scan.pose_graph), scan.ended_at is not None), (b'pose graph bytes', True))
        self.assertIn('Scanned by Tug 1', self.draft.reason)
        # A retry of the same upload changes nothing; another grid is not wanted now.
        self.assertEqual(self.client.post(f'/api/map/scans/{scan.scan_id}/grid/', files(), format='multipart').status_code, 200)
        other = {'yaml': SimpleUploadedFile('scan.yaml', ros_yaml().encode()), 'image': SimpleUploadedFile('scan.pgm', pgm())}
        self.assertEqual(self.client.post(f'/api/map/scans/{scan.scan_id}/grid/', other, format='multipart').status_code, 400)

    def test_a_goal_is_sent_once_with_a_new_action_id_and_kept_for_the_live_view(self):
        scan = MapScan.objects.get(pk=self.start(mode='drive', x_m=2.0, y_m=1.5, theta_rad=0.5).data['id'])
        url = f'/api/map/scans/{scan.pk}/goal/'
        self.assertIn('under way', self.post(url, {'goal': 'start'}).data['detail'])   # not before it runs
        MapScan.objects.filter(pk=scan.pk).update(status='running', phase='driving')
        res = self.post(url, {'goal': 'toward', 'x': 6.25, 'y': 3.5})
        self.assertEqual(res.status_code, 200, res.data)
        first = res.data['goal']
        self.assertEqual((first['type'], first['x'], first['y']), ('exploreToward', 6.25, 3.5))
        self.assertEqual(commands(self.redis)[-1], {
            'scan_id': scan.scan_id, 'robot': 'acme/R1', 'do': 'goal',
            'params': {'action_id': first['action_id'], 'type': 'exploreToward', 'x': 6.25, 'y': 3.5}})
        second = self.post(url, {'goal': 'start'}).data['goal']   # in either mode; replaces the last
        self.assertEqual(second['type'], 'returnToStart')
        self.assertNotEqual(second['action_id'], first['action_id'])
        live = self.client.get(f'/api/map/scans/{scan.pk}/').data['live']
        self.assertEqual((live['goal']['status'], live['goal']['x'], live['goal']['theta']), ('SENT', 2.0, 0.5))
        online(self.redis, actions={second['action_id']: 'RUNNING'})
        self.assertEqual(self.client.get(f'/api/map/scans/{scan.pk}/').data['live']['goal']['status'], 'RUNNING')
        self.assertEqual(AuditLog.objects.filter(action='scan_goal').count(), 2)

    def test_a_goal_must_be_a_point_or_the_start_and_not_once_the_robot_has_stopped(self):
        scan = MapScan.objects.get(pk=self.start().data['id'])
        MapScan.objects.filter(pk=scan.pk).update(status='running')
        url = f'/api/map/scans/{scan.pk}/goal/'
        self.assertIn('numbers', self.post(url, {'goal': 'toward', 'x': 'here'}).data['detail'])
        self.assertIn('not home', self.post(url, {'goal': 'home'}).data['detail'])
        for phase, why in (('lowBattery', 'battery is low'), ('timeUp', 'time limit')):
            MapScan.objects.filter(pk=scan.pk).update(phase=phase)
            self.assertIn(why, self.post(url, {'goal': 'start'}).data['detail'])
        self.assertFalse([c for c in commands(self.redis) if c['do'] == 'goal'])

    def test_resuming_drops_the_goal_the_robot_drops(self):
        scan = MapScan.objects.get(pk=self.start().data['id'])
        MapScan.objects.filter(pk=scan.pk).update(status='running', phase='travelling')
        self.post(f'/api/map/scans/{scan.pk}/goal/', {'goal': 'toward', 'x': 1, 'y': 1})
        self.post(f'/api/map/scans/{scan.pk}/resume/', {})
        scan.refresh_from_db()
        self.assertEqual(scan.goal, {})
        self.assertIsNone(self.client.get(f'/api/map/scans/{scan.pk}/').data['live']['goal'])

    def test_the_live_view_shows_the_robot_and_this_scans_map_so_far(self):
        scan = MapScan.objects.get(pk=self.start().data['id'])
        online(self.redis, x=3.0, y=1.0, wifi_rssi_dbm=-61.0,
               scan={'scan_id': scan.scan_id, 'phase': 'exploring', 'area_m2': 12.5, 'distance_m': 4.0, 'frontiers': 3})
        self.redis.set(scan_map_key('acme/R1'), json.dumps({'scanId': scan.scan_id, 'received_at': clock.now() - 2,
                                                            'grid': {'png_base64': 'AAA', 'resolution_m': 0.1,
                                                                     'origin': [0, 0, 0]}}))
        live = self.client.get(f'/api/map/scans/{scan.pk}/').data['live']
        self.assertEqual((live['robot']['x'], live['robot']['wifi_rssi_dbm'], live['progress']['frontiers']), (3.0, -61.0, 3))
        self.assertEqual((live['map']['grid']['png_base64'], live['map']['age_s'] >= 2), ('AAA', True))
        self.redis.set(scan_map_key('acme/R1'), json.dumps({'scanId': 'another', 'received_at': clock.now(), 'grid': {}}))
        self.assertIsNone(self.client.get(f'/api/map/scans/{scan.pk}/').data['live']['map'])


class ScanFollowerTest(TestCase):
    """fleetcore's part (apps.map.scans.ScanFollower)."""

    def setUp(self):
        floor, _ = make_floor()
        published = published_version(None, floor)
        self.robot = make_robot(current_map_version=published)
        self.scan = MapScan.objects.create(scan_id='s1', floor=floor, version=published.drafts.get(), robot=self.robot,
                                           mode='explore', started_at=timezone.now())
        self.follower = scans.ScanFollower()

    def step(self, now, state=None, commands=()):
        out = self.follower.step(list(commands), {'acme/R1': {'online': True, **(state or {})}}, now)
        self.scan.refresh_from_db()
        return [(a['actionType'], a['actionId']) for _, _, body in out for a in body['actions']]

    def test_start_is_sent_again_until_the_robot_answers(self):
        start = {'scan_id': 's1', 'robot': 'acme/R1', 'do': 'start', 'params': scans.start_params(self.scan)}
        self.assertEqual(self.step(100.0, commands=[start]), [('startMapping', 'scan-s1-start')])
        self.assertEqual(self.step(110.0), [])
        self.assertEqual(self.step(131.0), [('startMapping', 'scan-s1-start')])   # RESEND_S, unchanged
        self.assertEqual(self.follower.scanning, {'acme/R1'})
        self.assertEqual(self.step(140.0, {'actions': {'scan-s1-start': 'RUNNING'}}), [])
        self.assertEqual(self.scan.status, 'running')
        self.assertEqual(self.step(200.0, {'actions': {'scan-s1-start': 'RUNNING'}}), [])   # answered: not sent again

    def test_progress_and_the_trail_with_the_wifi_signal_are_kept(self):
        state = {'actions': {'scan-s1-start': 'RUNNING'}, 'x': 1.0, 'y': 1.0, 'wifi_rssi_dbm': -58.0,
                 'scan': {'scan_id': 's1', 'phase': 'exploring', 'area_m2': 20.0, 'distance_m': 3.0, 'frontiers': 4.0}}
        self.step(1.0, state)
        self.step(2.0, {**state, 'x': 1.4})          # under a metre: no new point
        self.step(3.0, {**state, 'x': 2.5, 'wifi_rssi_dbm': None})
        self.assertEqual((self.scan.phase, self.scan.area_m2, self.scan.frontiers), ('exploring', 20.0, 4))
        self.assertEqual([p[1:] for p in self.scan.trail], [[1.0, 1.0, -58.0], [2.5, 1.0, None]])

    def test_a_scan_the_robot_ends_without_saving_fails_with_its_reason_and_an_alert(self):
        self.step(1.0, {'actions': {'scan-s1-start': 'FAILED'},
                        'action_reasons': {'scan-s1-start': 'joystick out of range for 10 minutes'}})
        self.assertEqual((self.scan.status, self.scan.why), ('failed', 'joystick out of range for 10 minutes'))
        self.assertTrue(Alert.objects.filter(key='scan:s1').exists())
        self.assertEqual(self.follower.scanning, {'acme/R1'})   # as it was when the tick began
        self.step(2.0)
        self.assertEqual(self.follower.scanning, set())

    def test_stop_and_resume_are_sent(self):
        actions = self.step(1.0, commands=[{'scan_id': 's1', 'robot': 'acme/R1', 'do': 'resume'},
                                           {'scan_id': 's1', 'robot': 'acme/R1', 'do': 'resume'},
                                           {'scan_id': 's1', 'robot': 'acme/R1', 'do': 'stop', 'params': {'keep': True}}])
        self.assertEqual(actions, [('resumeExploring', 'scan-s1-resume-1'), ('resumeExploring', 'scan-s1-resume-2'),
                                   ('stopMapping', 'scan-s1-stop')])


    def test_a_goal_is_sent_once_and_the_robots_answer_kept(self):
        goal = {'scan_id': 's1', 'robot': 'acme/R1', 'do': 'goal',
                'params': {'action_id': 'g1', 'type': 'exploreToward', 'x': 4.0, 'y': 2.0}}
        self.assertEqual(self.step(1.0, commands=[goal]), [('exploreToward', 'g1')])
        self.assertEqual(self.step(40.0), [])   # once only: a person asked
        self.scan.goal = {'action_id': 'g1', 'type': 'exploreToward', 'x': 4.0, 'y': 2.0}
        self.scan.save()
        self.step(41.0, {'actions': {'g1': 'RUNNING'}})
        self.assertNotIn('status', self.scan.goal)
        self.step(42.0, {'actions': {'g1': 'FAILED'}, 'action_reasons': {'g1': 'no way there'}})
        self.assertEqual((self.scan.goal['status'], self.scan.goal['why']), ('FAILED', 'no way there'))
        self.step(43.0, {'actions': {}})   # the robot has forgotten it: the answer stays
        self.assertEqual(self.scan.goal['status'], 'FAILED')
        self.assertEqual(self.scan.status, 'starting')   # a goal's answer is not the scan's


class BridgeScanTest(RedisMixin, TransactionTestCase):

    def test_the_scan_entry_goes_into_live_state_and_the_latest_scan_map_is_kept(self):
        import asyncio

        from apps.bridge.bridge import Bridge, live_fields
        from apps.bridge.messages import decode
        from apps.robot.live import LiveStore, async_client
        from apps.robot.tests.helpers import payload_of
        state = payload_of('valid', 'state_minimal')
        state['information'] = [
            {'infoType': 'scan', 'infoLevel': 'INFO', 'infoReferences': [
                {'referenceKey': 'scanId', 'referenceValue': 's1'}, {'referenceKey': 'phase', 'referenceValue': 'held'},
                {'referenceKey': 'area_m2', 'referenceValue': '41.5'}, {'referenceKey': 'frontiers', 'referenceValue': 'x'}]},
            {'infoType': 'wifi', 'infoLevel': 'INFO', 'infoReferences': [{'referenceKey': 'rssi_dbm', 'referenceValue': '-67'}]}]
        topic = f'uagv/v2/{state["manufacturer"]}/{state["serialNumber"]}/state'
        fields = live_fields(decode(topic, json.dumps(state).encode())[1])
        self.assertEqual(fields['scan'], {'scan_id': 's1', 'phase': 'held', 'area_m2': 41.5, 'distance_m': None,
                                          'frontiers': None})
        self.assertEqual(fields['wifi_rssi_dbm'], -67.0)
        for phase in ('travelling', 'waiting', 'lowBattery', 'timeUp', 'dancing'):   # ICD Draft 6; one not known is left blank
            state['information'][0]['infoReferences'][1]['referenceValue'] = phase
            kept = live_fields(decode(topic, json.dumps(state).encode())[1])['scan']['phase']
            self.assertEqual(kept, None if phase == 'dancing' else phase)
        state['information'] = []
        self.assertIsNone(live_fields(decode(topic, json.dumps(state).encode())[1])['scan'])   # the scan is over

        robot = make_robot(manufacturer=state['manufacturer'], serial=state['serialNumber'])
        scan_map = {k: state[k] for k in ('headerId', 'timestamp', 'version', 'manufacturer', 'serialNumber')}
        scan_map.update(scanId='s1', grid={'png_base64': 'iVBOR', 'resolution_m': 0.1, 'origin': [0, 0, 0]})

        from apps.core.dbworker import DbWorker

        async def go():
            client, db = async_client(), DbWorker('test-db')
            try:
                bridge = Bridge(LiveStore(client), db)
                return await bridge.handle(topic.replace('/state', '/scanMap'), json.dumps(scan_map).encode())
            finally:
                await client.aclose()
                db.close()

        self.assertEqual(asyncio.run(go()), 'ok')
        kept = json.loads(self.redis.get(scan_map_key(robot_key(robot.manufacturer, robot.serial))))
        self.assertEqual((kept['scanId'], kept['grid']['png_base64']), ('s1', 'iVBOR'))


class SimulatedScanTest(RedisMixin, TestCase):
    """A simulated robot explores a floor with a wall across it, end to end: started through the service, sent by
    fleetcore's follower, its grid uploaded into the draft. The grid has the wall where the scenario has it."""

    def test_a_simulated_robot_explores_the_floor_and_its_grid_goes_into_the_draft(self):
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
            scan = scans.start(user, draft, robot, 'explore', pose=(1.0, 1.0, 0.0))
        for _ in range(300):
            tick()
            scan.refresh_from_db()
            if scan.phase == 'explored':
                break
        self.assertEqual((scan.status, scan.phase, scan.frontiers), ('running', 'explored', 0))
        self.assertEqual(h.live_view()[key]['operating_mode'], 'TEACHIN')
        self.assertGreater(len(scan.trail), 10)
        self.assertGreater(scan.area_m2, 40)

        with self.captureOnCommitCallbacks(execute=True):
            scans.stop(user, scan, keep=True)
        for _ in range(5):
            tick()
        [upload] = h.uploads
        import base64
        scans.receive_grid(None, upload['scanId'], upload['yaml'], base64.b64decode(upload['image_base64']))
        tick()
        scan.refresh_from_db()
        draft.refresh_from_db()
        self.assertEqual(scan.status, 'done')
        self.assertEqual(h.live_view()[key]['operating_mode'], 'AUTOMATIC')
        grid = Grid.of(draft)
        self.assertEqual(grid.value(11.0, 4.0), OCCUPIED)   # the wall
        self.assertEqual(grid.value(9.0, 1.0), FREE)        # the corridor
        self.assertEqual(draft.nodes.count(), 6)            # the draft kept its graph
        self.assertGreater(np.count_nonzero(grid.cells == FREE) * grid.resolution ** 2, 40)


class SimulatedScanLimitsTest(RedisMixin, TestCase):
    """A simulated robot's scan stops at its time limit and at the battery's scan reserve, keeps its grid and waits for
    the person to finish it or throw it away (ICD Draft 6)."""

    def setUp(self):
        super().setUp()
        from apps.mission.tests.harness import FleetHarness
        from apps.sim.tests.helpers import BASE, scenario
        floor = {**BASE['floor'], 'map': {'width_m': 20, 'height_m': 5, 'walls': [[11, 2.5, 11, 5]]}}
        self.h = FleetHarness(scenario(floor=floor))
        self.agent = self.h.sim.robots['R1']

    def act(self, kind, action_id, **params):
        from apps.mission import orders
        body = orders.instant(orders.action(kind, action_id, 'NONE', scanId='s1', **params))
        self.h._send([(robot_key('fleetsim', 'R1'), 'instantActions', body)])
        self.h.run(2)

    def stopped_in(self, phase):
        """It is in this phase, stays where it is, refuses to resume, and keeps its scan until told."""
        self.assertEqual((self.agent.scan.phase, self.agent.mode), (phase, 'TEACHIN'))
        at = (self.agent.x, self.agent.y)
        self.act('resumeExploring', f'resume-{phase}')
        self.h.run(5)
        self.assertEqual(self.agent.action_states[f'resume-{phase}']['actionStatus'], 'FAILED')
        self.assertEqual((self.agent.scan.phase, self.agent.x, self.agent.y), (phase, *at))
        self.assertEqual(self.agent.action_states['start']['actionStatus'], 'RUNNING')

    def test_it_stops_at_its_time_limit_and_can_still_be_finished(self):
        self.act('startMapping', 'start', mode='explore', maxDuration_s=10.0)
        self.assertEqual(self.agent.scan.phase, 'exploring')
        self.h.run(10)
        self.stopped_in('timeUp')
        self.act('stopMapping', 'stop', keep=True)
        self.assertEqual(self.agent.action_states['start']['actionStatus'], 'FINISHED')
        self.assertIsNone(self.agent.scan)

    def test_it_stops_at_the_scan_reserve_and_says_so_even_after_its_time_is_up(self):
        self.act('startMapping', 'start', mode='explore', maxDuration_s=12.0)
        self.agent.energy_wh = self.agent.model.battery.capacity_wh * 0.15
        self.h.run(2)
        self.stopped_in('lowBattery')
        self.h.run(15)
        self.assertEqual(self.agent.scan.phase, 'lowBattery')
        self.act('stopMapping', 'stop', keep=False)
        self.assertEqual(self.agent.action_states['start']['actionStatus'], 'FAILED')


class SimulatedScanGoalsTest(RedisMixin, TestCase):
    """A simulated robot drives itself to a goal (ICD Draft 6): to a point and on, back to the start facing as it
    started, and refuses a point it cannot get within a metre of. A new goal or the battery reserve replaces one."""

    def setUp(self):
        super().setUp()
        from apps.mission.tests.harness import FleetHarness
        from apps.sim.tests.helpers import BASE, scenario
        floor = {**BASE['floor'], 'map': {'width_m': 20, 'height_m': 5, 'walls': [[11, 2.5, 11, 5]]}}
        self.h = FleetHarness(scenario(floor=floor))
        self.agent = self.h.sim.robots['R1']

    def act(self, kind, action_id, **params):
        from apps.mission import orders
        body = orders.instant(orders.action(kind, action_id, 'NONE', scanId='s1', **params))
        self.h._send([(robot_key('fleetsim', 'R1'), 'instantActions', body)])
        self.h.run(1)

    def status(self, action_id):
        return self.agent.action_states[action_id]['actionStatus']

    def until(self, action_id, seconds=120):
        for _ in range(seconds):
            if self.status(action_id) != 'RUNNING':
                break
            self.h.run(1)
        return self.status(action_id)

    def test_driven_it_goes_to_the_point_waits_and_comes_back_to_the_start(self):
        start = (self.agent.x, self.agent.y, self.agent.theta)
        self.act('startMapping', 'start', mode='drive')
        self.act('exploreToward', 'g1', x=9.0, y=2.0)
        self.assertEqual((self.status('g1'), self.agent.scan.phase), ('RUNNING', 'travelling'))
        self.assertEqual(self.until('g1'), 'FINISHED')
        self.assertEqual(self.agent.scan.phase, 'waiting')
        self.assertLess(math.dist((self.agent.x, self.agent.y), (9.0, 2.0)), 0.05)
        self.act('returnToStart', 'g2')
        self.assertEqual(self.until('g2'), 'FINISHED')
        self.assertEqual(self.agent.scan.phase, 'waiting')
        self.assertLess(math.dist((self.agent.x, self.agent.y), start[:2]), 0.05)
        self.assertLess(abs(self.agent.theta - start[2]), 0.05)

    def test_exploring_it_explores_on_from_the_point(self):
        self.act('startMapping', 'start', mode='explore')
        self.act('exploreToward', 'g1', x=13.0, y=2.0)
        self.assertEqual(self.until('g1'), 'FINISHED')
        self.assertEqual(self.agent.scan.phase, 'exploring')

    def test_a_point_in_a_wall_fails_and_a_new_goal_replaces_one(self):
        self.act('startMapping', 'start', mode='drive')
        self.act('exploreToward', 'wall', x=11.0, y=4.5)
        self.assertEqual((self.status('wall'), self.agent.action_states['wall']['resultDescription']),
                         ('FAILED', 'no way there'))
        self.assertEqual(self.agent.scan.phase, 'driving')
        self.act('exploreToward', 'g1', x=17.0, y=1.0)
        self.act('returnToStart', 'g2')
        self.assertEqual(self.status('g1'), 'FAILED')
        self.assertEqual(self.until('g2'), 'FINISHED')

    def test_the_battery_reserve_ends_a_goal_and_refuses_more(self):
        self.act('startMapping', 'start', mode='explore')
        self.act('exploreToward', 'g1', x=17.0, y=1.0)
        self.agent.energy_wh = self.agent.model.battery.capacity_wh * 0.15
        self.h.run(2)
        self.assertEqual((self.status('g1'), self.agent.scan.phase), ('FAILED', 'lowBattery'))
        self.act('returnToStart', 'g2')
        self.assertEqual(self.status('g2'), 'FAILED')
