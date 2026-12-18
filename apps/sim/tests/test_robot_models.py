"""One set of robot models (CONVENTIONS 159): each is a versioned document whose latest published version is the
FMS's RobotModel; real robots and scenarios use the same one, and a run reads it, never writing it."""
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.robot.models import RobotModel
from apps.sim import scenario_services as services
from apps.sim.models import ScenarioVersion, SimScenario
from apps.sim.robot_models import key_of, set_charge_levels, spec_of, spec_text, with_charge, write_row
from apps.sim.scenario import load
from apps.sim.setup import prepare
from apps.sim.sync import sync

Kind = SimScenario.Kind
LEVELS = {'opportunistic_pct': 70, 'must_pct': 30, 'critical_pct': 10, 'reserve_pct': 20}
TEXT = """name: Ward tug          # as the FMS shows it
footprint_length_m: 1.0
footprint_width_m: 0.6
max_speed_mps: 1.2
min_run_width_m: 0.9
accel_mps2: 0.7
max_step_m: 0.02
charge: {opportunistic_pct: 60, must_pct: 25, critical_pct: 15, reserve_pct: 15}
"""


def versions(record):
    return [(v.number, v.status) for v in record.versions.order_by('number')]


class RobotModelDocumentTest(ApiMixin, APITestCase):

    def setUp(self):
        self.user, token = make_user(functions=['SITE_ADMIN'])
        self.as_user(token)

    def made(self, key='ward_tug', text=TEXT):
        record = services.create(self.user, key, kind=Kind.ROBOT_MODEL, text=text)
        return SimScenario.objects.get(pk=record.pk)

    def test_publishing_writes_the_model_and_starts_an_identical_draft(self):
        record = self.made()
        self.assertFalse(RobotModel.objects.filter(key='ward_tug').exists(), 'a draft is not yet a model')
        version = services.publish(self.user, record, reason='first')
        row = RobotModel.objects.get(key='ward_tug')
        self.assertEqual((row.name, row.accel_mps2, row.max_step_m, row.max_speed_mps), ('Ward tug', 0.7, 0.02, 1.2))
        self.assertEqual(versions(record), [(1, 'published'), (2, 'draft')])
        self.assertEqual(services.draft_of(record).yaml, version.yaml)
        self.assertEqual(version.published_by, self.user)
        self.assertTrue(AuditLog.objects.filter(object_type='robot.robotmodel', action='create').exists())
        services.save_draft(self.user, record, TEXT.replace('max_speed_mps: 1.2', 'max_speed_mps: 0.8'))
        row.refresh_from_db()
        self.assertEqual(row.max_speed_mps, 1.2, 'a draft never changes the model robots use')
        services.publish(self.user, record)
        row.refresh_from_db()
        self.assertEqual(row.max_speed_mps, 0.8)
        self.assertEqual(versions(record), [(1, 'published'), (2, 'published'), (3, 'draft')])

    def test_a_published_version_never_changes(self):
        record = self.made()
        version = services.publish(self.user, record)
        version.yaml = 'name: Other'
        with self.assertRaises(Exception):
            version.save()

    def test_charge_levels_are_a_quick_change_published_as_a_version_of_their_own(self):
        record = self.made()
        services.publish(self.user, record)
        services.save_draft(self.user, record, TEXT.replace('max_speed_mps: 1.2', 'max_speed_mps: 0.8'))
        res = self.post('/api/sim/robot-models/ward_tug/charge/', {'charge': LEVELS, 'reason': 'longer days'})
        self.assertEqual(res.status_code, 200, res.data)
        row = RobotModel.objects.get(key='ward_tug')
        self.assertEqual((row.charge_opportunistic_pct, row.charge_must_pct, row.max_speed_mps), (70, 30, 1.2))
        published = record.versions.get(number=2)
        self.assertEqual((published.status, published.reason), ('published', 'longer days'))
        draft = services.draft_of(record)
        self.assertIn('max_speed_mps: 0.8', draft.yaml, 'the draft keeps its other changes')
        self.assertIn('opportunistic_pct: 70', draft.yaml, 'and has the new levels')
        bad = self.post('/api/sim/robot-models/ward_tug/charge/', {'charge': {**LEVELS, 'must_pct': 80}})
        self.assertEqual(bad.status_code, 400)

    def test_the_charge_line_is_replaced_in_either_form(self):
        block = 'name: X\ncharge:\n  opportunistic_pct: 60\n  must_pct: 25\nbattery: {capacity_wh: 1}\n'
        self.assertEqual(with_charge(block, LEVELS), 'name: X\ncharge: {opportunistic_pct: 70, must_pct: 30, '
                                                     'critical_pct: 10, reserve_pct: 20}\nbattery: {capacity_wh: 1}\n')
        self.assertIn('charge: {opportunistic_pct: 70', with_charge('name: X\n', LEVELS))

    def test_the_library_is_read_only_but_its_models_are_in_the_list(self):
        problems = sync()
        self.assertFalse([p for p in problems if 'robot_models' in p], problems)
        tug = RobotModel.objects.get(key='tug')
        self.assertEqual(tug.name, 'Sim tug')
        self.assertEqual(self.post('/api/sim/robot-models/tug/charge/', {'charge': LEVELS}).status_code, 400)

    def test_a_model_written_from_its_row_reads_back_the_same(self):
        row = RobotModel.objects.create(name='AMR prototype (sim)', footprint_length_m=0.5, footprint_width_m=0.4,
                                        max_speed_mps=0.5, min_run_width_m=0.6, capabilities=['transport', 'uv_surface'],
                                        max_slope_deg=4, charge_must_pct=30, charge_opportunistic_pct=65)
        self.assertEqual(row.key, key_of(row.name))
        self.assertEqual(row.key, 'amr_prototype_sim')
        spec = spec_of(spec_text(row))
        before = {f.name: getattr(row, f.name) for f in RobotModel._meta.fields}
        write_row(row.key, spec_text(row))
        row.refresh_from_db()
        self.assertEqual({f.name: getattr(row, f.name) for f in RobotModel._meta.fields}, before)
        self.assertEqual(spec.capabilities, ['transport', 'uv_surface'])

    def test_robot_models_change_with_site_robot_models_not_site_simulations(self):
        _, token = make_user(functions=['OPERATOR'])
        self.as_user(token)
        self.assertEqual(self.post('/api/sim/robot-models/', {'name': 'quick_tug'}).status_code, 403)
        self.assertEqual(self.client.get('/api/sim/robot-models/').status_code, 200)

    def test_the_new_model_row_starts_a_draft_from_the_text_given(self):
        res = self.post('/api/sim/robot-models/', {'name': 'ward_tug', 'yaml': TEXT})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(services.draft_of(SimScenario.objects.get(name='ward_tug')).yaml, TEXT)

    def test_every_published_model_downloads_as_one_file(self):
        services.publish(self.user, self.made())
        self.made('draft_only')
        text = self.client.get('/api/sim/robot-models/download-all/').content.decode()
        self.assertIn('ward_tug:\n  name: Ward tug', text)
        self.assertIn('\ntug:\n', text)
        self.assertNotIn('draft_only', text)


class RunsUseThePublishedModelTest(ApiMixin, APITestCase):

    def setUp(self):
        self.user, _ = make_user(functions=['SITE_ADMIN'])
        sync()

    def test_a_draft_scenario_runs_on_the_published_model_and_says_an_unpublished_one_must_be_published(self):
        model = services.create(self.user, 'tug_1200wh_copy', copy_from=SimScenario.objects.get(name='tug_1200wh'),
                                kind=Kind.ROBOT_MODEL)
        smoke = load('smoke_two_robots')[1].replace('model: tug_1200wh', 'model: tug_1200wh_copy')
        found = services.check(smoke)
        self.assertIn('tug_1200wh_copy is only a draft: publish it first', found['errors'][0]['message'])
        services.publish(self.user, SimScenario.objects.get(pk=model.pk))
        draft = services.draft_of(model)
        services.save_draft(self.user, model, draft.yaml.replace('max_speed_mps: 1.2', 'max_speed_mps: 0.3'))
        self.assertEqual(services.check(smoke)['errors'], [])
        scenario = services.compose(services.create(self.user, 'smoke_copy', text=smoke))[0]
        self.assertNotEqual(scenario.robot_models[0].max_speed_mps, 0.3, 'the draft of a model is never run')
        before = RobotModel.objects.get(key='tug_1200wh_copy').updated_at
        prepare(scenario)
        self.assertEqual(RobotModel.objects.get(key='tug_1200wh_copy').updated_at, before, 'nor is the model written')
        self.assertFalse(ScenarioVersion.objects.filter(scenario__name='smoke_copy', status='published').exists())


class MigrationTest(ApiMixin, APITestCase):
    """sim 0010: a model made on the old Robot models page becomes a document, version 1 made from its row."""

    def test_a_model_with_no_document_gets_one_published_with_a_draft(self):
        from importlib import import_module

        from django.apps import apps
        bring_in = import_module('apps.sim.migrations.0010_one_set_of_robot_models').bring_in
        row = RobotModel.objects.create(name='Wide tug 112825', footprint_length_m=1.2, footprint_width_m=0.8,
                                        max_speed_mps=1, min_run_width_m=1.1, capabilities=['transport'],
                                        compartments=2, charge_must_pct=30)
        bring_in(apps, None)
        record = SimScenario.objects.get(kind=Kind.ROBOT_MODEL, name='wide_tug_112825')
        self.assertEqual((record.source, record.description), ('site', 'Wide tug 112825'))
        self.assertEqual(versions(record), [(1, 'published'), (2, 'draft')])
        spec = spec_of(record.yaml)
        self.assertEqual((spec.name, spec.compartments, spec.charge.must_pct), ('Wide tug 112825', 2, 30))
        before = {f.name: getattr(row, f.name) for f in RobotModel._meta.fields}
        write_row(row.key, record.yaml)   # its document and its row agree
        row.refresh_from_db()
        self.assertEqual({f.name: getattr(row, f.name) for f in RobotModel._meta.fields}, before)
        bring_in(apps, None)   # and a second time changes nothing
        self.assertEqual(versions(record), [(1, 'published'), (2, 'draft')])
