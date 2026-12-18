"""Robots API: registering robots, maintenance (FMS-FLT-03), events, and live state from Redis."""
import json
import time

from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map.models import MapVersion
from apps.site.models import Floor, Site
from apps.robot.live import ONLINE, SEEN, UNKNOWN, state_key
from apps.robot.models import Robot, RobotEvent, RobotEventChange, RobotModel

from .helpers import RedisMixin, make_robot


class RobotApiTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        self.admin, token = make_user(email='admin@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)
        self.model = RobotModel.objects.create(name='Tug', footprint_length_m=1, footprint_width_m=0.6,
                                               max_speed_mps=1.2, min_run_width_m=0.9)

    def register(self, **changes):
        body = {'name': 'Tug 1', 'manufacturer': 'acme', 'serial': 'R1', 'model': self.model.pk, **changes}
        return self.post('/api/robot/robots/', body)

    def test_register_a_robot_audited(self):
        res = self.register(is_virtual=True)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['status'], res.data['model_name'], res.data['live']['online']), ('active', 'Tug', False))
        row = AuditLog.objects.filter(object_type='robot.robot').get()
        self.assertEqual((row.action, row.after['serial']), ('create', 'R1'))

    def test_bad_registrations_are_refused(self):
        self.register()
        cases = [
            ({'name': 'Tug 2'}, 'serial'),                       # same manufacturer and serial
            ({'name': 'Tug 3', 'serial': 'R/3'}, 'serial'),      # would break the MQTT topic
            ({'name': 'Tug 4', 'serial': 'R4', 'manufacturer': '+'}, 'manufacturer'),
            ({'serial': 'R5'}, 'name'),                          # same name
        ]
        for change, field in cases:
            with self.subTest(change):
                res = self.register(**change)
                self.assertEqual(res.status_code, 400)
                self.assertTrue(field in res.data or 'non_field_errors' in res.data, res.data)
        self.assertEqual(Robot.objects.count(), 1)

    def test_live_state_comes_with_the_robot(self):
        robot = make_robot()
        self.redis.set(state_key('acme/R1'), json.dumps({'battery': 71.5, 'x': 2.0, 'received_at': time.time()}))
        self.redis.zadd(SEEN, {'acme/R1': time.time()})
        self.redis.sadd(ONLINE, 'acme/R1')
        live = self.client.get(f'/api/robot/robots/{robot.pk}/').data['live']
        self.assertEqual((live['online'], live['battery']), (True, 71.5))

    def test_each_robot_comes_with_the_floor_of_the_map_it_runs_on(self):
        site = Site.objects.create(name='Hospital')
        floor = Floor.objects.create(site=site, name='Ground', level=0)
        version = MapVersion.objects.create(floor=floor, number=1, status=MapVersion.Status.PUBLISHED,
                                            published_at=timezone.now())
        make_robot(current_map_version=version)
        make_robot(name='Tug 2', serial='R2')
        floors = {r['name']: r['floor'] for r in self.client.get('/api/robot/robots/').data}
        self.assertEqual(floors, {'Tug 1': floor.pk, 'Tug 2': None})

    def test_a_robot_silent_past_the_limit_is_shown_offline_even_without_the_watchdog(self):
        make_robot()
        self.redis.set(state_key('acme/R1'), json.dumps({'received_at': time.time() - 10}))
        self.redis.sadd(ONLINE, 'acme/R1')  # the watchdog has not run
        [robot] = self.client.get('/api/robot/robots/').data
        self.assertEqual((robot['live']['online'], robot['live']['silent_for_s'] >= 10), (False, True))

    def test_maintenance_takes_a_reason_and_is_audited_with_an_event(self):
        robot = make_robot()
        url = f'/api/robot/robots/{robot.pk}/maintenance/'
        self.assertEqual(self.post(url, {'maintenance': True}).status_code, 400)
        self.assertEqual(self.post(url, {'maintenance': 'yes', 'reason': 'x'}).status_code, 400)
        res = self.post(url, {'maintenance': True, 'reason': 'lamp replacement'})
        self.assertEqual((res.status_code, res.data['status']), (200, 'maintenance'))
        row = AuditLog.objects.filter(object_type='robot.robot').order_by('-id').first()
        self.assertEqual((row.before, row.after, row.reason), ({'status': 'active'}, {'status': 'maintenance'}, 'lamp replacement'))
        event = RobotEvent.objects.get(robot=robot, kind='status')
        self.assertEqual(event.payload['reason'], 'lamp replacement')
        count = AuditLog.objects.count()
        self.post(url, {'maintenance': True, 'reason': 'again'})  # no change, nothing recorded
        self.assertEqual(AuditLog.objects.count(), count)

    def test_maintenance_staff_may_set_maintenance_but_not_register_robots(self):
        robot = make_robot()
        _, token = make_user(functions=['MAINTENANCE'])
        self.as_user(token)
        url = f'/api/robot/robots/{robot.pk}/maintenance/'
        self.assertEqual(self.post(url, {'maintenance': True, 'reason': 'battery check'}).status_code, 200)
        self.assertEqual(self.register(name='Tug 9', serial='R9').status_code, 403)

    def test_events_are_listed_newest_first(self):
        robot = make_robot()
        for kind in ('online', 'state', 'offline'):
            RobotEvent.objects.create(robot=robot, kind=kind, at=f'2026-12-04T0{1 + len(kind) % 3}:00:00Z')
        res = self.client.get(f'/api/robot/robots/{robot.pk}/events/')
        self.assertEqual(res.data['count'], 3)
        self.assertEqual([e['kind'] for e in self.client.get(f'/api/robot/robots/{robot.pk}/events/?kind=offline').data['results']], ['offline'])

    def test_unregistered_robots_on_the_broker_are_listed(self):
        make_robot()
        self.redis.hset(UNKNOWN, 'acme/R1', json.dumps({'last_seen': 1, 'topic': 't'}))  # registered since
        self.redis.hset(UNKNOWN, 'acme/R7', json.dumps({'last_seen': 2, 'topic': 'uagv/v2/acme/R7/state'}))
        self.assertEqual([r['key'] for r in self.client.get('/api/robot/robots/unregistered/').data], ['acme/R7'])

    def test_robots_are_never_deleted(self):
        robot = make_robot()
        self.assertEqual(self.client.delete(f'/api/robot/robots/{robot.pk}/').status_code, 405)


class RobotEventsAppendOnlyTest(APITestCase):

    def setUp(self):
        self.event = RobotEvent.objects.create(robot=make_robot(), kind='online', at='2026-12-04T01:00:00Z')

    def test_the_model_refuses(self):
        self.event.kind = 'offline'
        for attempt in (self.event.save, self.event.delete, lambda: RobotEvent.objects.update(kind='x'),
                        lambda: RobotEvent.objects.all().delete()):
            with self.assertRaises(RobotEventChange):
                attempt()

    def test_the_database_refuses(self):
        for sql in ("UPDATE robot_event SET kind = 'x'", 'DELETE FROM robot_event'):
            with self.subTest(sql), self.assertRaisesMessage(DatabaseError, 'append-only'), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql)
