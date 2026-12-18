"""Robot models API (FMS-MAP-06 traversability profile). Read-only: each model is the latest published version of
its document, changed through /api/sim/robot-models/ (CONVENTIONS 159; apps/sim/tests/test_robot_models.py)."""
from rest_framework.test import APITestCase

from apps.core.tests.helpers import ApiMixin, make_user
from apps.robot.models import RobotModel


class RobotModelApiTest(ApiMixin, APITestCase):

    def setUp(self):
        self.user, token = make_user(functions=['SITE_ADMIN'])
        self.as_user(token)
        self.model = RobotModel.objects.create(name='Wide tug (v2)', footprint_length_m=1, footprint_width_m=0.6,
                                               max_speed_mps=1.2, min_run_width_m=0.9, accel_mps2=0.8)

    def test_each_model_is_listed_with_its_key_and_how_it_moves(self):
        listed = self.client.get('/api/robot/models/').data[0]
        self.assertEqual((listed['key'], listed['name'], listed['accel_mps2'], listed['turn_rate_rps']),
                         ('wide_tug_v2', 'Wide tug (v2)', 0.8, 1.0))
        self.assertEqual(self.client.get(f'/api/robot/models/{self.model.pk}/').data['key'], 'wide_tug_v2')

    def test_models_are_changed_through_their_documents_only(self):
        self.assertEqual(self.post('/api/robot/models/', {'name': 'Tug'}).status_code, 405)
        self.assertEqual(self.patch(f'/api/robot/models/{self.model.pk}/', {'max_speed_mps': 1}).status_code, 405)
        self.assertEqual(self.client.delete(f'/api/robot/models/{self.model.pk}/').status_code, 405)

    def test_anyone_with_the_site_app_may_read_them(self):
        _, token = make_user(functions=['OPERATOR'])
        self.as_user(token)
        self.assertEqual(self.client.get('/api/robot/models/').status_code, 200)
