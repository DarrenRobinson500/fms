"""The health page and the first administrator."""
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from apps.core.models import Function, StaffProfile, User


class HealthTest(TestCase):

    def test_health_is_up_without_signing_in_and_shows_the_latest_migration_per_app(self):
        res = self.client.get('/health/')
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body['status'], 'ok')
        # Each FMS app's newest migration, as the code has it (so this needs no change as migrations are added).
        from django.db import connection
        from django.db.migrations.loader import MigrationLoader
        leaves = dict(MigrationLoader(connection).graph.leaf_nodes())
        for app in ('core', 'site', 'robot', 'map'):
            self.assertEqual(body['migrations'][app], leaves[app])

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

    def test_without_an_email_and_password_it_seeds_only_the_functions(self):
        out = self.run_seed(ADMIN_EMAIL='admin@fleet.test')
        self.assertIn('no administrator created', out)
        self.assertFalse(User.objects.exists())
        self.assertEqual(Function.objects.count(), 5)

    def test_the_administrator_is_a_site_admin(self):
        self.run_seed(ADMIN_EMAIL='admin@fleet.test', ADMIN_PASSWORD='a-good-pass-1')
        codes = list(User.objects.get().staff_profile.functions.values_list('code', flat=True))
        self.assertEqual(codes, ['SITE_ADMIN'])


class FramingTest(TestCase):
    """The operator app may be framed by this site's own pages (Site setup's Simulation, Run); the others may not."""

    def test_operator_framed_by_this_site_only(self):
        import tempfile
        from pathlib import Path

        from django.test import override_settings
        with tempfile.TemporaryDirectory() as root:
            for app in ('operator', 'site'):
                (Path(root) / app).mkdir()
                (Path(root) / app / 'index.html').write_text('<html></html>')
            with override_settings(STATIC_ROOT=root):
                operator = self.client.get('/operator/map')
                site = self.client.get('/site/simulation/run')
                operator.close()
                site.close()
        self.assertEqual(operator['X-Frame-Options'], 'SAMEORIGIN')
        self.assertEqual(site['X-Frame-Options'], 'DENY')
