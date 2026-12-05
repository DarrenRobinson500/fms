"""The nightly export: a day's files with their manifest, and loading them into Snowflake when configured."""
import csv
import gzip
import hashlib
import json
import tempfile
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings

from apps.mission.models import Mission, Status, StatusLog
from apps.robot.models import RobotEvent
from apps.telemetry import snowflake
from apps.telemetry.export import TABLES, export_day
from apps.telemetry.kpis import store
from apps.telemetry.models import Export, KpiDaily
from apps.telemetry.tasks import export_nightly, kpis_nightly

from .helpers import DAY, World, at


class FakeCursor:

    def __init__(self, fail_on=None):
        self.sql = []
        self.fail_on = fail_on

    def execute(self, sql, params=None):
        self.sql.append((sql, params))
        if self.fail_on and sql.startswith(self.fail_on):
            raise RuntimeError('Snowflake said no')


class FakeConnection:

    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


class ExportTest(TestCase):

    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        override = override_settings(MEDIA_ROOT=self.media.name, SNOWFLAKE_ACCOUNT='', SNOWFLAKE_USER='')
        override.enable()
        self.addCleanup(override.disable)
        w = self.w = World()
        robot = w.robot('T1')
        m = Mission.objects.create(kind=Mission.Kind.TRANSPORT, floor=w.floor, requested_at=at(9), robot=robot)
        StatusLog.objects.create(mission=m, to_status=Status.REQUESTED, at=at(9))
        StatusLog.objects.create(mission=m, to_status=Status.DELIVERED, at=at(23, 59))
        StatusLog.objects.create(mission=m, to_status=Status.CLOSED, at=at(0, 1, day=DAY.replace(day=3)))   # the next day
        w.state(robot, at(9), w.version, x=1.5)
        store(w.floor, DAY)

    def read(self, export, table):
        path = Path(self.media.name) / export.folder / f'{table}.csv.gz'
        with gzip.open(path, 'rt', encoding='utf-8', newline='') as handle:
            return list(csv.DictReader(handle))

    def test_a_day_of_files_with_a_manifest(self):
        export = export_day(DAY)
        self.assertEqual(export.status, Export.Status.EXPORTED)
        self.assertEqual({f['table'] for f in export.files}, {t for t, _, _ in TABLES})
        logs = self.read(export, 'mission_status_log')
        self.assertEqual([r['to_status'] for r in logs], ['requested', 'delivered'])
        self.assertEqual(logs[0]['export_date'], DAY.isoformat())
        self.assertTrue(logs[0]['at'].endswith('+00:00'))
        event = self.read(export, 'robot_event')[0]
        self.assertEqual(json.loads(event['payload'])['x'], 1.5)
        kpis = self.read(export, 'telemetry_kpi_daily')
        self.assertEqual(len(kpis), KpiDaily.objects.filter(date=DAY).count())
        self.assertGreater(len(kpis), 20)
        manifest = json.loads((Path(self.media.name) / export.folder / 'manifest.json').read_text())
        for f in manifest['files']:
            data = (Path(self.media.name) / export.folder / f['file']).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), f['sha256'])
        self.assertEqual({f['table']: f['rows'] for f in manifest['files']}['mission_status_log'], 2)

    def test_snowflake_loads_each_table_replacing_the_day(self):
        cursor = FakeCursor()
        with override_settings(SNOWFLAKE_ACCOUNT='acme-fms', SNOWFLAKE_USER='loader'), \
                mock.patch.object(snowflake, 'connect', return_value=FakeConnection(cursor)), \
                mock.patch.object(FakeConnection, 'close', create=True):
            export = export_day(DAY)
        self.assertEqual(export.status, Export.Status.LOADED)
        sql = [s for s, _ in cursor.sql]
        self.assertEqual(sql[0], 'CREATE STAGE IF NOT EXISTS fms_export')
        create = next(s for s in sql if s.startswith('CREATE TABLE IF NOT EXISTS robot_event'))
        self.assertIn('payload VARIANT', create)
        self.assertIn('at TIMESTAMP_TZ', create)
        self.assertIn(('DELETE FROM robot_event WHERE export_date = %s', (DAY.isoformat(),)), cursor.sql)
        copy = next(s for s in sql if s.startswith('COPY INTO robot_event'))
        self.assertIn('PARSE_JSON(', copy)
        self.assertEqual(sum(1 for s in sql if s.startswith('COPY INTO')), len(TABLES))

    def test_a_failure_is_kept_on_the_export(self):
        cursor = FakeCursor(fail_on='COPY INTO')
        with override_settings(SNOWFLAKE_ACCOUNT='acme-fms', SNOWFLAKE_USER='loader'), \
                mock.patch.object(snowflake, 'connect', return_value=FakeConnection(cursor)), \
                mock.patch.object(FakeConnection, 'close', create=True):
            with self.assertRaises(RuntimeError):
                export_day(DAY)
        export = Export.objects.get()
        self.assertEqual(export.status, Export.Status.FAILED)
        self.assertIn('Snowflake said no', export.error)
        self.assertEqual(cursor.sql[-1], ('ROLLBACK', None))
        self.assertIsNotNone(export.finished_at)

    def test_the_nightly_jobs(self):
        with mock.patch('apps.telemetry.tasks.timezone.now', return_value=at(0, 15, day=DAY.replace(day=3))):
            done = kpis_nightly()
            self.assertIn({'floor': self.w.floor.pk, 'date': DAY.isoformat()}, done)
            result = export_nightly()
        self.assertEqual((result['date'], result['status']), (DAY.isoformat(), 'exported'))
