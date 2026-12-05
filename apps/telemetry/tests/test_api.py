"""The telemetry API: who may read it, and scope."""
import tempfile

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.core.tests.helpers import ApiMixin, make_user
from apps.robot.models import RobotEvent
from apps.telemetry.kpis import store
from apps.telemetry.models import Export

from .helpers import DAY, World, at


class TelemetryApiTest(ApiMixin, APITestCase):

    def setUp(self):
        self.w = World()
        robot = self.w.robot('T1')
        self.w.event(robot, at(9), RobotEvent.Kind.ONLINE, by='state')
        self.w.state(robot, at(9), self.w.version)
        store(self.w.floor, DAY)
        self.operator, self.token = make_user(functions=['OPERATOR'])
        self.as_user(self.token)

    def test_kpis_for_a_range_of_days_with_their_definitions(self):
        res = self.client.get(f'/api/telemetry/kpis/?floor={self.w.floor.pk}&from=2026-03-01&to=2026-03-03')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual([d['date'] for d in res.data['days']], ['2026-03-02'])
        self.assertIn('fleet_robot_hours', res.data['days'][0]['values'])
        names = {k['name']: k for k in res.data['kpis']}
        self.assertEqual(names['transport_on_time_pct']['unit'], '%')

    def test_a_range_is_checked(self):
        res = self.client.get(f'/api/telemetry/kpis/?floor={self.w.floor.pk}&from=2026-03-03&to=2026-03-01')
        self.assertEqual(res.status_code, 400)
        res = self.client.get(f'/api/telemetry/kpis/?floor={self.w.floor.pk}&from=2025-01-01&to=2026-03-01')
        self.assertEqual(res.status_code, 400)

    def test_compute_a_day_again(self):
        res = self.post('/api/telemetry/kpis/compute/', {'floor': self.w.floor.pk, 'date': '2026-03-02'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['days'][0]['values']['fleet_robot_hours'], 0.0)

    def test_scope_limits_floors(self):
        self.operator.staff_profile.floors.set([self.w.other])
        res = self.client.get(f'/api/telemetry/kpis/?floor={self.w.floor.pk}')
        self.assertEqual(res.status_code, 400)
        res = self.client.get(f'/api/telemetry/events/?floor={self.w.floor.pk}')
        self.assertEqual(res.status_code, 400)
        res = self.client.get('/api/telemetry/events/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual({e['floor'] for e in res.data['events']}, {self.w.other.pk})   # their floor's map only

    def test_events(self):
        res = self.client.get(f'/api/telemetry/events/?floor={self.w.floor.pk}&source=robot')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual([e['kind'] for e in res.data['events']], ['online'])
        self.assertEqual(self.client.get('/api/telemetry/events/?source=gossip').status_code, 400)
        self.assertEqual(self.client.get('/api/telemetry/events/?limit=many').status_code, 400)

    def test_without_the_operator_app_nothing(self):
        _, token = make_user()
        self.as_user(token)
        self.assertEqual(self.client.get(f'/api/telemetry/kpis/?floor={self.w.floor.pk}').status_code, 403)
        self.assertEqual(self.client.get('/api/telemetry/events/').status_code, 403)

    def test_exports_are_listed_and_only_an_administrator_runs_one(self):
        res = self.post('/api/telemetry/exports/', {'date': '2026-03-02'})
        self.assertEqual(res.status_code, 403)
        _, admin = make_user(admin=True)
        self.as_user(admin)
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media, SNOWFLAKE_ACCOUNT=''):
            res = self.post('/api/telemetry/exports/', {'date': '2026-03-02'})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['status'], Export.Status.EXPORTED)
        self.assertEqual(self.client.get('/api/telemetry/exports/').data[0]['date'], '2026-03-02')
