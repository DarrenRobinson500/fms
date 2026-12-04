"""Fleet API: a fleet stop goes straight to every robot (and its lamp off if on), is recorded, audited and
alerted; resuming is per robot or per floor, needs a reason and the permission; alerts are listed and
acknowledged."""
import json

from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.fleet.models import Alert, FleetCommand
from apps.map.models import MapVersion
from apps.robot.live import OUTBOUND, RESUME, STOPPED, state_key
from apps.robot.tests.helpers import RedisMixin, make_robot
from apps.site.models import Floor, Site


class FleetStopApiTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        site = Site.objects.create(name='Hospital')
        self.floor = Floor.objects.create(site=site, name='Ground', level=0)
        version = MapVersion.objects.create(floor=self.floor)
        self.r1 = make_robot(current_map_version=version)
        self.r2 = make_robot(name='Tug 2', serial='R2', current_map_version=version)
        self.redis.set(state_key('acme/R2'), json.dumps({'lamp_on': True}))
        _, token = make_user(email='ops@fleet.test', functions=['OPERATOR'])
        self.as_user(token)

    def outbound(self):
        return [(f['robot'], [a['actionType'] for a in json.loads(f['body'])['actions']])
                for _, f in self.redis.xrange(OUTBOUND)]

    def test_a_stop_goes_to_every_robot_at_once_and_is_recorded(self):
        res = self.post('/api/fleet/stop/', {})   # no reason needed: nothing should slow a stop
        self.assertEqual((res.status_code, res.data['robots']), (202, 2))
        self.assertEqual(sorted(self.outbound()), [('acme/R1', ['startPause']),
                                                   ('acme/R2', ['startPause', 'stopIrradiation'])])
        self.assertEqual(set(self.redis.hkeys(STOPPED)), {'acme/R1', 'acme/R2'})
        command = FleetCommand.objects.get()
        self.assertEqual((command.action, command.scope, sorted(command.robots)), ('stop', 'fleet', ['acme/R1', 'acme/R2']))
        self.assertTrue(AuditLog.objects.filter(action='fleet_stop', object_id=str(command.pk)).exists())
        alert = Alert.objects.get(kind='fleet_stop')
        self.assertEqual((alert.severity, alert.cleared_at), ('critical', None))
        status = self.client.get('/api/fleet/status/').data
        self.assertEqual(({r['name'] for r in status['stopped']}, status['alerts_critical']), ({'Tug 1', 'Tug 2'}, 1))

    def test_resuming_is_per_robot_or_floor_with_a_reason(self):
        self.post('/api/fleet/stop/', {'reason': 'spill in corridor B'})
        url = f'/api/fleet/robots/{self.r1.pk}/resume/'
        self.assertEqual(self.post(url, {}).status_code, 400)
        res = self.post(url, {'reason': 'spill cleaned'})
        self.assertEqual((res.status_code, res.data['robots']), (202, ['acme/R1']))
        self.assertEqual(self.redis.smembers(RESUME), {'acme/R1'})   # fleetcore unmarks it and sends stopPause
        res = self.post(f'/api/fleet/floors/{self.floor.pk}/resume/', {'reason': 'all clear'})
        self.assertEqual(sorted(res.data['robots']), ['acme/R1', 'acme/R2'])
        self.assertEqual(AuditLog.objects.filter(action='fleet_resume').count(), 2)

    def test_resuming_what_is_not_stopped_is_a_conflict(self):
        res = self.post(f'/api/fleet/robots/{self.r1.pk}/resume/', {'reason': 'go'})
        self.assertEqual(res.status_code, 409)
        self.assertFalse(self.redis.smembers(RESUME))

    def test_who_may_stop_and_resume(self):
        for function, stop, resume in (('REQUESTER', 403, 403), ('MAINTENANCE', 202, 403),
                                       ('INFECTION_CONTROL', 202, 403), ('SITE_ADMIN', 202, 202)):
            with self.subTest(function=function):
                _, token = make_user(functions=[function])
                self.as_user(token)
                self.assertEqual(self.post('/api/fleet/stop/', {}).status_code, stop)
                self.assertEqual(self.post(f'/api/fleet/robots/{self.r1.pk}/resume/', {'reason': 'ok'}).status_code,
                                 resume)


class AlertApiTest(RedisMixin, ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        from apps.fleet.alerts import raise_alert
        self.robot = make_robot()
        self.offline = raise_alert('offline:acme/R1', 'offline', 'warning', 'Tug 1 is offline', robot=self.robot)
        self.failed = raise_alert('mission:1', 'mission_failed', 'warning', 'Mission 1 failed')
        _, token = make_user(email='ops@fleet.test', functions=['MAINTENANCE'])
        self.as_user(token)

    def test_raising_again_while_open_does_nothing_and_clearing_closes(self):
        from apps.fleet.alerts import clear_alert, raise_alert
        self.assertEqual(raise_alert('offline:acme/R1', 'offline', 'warning', 'again').pk, self.offline.pk)
        clear_alert('offline:acme/R1')
        again = raise_alert('offline:acme/R1', 'offline', 'warning', 'offline again')
        self.assertNotEqual(again.pk, self.offline.pk)

    def test_open_alerts_are_listed_and_acknowledged(self):
        ids = lambda q='': {a['id'] for a in self.client.get(f'/api/fleet/alerts/{q}').data['results']}  # noqa: E731
        self.assertEqual(ids(), {self.offline.pk, self.failed.pk})
        res = self.post(f'/api/fleet/alerts/{self.offline.pk}/acknowledge/', {})
        self.assertEqual((res.status_code, res.data['acknowledged_by_name']), (200, 'ops@fleet.test'))
        self.assertIsNone(res.data['cleared_at'])            # a condition: open until the robot is back
        res = self.post(f'/api/fleet/alerts/{self.failed.pk}/acknowledge/', {})
        self.assertIsNotNone(res.data['cleared_at'])         # an event: acknowledging clears it
        self.assertEqual(ids(), {self.offline.pk})
        self.assertEqual(ids('?state=all'), {self.offline.pk, self.failed.pk})
        self.assertEqual(AuditLog.objects.filter(action='acknowledge').count(), 2)
