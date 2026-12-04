"""Robot models API (FMS-MAP-06 traversability profile)."""
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.robot.models import RobotModel

TUG = {'name': 'Tug', 'footprint_length_m': 1.0, 'footprint_width_m': 0.6, 'max_speed_mps': 1.2,
       'min_run_width_m': 0.9, 'payload_kg': 300, 'capabilities': ['transport']}


class RobotModelApiTest(ApiMixin, APITestCase):

    def setUp(self):
        self.user, token = make_user(functions=['SITE_ADMIN'])
        self.as_user(token)

    def test_create_read_and_update_audited(self):
        res = self.post('/api/robot/models/', TUG)
        self.assertEqual(res.status_code, 201, res.data)
        pk = res.data['id']
        self.assertEqual(self.client.get('/api/robot/models/').data[0]['name'], 'Tug')
        res = self.patch(f'/api/robot/models/{pk}/', {'max_speed_mps': 1.0})
        self.assertEqual(res.status_code, 200)
        row = AuditLog.objects.filter(object_type='robot.robotmodel').order_by('-id').first()
        self.assertEqual((row.action, row.before, row.after), ('update', {'max_speed_mps': 1.2}, {'max_speed_mps': 1.0}))

    def test_bad_values_are_refused(self):
        cases = [
            ({'footprint_width_m': 0}, 'footprint_width_m'),
            ({'max_gap_m': -1}, 'max_gap_m'),
            ({'min_run_width_m': 0.5}, 'min_run_width_m'),  # narrower than the robot
            ({'capabilities': ['flying']}, 'capabilities'),
            ({'battery_capacity_wh': 0}, 'battery_capacity_wh'),
            ({'power_drive_w': -5}, 'power_drive_w'),
            ({'charge_reserve_pct': 120}, 'charge_reserve_pct'),
            ({'charge_must_pct': 70}, 'charge_must_pct'),        # above the opportunistic 60
            ({'charge_critical_pct': 30}, 'charge_must_pct'),    # above must-charge 25
        ]
        for change, field in cases:
            with self.subTest(field):
                res = self.post('/api/robot/models/', {**TUG, **change})
                self.assertEqual(res.status_code, 400)
                self.assertIn(field, res.data)
        self.assertFalse(RobotModel.objects.exists())

    def test_charge_levels_default_to_the_specifications_and_can_be_changed_per_model(self):
        pk = self.post('/api/robot/models/', TUG).data['id']
        model = RobotModel.objects.get(pk=pk)
        self.assertEqual((model.charge_opportunistic_pct, model.charge_must_pct, model.charge_critical_pct,
                          model.charge_reserve_pct), (60, 25, 15, 15))
        res = self.patch(f'/api/robot/models/{pk}/', {'charge_opportunistic_pct': 50, 'charge_must_pct': 30})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self.patch(f'/api/robot/models/{pk}/', {'charge_must_pct': 55}).status_code, 400)

    def test_others_may_read_but_not_change(self):
        _, token = make_user(functions=['REQUESTER'])
        self.as_user(token)
        self.assertEqual(self.client.get('/api/robot/models/').status_code, 200)
        self.assertEqual(self.post('/api/robot/models/', TUG).status_code, 403)

    def test_models_are_never_deleted(self):
        pk = self.post('/api/robot/models/', TUG).data['id']
        self.assertEqual(self.client.delete(f'/api/robot/models/{pk}/').status_code, 405)
