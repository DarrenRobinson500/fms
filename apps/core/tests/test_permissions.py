"""What each seeded function may do (S1 acceptance: permission tests per function).

Each row of MATRIX is one function and the status codes it should get for each action. Adding an endpoint
or a function means adding a column or a row here."""
from rest_framework.test import APITestCase

from apps.core.models import Function, StaffProfile
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map.models import MapVersion
from apps.robot.tests.helpers import make_robot
from apps.site.models import Floor, Site

# action -> (method, url, body)
ACTIONS = {
    'read_stations':   ('get', '/api/site/stations/', None),
    'create_site':     ('post', '/api/site/sites/', {'name': 'New site'}),
    'update_site':     ('patch', '/api/site/sites/{site}/', {'name': 'Renamed'}),
    'read_people':     ('get', '/api/core/users/', None),
    'create_person':   ('post', '/api/core/users/', {'email': 'new@fleet.test', 'password': 'a-long-pass-123'}),
    'read_functions':  ('get', '/api/core/functions/', None),
    'change_authority': ('patch', '/api/core/functions/{requester}/', {'app_access': ['operator', 'site']}),
    'read_audit':      ('get', '/api/core/audit/', None),
    # A new robot model is a draft document; the RobotModel row follows when it is published (CONVENTIONS 159).
    'create_robot_model': ('post', '/api/sim/robot-models/', {'name': 'model_{n}'}),
    'read_maps':       ('get', '/api/map/versions/', None),
    'edit_map_draft':  ('post', '/api/map/versions/{draft}/nodes/', {'key': 'N{n}', 'x_m': 1, 'y_m': 1}),
    # Allowed, then refused for want of a reason (400): shows the permission without moving the map.
    'roll_back_map':   ('post', '/api/map/floors/{floor}/rollback/', {'version': '{draft}'}),
    'register_robot':  ('post', '/api/robot/robots/', {'name': 'Robot {n}', 'manufacturer': 'acme',
                                                      'serial': 'S{n}', 'model': '{model}'}),
    'set_maintenance': ('post', '/api/robot/robots/{robot}/maintenance/', {'maintenance': True, 'reason': 'check'}),
    # Allowed, then rejected by intake (422, station_unknown): shows the permission without queueing work.
    'ask_mission':     ('post', '/api/mission/missions/', {'kind': 'transport', 'source': 999999, 'destination': 999998}),
    'mission_priority': ('post', '/api/mission/missions/{mission}/priority/', {'priority': 'high', 'reason': 'ward call'}),
    # The test robot has never reported, so it is offline: fleetcore is asked to release it (202).
    'release_traffic': ('post', '/api/traffic/robots/{robot}/release/', {'reason': 'robot pushed away by hand'}),
    'fleet_stop':      ('post', '/api/fleet/stop/', {'reason': 'permission test'}),
    'see_camera':      ('get', '/api/fleet/robots/{robot}/images/', None),   # looking needs it too (DOC-0014)
}

OK, CREATED, ACCEPTED, BAD, FORBIDDEN, REJECTED = 200, 201, 202, 400, 403, 422
F = FORBIDDEN

MATRIX = {
    #                    stations site site people person funcs authority audit model maps draft rollback robot maint.
    #                    mission priority release stop camera
    'REQUESTER':         (OK, F, F, F, F, F, F, F, F, OK, F, F, F, F, REJECTED, F, F, F, F),
    'OPERATOR':          (OK, F, F, F, F, F, F, F, F, OK, F, BAD, F, OK, REJECTED, OK, ACCEPTED, ACCEPTED, OK),
    'INFECTION_CONTROL': (OK, F, F, F, F, F, F, F, F, OK, F, F, F, F, REJECTED, F, F, ACCEPTED, F),
    'MAINTENANCE':       (OK, F, F, F, F, F, F, F, F, OK, F, F, F, OK, F, F, F, ACCEPTED, F),
    'SITE_ADMIN':        (OK, CREATED, OK, OK, CREATED, OK, F, F, CREATED, OK, CREATED, BAD, CREATED, OK, REJECTED, OK,
                          ACCEPTED, ACCEPTED, OK),
    None:                (OK, F, F, F, F, F, F, F, F, OK, F, F, F, F, F, F, F, F, F),
}


class PermissionMatrixTest(ApiMixin, APITestCase):

    def setUp(self):
        self.site = Site.objects.create(name='Hospital')
        self.floor = Floor.objects.create(site=self.site, name='Ground', level=0)
        self.draft = MapVersion.objects.create(floor=self.floor)
        self.robot = make_robot()
        from django.utils import timezone

        from apps.mission.models import Mission
        self.mission = Mission.objects.create(kind='transport', status='queued', requested_at=timezone.now())
        self.calls = 0

    def run_action(self, token, action):
        from apps.core.management.commands.seed_core import seed_functions
        seed_functions()
        method, url, body = ACTIONS[action]
        self.calls += 1
        values = {'site': self.site.pk, 'requester': Function.objects.get(code='REQUESTER').pk,
                  'floor': self.floor.pk, 'draft': self.draft.pk, 'n': self.calls, 'robot': self.robot.pk,
                  'model': self.robot.model_id, 'mission': self.mission.pk}
        url = url.format(**values)
        if body:
            body = {k: v.format(**values) if isinstance(v, str) else v for k, v in body.items()}
        self.as_user(token)
        return getattr(self.client, method)(url, body, format='json') if body else getattr(self.client, method)(url)

    def test_each_function_gets_what_the_matrix_says(self):
        for code, expected in MATRIX.items():
            for (action, want) in zip(ACTIONS, expected):
                with self.subTest(function=code, action=action):
                    _, token = make_user(functions=[code] if code else [])
                    res = self.run_action(token, action)
                    self.assertEqual(res.status_code, want, res.data)

    def test_an_administrator_may_do_everything(self):
        _, token = make_user(admin=True)
        for action in ACTIONS:
            with self.subTest(action=action):
                self.assertIn(self.run_action(token, action).status_code, (OK, CREATED, ACCEPTED, BAD, REJECTED))

    def test_the_admin_access_level_alone_changes_authority_but_grants_no_apps(self):
        user, token = make_user(functions=['SITE_ADMIN'])
        user.staff_profile.role = StaffProfile.Role.ADMIN
        user.staff_profile.save()
        self.assertEqual(self.run_action(token, 'change_authority').status_code, OK)
        self.assertEqual(self.run_action(token, 'read_audit').status_code, OK)
        user.staff_profile.functions.clear()
        self.assertEqual(self.run_action(token, 'read_people').status_code, FORBIDDEN)

    def test_an_inactive_function_grants_nothing(self):
        _, token = make_user(functions=['SITE_ADMIN'])
        Function.objects.filter(code='SITE_ADMIN').update(is_active=False)
        self.assertEqual(self.run_action(token, 'create_site').status_code, FORBIDDEN)
        self.assertEqual(self.run_action(token, 'read_people').status_code, FORBIDDEN)

    def test_without_signing_in_everything_is_401(self):
        for method, url, _ in ACTIONS.values():
            with self.subTest(url=url):
                url = url.format(site=self.site.pk, requester=1, floor=self.floor.pk, draft=self.draft.pk, robot=self.robot.pk,
                                 mission=self.mission.pk)
                self.assertEqual(getattr(self.client, method)(url).status_code, 401)

    def test_me_lists_the_apps_and_permissions_the_front_ends_show(self):
        _, token = make_user(functions=['SITE_ADMIN', 'OPERATOR'])
        self.as_user(token)
        me = self.client.get('/api/auth/me/').data
        self.assertEqual(me['apps'], ['docs', 'operator', 'people', 'site'])
        self.assertEqual(me['capabilities'], ['docs.documents', 'operator.fleet_resume', 'operator.fleet_stop', 'operator.mission_control',
                                              'operator.missions', 'operator.robot_camera', 'operator.robot_status', 'operator.traffic', 'people.users', 'site.map_publish', 'site.maps', 'site.robot_models',
                                              'site.robots', 'site.simulations', 'site.sites'])
        self.assertEqual(sorted(f['code'] for f in me['functions']), ['OPERATOR', 'SITE_ADMIN'])
        self.assertFalse(me['is_admin'])
