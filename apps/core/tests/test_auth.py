"""Signing in and out, and who is signed in."""
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from apps.core.models import StaffProfile, User
from apps.core.tests.helpers import make_user


class LoginTest(APITestCase):

    def setUp(self):
        self.user, _ = make_user(email='operator@fleet.test', password='right-pass-123', first_name='Olive')

    def login(self, email='operator@fleet.test', password='right-pass-123'):
        return self.client.post('/api/auth/login/', {'email': email, 'password': password}, format='json')

    def test_the_right_password_gives_a_token_and_who_is_signed_in(self):
        res = self.login()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['token'], Token.objects.get(user=self.user).key)
        self.assertEqual(res.data['user']['email'], 'operator@fleet.test')
        self.assertEqual(res.data['user']['display_name'], 'Olive')
        self.assertEqual(res.data['user']['role'], 'staff')

    def test_the_email_is_matched_whatever_its_case(self):
        self.assertEqual(self.login(email='Operator@Fleet.TEST').status_code, 200)

    def test_a_wrong_password_is_refused_without_saying_which_part_was_wrong(self):
        res = self.login(password='wrong')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.data['non_field_errors'], ['Invalid credentials.'])

    def test_an_unknown_email_is_refused_the_same_way(self):
        res = self.login(email='nobody@fleet.test')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.data['non_field_errors'], ['Invalid credentials.'])

    def test_an_inactive_account_cannot_sign_in(self):
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.login().status_code, 400)

    def test_a_stale_token_does_not_stop_someone_signing_in(self):
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(self.login().status_code, 200)

    def test_signing_in_twice_gives_the_same_token(self):
        self.assertEqual(self.login().data['token'], self.login().data['token'])


class MeAndLogoutTest(APITestCase):

    def setUp(self):
        self.user, self.token = make_user(email='me@fleet.test')

    def test_me_says_who_the_token_belongs_to(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')
        res = self.client.get('/api/auth/me/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['email'], 'me@fleet.test')

    def test_me_without_a_token_is_401_so_the_front_end_signs_in_again(self):
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)

    def test_logout_ends_the_token(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')
        self.assertEqual(self.client.post('/api/auth/logout/').status_code, 204)
        self.assertFalse(Token.objects.filter(key=self.token).exists())
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)


class UserModelTest(APITestCase):

    def test_a_new_user_gets_a_staff_profile_at_staff_level(self):
        user = User.objects.create_user(email='New@Fleet.Test', password='x')
        self.assertEqual(user.email, 'new@fleet.test')
        self.assertEqual(user.staff_profile.role, StaffProfile.Role.STAFF)
        self.assertFalse(user.is_staff)

    def test_a_superuser_is_an_admin(self):
        user = User.objects.create_superuser(email='root@fleet.test', password='x')
        self.assertTrue(user.is_superuser and user.is_staff)
        self.assertEqual(user.staff_profile.role, StaffProfile.Role.ADMIN)
