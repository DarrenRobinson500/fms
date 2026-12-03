"""The health page and the first administrator."""
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.core.models import StaffProfile, User


class HealthTest(TestCase):

    def test_health_is_up_without_signing_in_and_shows_the_latest_migration_per_app(self):
        res = self.client.get('/health/')
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body['status'], 'ok')
        self.assertEqual(body['migrations']['core'], '0001_initial')

    def test_full_health_lists_no_unapplied_migrations_on_a_migrated_database(self):
        self.assertEqual(self.client.get('/health/?full=1').json()['unapplied'], [])


def _env(**values):
    """Stands in for decouple.config, reading only the given values."""
    return lambda name, default='', **kw: values.get(name, default)


class SeedCoreTest(TestCase):

    def run_seed(self, **env):
        out = StringIO()
        with mock.patch('apps.core.management.commands.seed_core.config', _env(**env)):
            call_command('seed_core', stdout=out)
        return out.getvalue()

    def test_creates_the_administrator_from_the_environment(self):
        self.run_seed(ADMIN_EMAIL='Admin@Fleet.Test', ADMIN_PASSWORD='a-good-pass-1')
        user = User.objects.get(email='admin@fleet.test')
        self.assertTrue(user.check_password('a-good-pass-1'))
        self.assertTrue(user.is_superuser)
        self.assertEqual(user.staff_profile.role, StaffProfile.Role.ADMIN)

    def test_running_it_again_leaves_the_account_alone(self):
        self.run_seed(ADMIN_EMAIL='admin@fleet.test', ADMIN_PASSWORD='first-pass-1')
        out = self.run_seed(ADMIN_EMAIL='admin@fleet.test', ADMIN_PASSWORD='second-pass-2')
        self.assertIn('already exists', out)
        self.assertTrue(User.objects.get(email='admin@fleet.test').check_password('first-pass-1'))

    def test_refuses_without_an_email_and_password(self):
        with self.assertRaises(CommandError):
            self.run_seed(ADMIN_EMAIL='admin@fleet.test')
