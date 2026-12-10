"""The People pages: people, their functions and passwords, and what functions may do."""
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.core.models import Function, User
from apps.core.tests.helpers import ApiMixin, make_user


class PeopleTest(ApiMixin, APITestCase):

    def setUp(self):
        self.manager, token = make_user(email='manager@fleet.test', functions=['SITE_ADMIN'])
        self.as_user(token)
        self.operator_fn = Function.objects.get(code='OPERATOR')

    def create(self, **over):
        body = {'email': 'New.Person@Fleet.Test', 'password': 'first-pass-123', 'first_name': 'Nia',
                'functions': [self.operator_fn.pk], **over}
        return self.post('/api/core/users/', body)

    def test_a_new_person_has_their_functions_and_must_choose_a_password(self):
        res = self.create()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['email'], 'new.person@fleet.test')
        self.assertEqual(res.data['functions'], [self.operator_fn.pk])
        self.assertTrue(res.data['must_change_password'])
        self.assertNotIn('password', res.data)

    def test_an_email_already_used_is_refused(self):
        self.create()
        self.assertEqual(self.create(email='new.person@fleet.test').status_code, 400)

    def test_a_weak_first_password_is_refused(self):
        self.assertEqual(self.create(password='123').status_code, 400)

    def test_a_person_can_be_renamed_given_functions_and_deactivated(self):
        pk = self.create().data['id']
        res = self.patch(f'/api/core/users/{pk}/', {'last_name': 'Ng', 'functions': [], 'is_active': False})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual((res.data['last_name'], res.data['functions'], res.data['is_active']), ('Ng', [], False))

    def test_people_are_never_deleted(self):
        pk = self.create().data['id']
        self.assertEqual(self.client.delete(f'/api/core/users/{pk}/').status_code, 405)

    def test_a_manager_who_is_not_an_administrator_cannot_raise_anyone_to_admin(self):
        res = self.create(role='admin')
        self.assertEqual(res.status_code, 400)
        self.assertIn('administrator', res.data['error'])

    def test_nor_change_their_own_functions(self):
        res = self.patch(f'/api/core/users/{self.manager.pk}/', {'functions': [self.operator_fn.pk]})
        self.assertEqual(res.status_code, 400)

    def test_nor_deactivate_themselves(self):
        res = self.patch(f'/api/core/users/{self.manager.pk}/', {'is_active': False})
        self.assertEqual(res.status_code, 400)

    def test_nor_change_an_administrator(self):
        admin, _ = make_user(email='boss@fleet.test', admin=True)
        self.assertEqual(self.patch(f'/api/core/users/{admin.pk}/', {'first_name': 'X'}).status_code, 400)
        self.assertEqual(self.post(f'/api/core/users/{admin.pk}/password/', {'password': 'x-new-pass-123'}).status_code, 400)

    def test_setting_a_password_ends_their_sign_ins_and_they_must_change_it(self):
        person, token = make_user(email='p@fleet.test')
        res = self.post(f'/api/core/users/{person.pk}/password/', {'password': 'reset-pass-456'})
        self.assertEqual(res.status_code, 204)
        person.refresh_from_db()
        self.assertTrue(person.check_password('reset-pass-456') and person.must_change_password)
        self.assertFalse(Token.objects.filter(key=token).exists())


class ForcedPasswordChangeTest(ApiMixin, APITestCase):

    def setUp(self):
        self.user, self.token = make_user(email='fresh@fleet.test', password='given-pass-123', functions=['SITE_ADMIN'])
        self.user.must_change_password = True
        self.user.save()
        self.as_user(self.token)

    def test_until_they_choose_a_password_everything_else_is_refused(self):
        res = self.client.get('/api/site/sites/')
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.data['detail'].code, 'password_change_required')

    def test_they_can_still_see_who_they_are_and_sign_out(self):
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 200)

    def test_choosing_a_password_lets_them_in_without_the_old_one(self):
        res = self.post('/api/auth/change-password/', {'new_password': 'my-own-pass-789'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertFalse(res.data['user']['must_change_password'])
        self.assertEqual(self.client.get('/api/site/sites/').status_code, 200)

    def test_the_new_password_must_differ_and_be_strong(self):
        self.assertEqual(self.post('/api/auth/change-password/', {'new_password': 'given-pass-123'}).status_code, 400)
        self.assertEqual(self.post('/api/auth/change-password/', {'new_password': 'abc'}).status_code, 400)

    def test_once_chosen_a_change_needs_the_current_password(self):
        self.post('/api/auth/change-password/', {'new_password': 'my-own-pass-789'})
        res = self.post('/api/auth/change-password/', {'new_password': 'another-pass-1011'})
        self.assertEqual(res.status_code, 400)
        res = self.post('/api/auth/change-password/', {'current_password': 'my-own-pass-789',
                                                       'new_password': 'another-pass-1011'})
        self.assertEqual(res.status_code, 200)


class FunctionsTest(ApiMixin, APITestCase):

    def setUp(self):
        _, self.admin_token = make_user(email='root@fleet.test', admin=True, functions=['SITE_ADMIN'])
        _, self.manager_token = make_user(email='manager@fleet.test', functions=['SITE_ADMIN'])

    def test_an_administrator_creates_a_function_with_its_apps_and_permissions(self):
        self.as_user(self.admin_token)
        res = self.post('/api/core/functions/', {'code': 'night_lead', 'name': 'Night lead',
                                                 'app_access': ['operator', 'site'], 'capabilities': ['site.sites']})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['code'], res.data['app_access'], res.data['capabilities']),
                         ('NIGHT_LEAD', ['operator', 'site'], ['site.sites']))

    def test_an_unknown_permission_is_refused(self):
        self.as_user(self.admin_token)
        res = self.post('/api/core/functions/', {'code': 'X', 'name': 'X', 'capabilities': ['site.everything']})
        self.assertEqual(res.status_code, 400)

    def test_a_manager_may_rename_a_function_but_not_change_what_it_may_do(self):
        self.as_user(self.manager_token)
        pk = Function.objects.get(code='REQUESTER').pk
        self.assertEqual(self.patch(f'/api/core/functions/{pk}/', {'description': 'Ward staff'}).status_code, 200)
        self.assertEqual(self.patch(f'/api/core/functions/{pk}/', {'capabilities': ['site.sites']}).status_code, 403)
        # Sending the grants unchanged (as a form does) is not a change.
        self.assertEqual(self.patch(f'/api/core/functions/{pk}/', {'app_access': ['operator', 'docs'],
                                                                   'capabilities': ['operator.missions'],
                                                                   'name': 'Requester'}).status_code, 200)

    def test_a_function_cannot_sit_under_itself(self):
        self.as_user(self.admin_token)
        parent = Function.objects.get(code='OPERATOR')
        child = Function.objects.get(code='REQUESTER')
        self.patch(f'/api/core/functions/{child.pk}/', {'parent': parent.pk})
        self.assertEqual(self.patch(f'/api/core/functions/{parent.pk}/', {'parent': child.pk}).status_code, 400)

    def test_the_registry_lists_apps_and_permissions(self):
        self.as_user(self.manager_token)
        data = self.client.get('/api/core/registry/').data
        self.assertIn('site.sites', [c['key'] for c in data['capabilities']])
        self.assertEqual([a['key'] for a in data['apps']], ['operator', 'site', 'people', 'docs'])


class SeedTest(APITestCase):

    def test_seeding_twice_leaves_a_changed_function_alone(self):
        from apps.core.management.commands.seed_core import seed_functions
        self.assertEqual(len(seed_functions()), 5)
        Function.objects.filter(code='OPERATOR').update(name='Fleet controller')
        self.assertEqual(seed_functions(), [])
        self.assertEqual(Function.objects.get(code='OPERATOR').name, 'Fleet controller')
        self.assertFalse(User.objects.exists())
