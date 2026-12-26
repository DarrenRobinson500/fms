"""Seeing what a robot's camera sees (ICD Draft 6, Camera; DOC-0014): operators and administrators ask for a
picture; fleetcore sends captureImage and follows it; the robot uploads a JPEG with its token; a refusal keeps the
robot's reason; no picture is asked for in a no_camera zone; a site can have a blocked robot send one by itself;
pictures go after 24 hours; asking and looking are audited. And the FMS's simulated robots answer captureImage."""
import base64
import io
import json
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework.test import APITestCase

from apps.core import clock
from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.fleet import camera
from apps.fleet.alerts import raise_alert
from apps.fleet.models import RobotImage
from apps.fleet.serializers import AlertSerializer
from apps.map.models import MapCurrent, MapVersion, MapZone
from apps.robot.live import CAMERA, ONLINE, state_key
from apps.robot.tests.helpers import RedisMixin, make_robot
from apps.site.models import Floor, Site

KEY = 'acme/R1'


def jpeg(colour=(200, 0, 0), size=(64, 36), fmt='JPEG'):
    buf = io.BytesIO()
    Image.new('RGB', size, colour).save(buf, format=fmt)
    return buf.getvalue()


class CameraApiTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        self.site = Site.objects.create(name='Hospital')
        floor = Floor.objects.create(site=self.site, name='Ground', level=0)
        version = MapVersion.objects.create(floor=floor)
        MapZone.objects.create(version=version, name='Bay 4', kind='no_camera',   # while a draft: published is fixed
                               polygon={'type': 'Polygon', 'coordinates': [[[10, 0], [14, 0], [14, 4], [10, 4], [10, 0]]]})
        MapZone.objects.create(version=version, name='Ward 2', kind='no_camera',   # with a hole, 22 to 24 m
                               polygon={'type': 'Polygon', 'coordinates': [
                                   [[20, 0], [26, 0], [26, 6], [20, 6], [20, 0]],
                                   [[22, 2], [24, 2], [24, 4], [22, 4], [22, 2]]]})
        MapVersion.objects.filter(pk=version.pk).update(status='published', number=1, published_at=timezone.now())
        MapCurrent.objects.create(floor=floor, version=version, since=timezone.now())
        self.robot = make_robot(current_map_version=version)
        self.pose = (2.0, 1.0)
        self.operator, token = make_user(email='op@fleet.test', functions=['OPERATOR'])
        _, self.requester = make_user(email='ward@fleet.test', functions=['REQUESTER'])
        _, self.robot_token = make_user(email='robot@fleet.test')
        self.as_user(token)

    def at(self, x, y, **state):
        self.pose = (x, y)
        self.redis.set(state_key(KEY), json.dumps({'received_at': clock.now(), 'x': x, 'y': y, 'theta': 0.5,
                                                   'map_id': 'floor1-v1', **state}))
        self.redis.sadd(ONLINE, KEY)

    def ask(self, online=True):
        if online:   # spoken just now: a robot silent 2.5 s is offline
            self.at(*self.pose)
        with self.captureOnCommitCallbacks(execute=True):
            return self.post(f'/api/fleet/robots/{self.robot.pk}/images/', {})

    def upload(self, image_id, data, **fields):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.robot_token}')
        return self.client.post(f'/api/fleet/images/{image_id}/',
                                {'image': SimpleUploadedFile('p.jpg', data, 'image/jpeg'), **fields}, format='multipart')

    def test_an_operator_asks_and_fleetcore_is_told(self):
        res = self.ask()
        self.assertEqual(res.status_code, 202, res.data)
        image = RobotImage.objects.get()
        self.assertEqual((image.status, image.reason, image.asked_by, image.x_m, image.map_id),
                         ('asked', 'operator', self.operator, 2.0, 'floor1-v1'))
        self.assertEqual([json.loads(c) for c in self.redis.lrange(CAMERA, 0, -1)],
                         [{'image_id': image.image_id, 'robot': KEY}])
        self.assertTrue(AuditLog.objects.filter(action='ask_camera_image').exists())

    def test_only_operators_and_administrators_may_ask_or_look(self):
        self.as_user(self.requester)
        self.assertEqual(self.ask().status_code, 403)
        self.assertEqual(self.client.get(f'/api/fleet/robots/{self.robot.pk}/images/').status_code, 403)

    def test_no_picture_of_a_robot_offline_or_in_a_no_camera_zone(self):
        self.at(12.0, 2.0)
        res = self.ask()
        self.assertEqual(res.status_code, 409)
        self.assertIn('Bay 4', res.data['detail'])
        self.redis.srem(ONLINE, KEY)
        self.assertIn('offline', self.ask(online=False).data['detail'])
        self.assertFalse(RobotImage.objects.exists())

    def test_a_hole_in_a_no_camera_zone_is_outside_it(self):
        self.at(21.0, 3.0)
        self.assertIn('Ward 2', self.ask().data['detail'])
        self.at(23.0, 3.0)
        self.assertEqual(self.ask().status_code, 202)

    def test_the_robot_uploads_its_picture_and_an_operator_sees_it(self):
        self.ask()
        image = RobotImage.objects.get()
        res = self.upload(image.image_id, jpeg(), x='2.5', y='1.5', theta='0.1')
        self.assertEqual(res.data, {'imageId': image.image_id, 'status': 'received'})
        self.assertEqual(self.upload(image.image_id, jpeg()).status_code, 200)   # sent again: no change
        image.refresh_from_db()
        self.assertEqual((image.status, image.width, image.height, image.x_m), ('received', 64, 36, 2.5))
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.operator.auth_token.key}')
        [listed] = self.client.get(f'/api/fleet/robots/{self.robot.pk}/images/').data
        self.assertNotIn('jpeg_base64', listed)
        shown = self.client.get(f'/api/fleet/robot-images/{image.pk}/').data
        self.assertTrue(shown['jpeg_base64'])
        self.assertTrue(AuditLog.objects.filter(action='view_camera_image').exists())

    def test_an_upload_must_be_a_jpeg_it_asked_for(self):
        self.ask()
        image = RobotImage.objects.get()
        self.assertIn('JPEG', self.upload(image.image_id, jpeg(fmt='PNG')).data['detail'])
        self.assertIn('No picture', self.upload('0' * 32, jpeg()).data['detail'])
        big = jpeg(size=(4000, 4000)) + b'\0' * camera.MAX_BYTES
        self.assertIn('at most', self.upload(image.image_id, big).data['detail'])
        RobotImage.objects.filter(pk=image.pk).update(status='failed')
        self.assertIn('given up', self.upload(image.image_id, jpeg()).data['detail'])

    def test_pictures_go_after_a_day(self):
        self.ask()
        RobotImage.objects.update(asked_at=timezone.now() - timedelta(hours=25))
        self.ask()
        self.assertEqual(RobotImage.objects.count(), 1)


class CameraFollowerTest(RedisMixin, APITestCase):

    def setUp(self):
        super().setUp()
        self.site = Site.objects.create(name='Hospital')
        floor = Floor.objects.create(site=self.site, name='Ground', level=0)
        version = MapVersion.objects.create(floor=floor)
        MapVersion.objects.filter(pk=version.pk).update(status='published', number=1, published_at=timezone.now())
        self.robot = make_robot(current_map_version=version)
        self.follower = camera.CameraFollower()

    def asked(self):
        return RobotImage.objects.create(image_id='a' * 32, robot=self.robot)

    def test_it_sends_captureImage_and_keeps_a_refusal_with_the_robots_reason(self):
        image = self.asked()
        [(key, kind, body)] = self.follower.step([{'image_id': image.image_id, 'robot': KEY}], {KEY: {}}, 100.0)
        [action] = body['actions']
        self.assertEqual((key, kind, action['actionType'], action['blockingType']),
                         (KEY, 'instantActions', 'captureImage', 'NONE'))
        self.assertEqual({p['key']: p['value'] for p in action['actionParameters']},
                         {'imageId': image.image_id, 'reason': 'operator', 'maxWidth': 1280})
        aid = action['actionId']
        self.follower.step([], {KEY: {'actions': {aid: 'FAILED'}, 'action_reasons': {aid: 'camera not allowed here'}}},
                           101.0)
        image.refresh_from_db()
        self.assertEqual((image.status, image.why), ('failed', 'camera not allowed here'))

    def test_no_answer_in_90_seconds_is_given_up(self):
        image = self.asked()
        self.follower.step([{'image_id': image.image_id, 'robot': KEY}], {KEY: {}}, 100.0)
        self.follower.step([], {KEY: {}}, 189.0)
        image.refresh_from_db()
        self.assertEqual(image.status, 'asked')
        self.follower.step([], {KEY: {}}, 191.0)
        image.refresh_from_db()
        self.assertEqual(image.status, 'failed')
        self.assertIn('within 90 s', image.why)

    def test_a_site_that_wants_it_gets_a_picture_when_a_robot_is_newly_blocked_once_a_minute(self):
        blocked = {KEY: {'online': True, 'x': 1.0, 'y': 1.0, 'errors': [{'type': 'pathBlocked', 'level': 'WARNING'}]}}
        self.assertEqual(self.follower.step([], blocked, 100.0), [])   # the site has not asked for it
        Site.objects.filter(pk=self.site.pk).update(camera_on_blocked=True)
        self.follower.step([], {KEY: {'online': True}}, 101.0)        # clear, then blocked again
        [(_, _, body)] = self.follower.step([], blocked, 102.0)
        self.assertEqual(body['actions'][0]['actionType'], 'captureImage')
        self.assertEqual(RobotImage.objects.get().reason, 'blocked')
        self.assertEqual(self.follower.step([], blocked, 103.0), [])   # still blocked: not new
        self.follower.step([], {KEY: {'online': True}}, 110.0)
        self.assertEqual(self.follower.step([], blocked, 120.0), [])   # newly blocked again, within the minute

    def test_old_and_lost_pictures_go_without_anyone_asking(self):
        old, lost = self.asked(), RobotImage.objects.create(image_id='b' * 32, robot=self.robot)
        RobotImage.objects.filter(pk=old.pk).update(asked_at=timezone.now() - timedelta(hours=25))
        RobotImage.objects.filter(pk=lost.pk).update(asked_at=timezone.now() - timedelta(minutes=5))
        self.follower.step([], {}, 100.0)
        [left] = RobotImage.objects.all()
        self.assertEqual((left.pk, left.status), (lost.pk, 'failed'))

    def test_a_stuck_or_blocked_robots_alert_has_its_newest_picture_and_others_have_none(self):
        now = timezone.now()
        for n, (minutes, status) in enumerate([(30, 'received'), (3, 'received'), (1, 'failed')]):
            RobotImage.objects.create(image_id=str(n) * 32, robot=self.robot, status=status,
                                      asked_at=now - timedelta(minutes=minutes))
        stuck = raise_alert(f'robot-stuck:{KEY}', 'fault', 'warning', 'stuck', robot=self.robot, at=now)
        fault = raise_alert(f'fault:{KEY}', 'fault', 'warning', 'e-stop', robot=self.robot, at=now)
        blocked = raise_alert(f'robot-blocked:{KEY}', 'fault', 'warning', 'blocked', robot=self.robot, at=now)
        self.assertEqual(AlertSerializer(stuck).data['picture'], RobotImage.objects.get(image_id='1' * 32).pk)
        self.assertEqual(AlertSerializer(blocked).data['picture'], AlertSerializer(stuck).data['picture'])
        self.assertIsNone(AlertSerializer(fault).data['picture'])


class SimulatedCameraTest(APITestCase):

    def test_a_simulated_robot_answers_captureImage_with_a_jpeg(self):
        import random

        from apps.mission import orders
        from apps.sim.agent import VirtualRobot
        from apps.sim.scenario import load
        model = load('moved_shelf')[0].model('Sim tug 20 kWh')
        robot = VirtualRobot('S1', model, 'N1', (3.0, 4.0), 'floor1-v1', random.Random(1))
        robot.receive('instantActions', orders.instant(orders.action(
            'captureImage', 'img-x', 'NONE', imageId='x', reason='operator', maxWidth=640)), 10.0)
        [body] = [b for kind, b in robot.outbound(10.0) if kind == 'imageUpload']
        json.dumps(body)   # the engine writes every message into its trace as JSON
        self.assertEqual((body['imageId'], body['x'], body['y']), ('x', 3.0, 4.0))
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(body['jpeg_base64']))).format, 'JPEG')
        self.assertEqual(robot.action_states['img-x']['actionStatus'], 'FINISHED')
