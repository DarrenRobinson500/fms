"""Scenarios, floors and robot models (apps.sim.scenario, apps.sim.scenario_services): a scenario names its
floor and robot models, each defined in its own file; problems come with their lines as you type; a draft is
kept as typed and published versions never change; a run stores the whole world it ran; the library is left
read-only; and the simulator is kept off real sites and real robots' models. Versions: a draft can be edited
and used, a published version never changes and runs the world it was published with."""
from unittest import mock

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.robot.models import Robot, RobotModel
from apps.sim import scenario_services as services
from apps.sim.models import ScenarioVersion, SimRun, SimScenario, VersionChange
from apps.sim.scenario import diagnose, diagnose_part, library_part, load, parse, parse_world
from apps.map import services as map_services
from apps.map.models import MapVersion
from apps.sim import floors
from apps.sim.setup import SetupRefused, prepare
from apps.sim.sync import sync
from apps.site.models import Floor, Site, Station

SMOKE = load('smoke_two_robots')[1]
FLOOR = library_part('floor', 'small_loop')
TUG = library_part('robot_model', 'tug_1200wh')
Kind = SimScenario.Kind


def ward_b_draft():
    """Hospital / Ward B: a floor of the Sites page with a draft map (the small_loop layout) and nothing published
    yet, as a floor is before it goes live."""
    from apps.map import graph as route_graph
    from apps.sim.setup import _graph_document, render_grid
    spec = diagnose_part('floor', FLOOR)[0]
    floor = Floor.objects.create(site=Site.objects.create(name='Hospital'), name='Ward B', level=0)
    for st in spec.stations:
        x, y = spec.nodes[st.node]
        Station.objects.create(floor=floor, name=st.name, kind=st.kind, x_m=x, y_m=y)
    yaml_text, pgm = render_grid(spec)
    draft = map_services.create_from_grid(None, floor, yaml_text, pgm, reason='first scan')
    route_graph.replace(draft, _graph_document(spec, 1.2))
    return floor


def change_draft(floor, extra_node):
    """The floor's draft (a new one from its published map, if it has none changed) with one more node."""
    from apps.map import graph as route_graph
    draft = floors.draft_version(floor)
    if draft is None:
        draft = map_services.new_draft(None, floors.published_version(floor), reason='more')
    doc = route_graph.export(draft)
    doc['nodes'].append({'key': extra_node, 'x_m': 5.0, 'y_m': 5.0, 'kind': 'waypoint', 'station': None})
    route_graph.replace(draft, doc)
    return draft


def current(record):
    """What the record says now: its draft, else what is published."""
    return services.text_of(record)


def line(text, needle):
    return next(i for i, l in enumerate(text.splitlines(), 1) if needle in l)


class FormatTest(SimpleTestCase):
    """A scenario names its parts; they are defined in their own files."""

    def test_a_scenario_names_its_floor_and_models(self):
        self.assertIn('floor: small_loop', SMOKE)
        self.assertNotIn('robot_models', SMOKE, 'the robots name their models: no list of them as well')
        scenario = parse(SMOKE)
        self.assertEqual((scenario.floor.name, [m.name for m in scenario.robot_models]), ('Ground', ['Sim tug 1.2 kWh']))
        self.assertEqual({r.model for r in scenario.robot_list()}, {'Sim tug 1.2 kWh'}, 'robots name the model by key')

    def test_a_scenario_may_not_define_a_floor_or_model(self):
        text = SMOKE.replace('floor: small_loop', 'floor:\n' + ''.join(f'  {l}\n' for l in FLOOR.splitlines()))
        _, problems = diagnose(text)
        self.assertIn('names a floor of the Sites page', problems[0]['message'])
        self.assertEqual(problems[0]['line'], line(text, 'floor:'))
        text = SMOKE.replace('model: tug_1200wh, node: A', 'model: {name: Tug}, node: A')
        self.assertEqual(diagnose(text)[1][0]['line'], line(text, 'name: Tug'))

    def test_an_old_list_of_robot_models_still_reads(self):
        # Versions published before 2026-12-05 listed robot_models as well; they never change, so they still read.
        old = SMOKE.replace('floor: small_loop', 'floor: small_loop\nrobot_models: [tug_1200wh, tug]')
        scenario, problems = diagnose(old)
        self.assertEqual(problems, [])
        self.assertEqual([m.name for m in scenario.robot_models], ['Sim tug 1.2 kWh'], "the robots' models only")

    def test_every_library_part_loads_and_model_names_differ(self):
        from apps.sim.scenario import available
        names = []
        for kind in ('floor', 'robot_model'):
            for key, text, _ in available(kind):
                spec, problems = diagnose_part(kind, text)
                self.assertEqual(problems, [], key)
                names.append(spec.name) if kind == 'robot_model' else None
        self.assertEqual(len(names), len(set(names)))

    def test_a_run_s_world_reads_back(self):
        from apps.sim.scenario import world_text
        scenario = parse(SMOKE)
        self.assertEqual(parse_world(world_text(scenario)), scenario)


class DiagnoseTest(SimpleTestCase):

    def test_a_good_scenario_has_no_problems(self):
        scenario, problems = diagnose(SMOKE)
        self.assertEqual((scenario.name, problems), ('smoke_two_robots', []))

    def test_broken_yaml_points_at_its_line(self):
        text = SMOKE.replace('floor: small_loop', 'floor: [small_loop')
        scenario, problems = diagnose(text)
        self.assertIsNone(scenario)
        self.assertIn('Not valid YAML', problems[0]['message'])

    def test_a_wrong_value_points_at_its_field(self):
        text = SMOKE.replace('\nduration_min: 2\n', '\nduration_min: -1\n')
        _, problems = diagnose(text)
        self.assertEqual([(p['message'], p['line']) for p in problems],
                         [('duration_min: Input should be greater than 0', line(text, 'duration_min'))])

    def test_a_scenario_written_in_seconds_still_reads(self):
        # Versions published before duration_min, and runs' worlds, say duration_s.
        scenario, problems = diagnose(SMOKE.replace('\nduration_min: 2\n', '\nduration_s: 150\n'))
        self.assertEqual(problems, [])
        self.assertEqual((scenario.duration_min, scenario.duration_s), (2.5, 150))

    def test_a_part_that_is_not_there_points_at_its_name(self):
        text = SMOKE.replace('floor: small_loop', 'floor: big_loop')
        self.assertEqual([(p['message'], p['line']) for p in diagnose(text)[1]],
                         [('There is no floor big_loop.', line(text, 'floor: big_loop'))])
        text = SMOKE.replace('{serial: SIM02, model: tug_1200wh', '{serial: SIM02, model: hover')
        self.assertEqual([(p['message'], p['line']) for p in diagnose(text)[1]],
                         [('There is no robot model hover.', line(text, 'SIM02'))])

    def test_robots_of_different_models_bring_each_model(self):
        text = SMOKE.replace('{serial: SIM02, model: tug_1200wh', '{serial: SIM02, model: tug')
        scenario, problems = diagnose(text)
        self.assertEqual(problems, [])
        self.assertEqual([m.name for m in scenario.robot_models], ['Sim tug 1.2 kWh', 'Sim tug'])

    def test_a_reference_into_the_floor_that_does_not_hold_points_at_its_entry_and_still_draws(self):
        text = SMOKE.replace('{serial: SIM02, model: tug_1200wh, node: B', '{serial: SIM02, model: tug_1200wh, node: Q')
        scenario, problems = diagnose(text)
        self.assertIsNotNone(scenario, 'its parts are found: the editor can still draw it')
        self.assertEqual([(p['message'], p['line']) for p in problems],
                         [('Robot SIM02 starts at node Q, which is not in nodes.', line(text, 'SIM02'))])

    def test_a_floor_s_own_problems_point_at_their_lines(self):
        text = FLOOR.replace('{name: Ward 3, node: D', '{name: Ward 3, node: Q')
        spec, problems = diagnose_part('floor', text)
        self.assertEqual(spec.name, 'Ground')
        self.assertEqual([(p['message'], p['line']) for p in problems],
                         [('Station Ward 3 is at node Q, which is not in nodes.', line(text, 'Ward 3'))])
        text = TUG.replace('max_speed_mps: 1.2', 'max_speed_mps: 0')
        self.assertEqual([(p['message'], p['line']) for p in diagnose_part('robot_model', text)[1]],
                         [('max_speed_mps: Input should be greater than 0', line(text, 'max_speed_mps'))])


class ScenarioServicesTest(TestCase):

    def setUp(self):
        sync()
        self.user, _ = make_user(functions=['SITE_ADMIN'])

    def test_new_ones_start_as_working_examples(self):
        s = services.create(self.user, 'my_layout')
        self.assertEqual((s.kind, s.source, s.runnable), ('scenario', 'site', True), 'a draft can be run')
        self.assertEqual([(v.number, v.status) for v in s.versions.all()], [(1, 'draft')])
        found = services.check(current(s), 'my_layout')
        self.assertEqual((found['errors'], found['warnings']), ([], []))
        self.assertEqual((found['preview']['workload']['missions'], len(found['preview']['robots'])), (60, 2))
        model = services.create(self.user, 'big_tug', kind=Kind.ROBOT_MODEL)
        found = services.check(current(model), 'big_tug', Kind.ROBOT_MODEL)
        self.assertEqual((found['errors'], found['preview']['model']['name']), ([], 'Sim big tug'))

    def test_a_copy_gets_its_own_name_and_site_and_a_model_its_own_name(self):
        s = services.create(self.user, 'crossing_wider', copy_from=services.find(Kind.SCENARIO, 'crossing_paths'))
        self.assertIn('name: crossing_wider', current(s))
        self.assertIn('site: Sim crossing_wider', current(s))
        self.assertEqual(services.check(current(s), s.name)['errors'], [])
        m = services.create(self.user, 'tug_fast', copy_from=services.find(Kind.ROBOT_MODEL, 'tug'), kind=Kind.ROBOT_MODEL)
        self.assertIn('name: Sim tug fast', current(m))
        self.assertEqual(services.check(current(m), m.name, Kind.ROBOT_MODEL)['errors'], [])

    def test_two_robot_models_may_not_share_a_name(self):
        m = services.create(self.user, 'tug_again', copy_from=services.find(Kind.ROBOT_MODEL, 'tug'), kind=Kind.ROBOT_MODEL)
        text = current(m).replace('name: Sim tug again', 'name: Sim tug')
        errors = services.check(text, m.name, Kind.ROBOT_MODEL)['errors']
        self.assertEqual(errors, [{'message': 'The robot model tug is already called Sim tug: give this one a name of '
                                              'its own.', 'line': line(text, 'name: Sim tug')}])

    def test_names_are_checked(self):
        for bad in ('', 'Has Space', 'with-dash', 'check', 'crossing_paths'):
            with self.assertRaises(services.ScenarioRefused, msg=bad):
                services.create(self.user, bad)
        services.create(self.user, 'small_loop')   # a scenario may share a library floor's key

    def test_publishing_makes_a_version_that_runs_and_never_changes(self):
        s = services.create(self.user, 'my_layout')
        services.save_draft(self.user, s, current(s).replace('every_s: 60', 'every_s: 90'))
        v1 = services.publish(self.user, s, reason='first')
        s.refresh_from_db()
        self.assertEqual((v1.number, v1.status, s.yaml, s.sha256, s.runnable), (1, 'published', v1.yaml, v1.sha256, True))
        self.assertIsNone(services.draft_of(s), 'publishing used the draft up')
        v2 = services.publish(self.user, s, current(s).replace('every_s: 90', 'every_s: 120'))
        self.assertEqual(v2.number, 2)
        v1.reason = 'changed'
        with self.assertRaises(VersionChange):
            v1.save()
        with self.assertRaises(VersionChange):
            v1.delete()
        self.assertEqual(AuditLog.objects.filter(object_type='sim.simscenario', action='publish').count(), 2)

    def test_typing_into_a_published_version_starts_the_next_draft_and_there_is_only_one(self):
        s = services.create(self.user, 'my_layout')
        services.publish(self.user, s)
        first = services.save_draft(self.user, s, current(s) + '# one\n')
        again = services.save_draft(self.user, s, current(s) + '# two\n', base=first.sha256)
        self.assertEqual((first.pk, again.number, again.status), (again.pk, 2, 'draft'))
        self.assertEqual(s.versions.filter(status='draft').count(), 1)
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            ScenarioVersion.objects.create(scenario=s, number=3, yaml='x', sha256='x')

    def test_a_save_over_someone_else_s_is_refused(self):
        s = services.create(self.user, 'my_layout')
        other, _ = make_user(functions=['SITE_ADMIN'])
        loaded = services.draft_of(s).sha256
        services.save_draft(other, s, current(s) + '# theirs\n', base=loaded)
        with self.assertRaises(services.DraftConflict):
            services.save_draft(self.user, s, current(s) + '# mine\n', base=loaded)
        self.assertIn('# theirs', current(s))

    def test_a_draft_can_be_discarded_and_its_number_used_again(self):
        s = services.create(self.user, 'my_layout')
        services.publish(self.user, s)
        services.save_draft(self.user, s, current(s) + '# try\n')
        services.discard_draft(self.user, s, 'did not work')
        self.assertIsNone(services.draft_of(s))
        self.assertNotIn('# try', current(s), 'back to what is published')
        self.assertEqual(services.save_draft(self.user, s, current(s)).number, 2)
        self.assertEqual(AuditLog.objects.filter(action='discard_draft').count(), 1)
        with self.assertRaises(services.ScenarioRefused):
            services.discard_draft(self.user, services.find(Kind.SCENARIO, 'crossing_paths'))

    def test_the_database_refuses_to_change_a_published_version(self):
        from django.db import DatabaseError, connection, transaction
        s = services.create(self.user, 'my_layout')
        v1 = services.publish(self.user, s)
        for sql in ('UPDATE sim_scenario_version SET yaml = %s WHERE id = %s', 'DELETE FROM sim_scenario_version WHERE id = %s'):
            with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql, ['changed', v1.pk] if 'UPDATE' in sql else [v1.pk])
        draft = services.save_draft(self.user, s, current(s) + '# drafts may change\n')
        ScenarioVersion.objects.filter(pk=draft.pk).update(yaml='changed')

    def test_something_with_problems_is_not_published(self):
        s = services.create(self.user, 'my_layout')
        broken = current(s).replace('floor: small_loop', 'floor: nowhere')
        with self.assertRaises(services.ScenarioRefused) as caught:
            services.publish(self.user, s, broken)
        self.assertEqual(caught.exception.problems[0]['line'], line(broken, 'floor: nowhere'))
        self.assertFalse(ScenarioVersion.objects.filter(status='published').exists())
        renamed = current(s).replace('name: my_layout', 'name: other', 1)
        self.assertIn('The name must stay my_layout', services.check(renamed, 'my_layout')['errors'][0]['message'])

    def ward_b_day(self):
        """A floor of the Sites page not live yet (Hospital / Ward B: a draft map, nothing published) and a draft
        scenario on it."""
        floor = ward_b_draft()
        s = services.create(self.user, 'ward_b_day', floor='Hospital / Ward B')
        return floor, s

    def test_a_draft_scenario_runs_on_the_draft_map_of_its_floor(self):
        """CONVENTIONS 160: a floor is tried before it goes live."""
        floor, s = self.ward_b_day()
        self.assertIn('floor: Hospital / Ward B', current(s))
        self.assertIn('nodes: [A, B]', current(s), "started on the floor's own nodes")
        found = services.check(current(s), s.name)
        self.assertEqual(found['errors'], [])
        self.assertIn('Runs on the draft map of Hospital / Ward B', found['warnings'][0]['message'])
        self.assertEqual(found['warnings'][0]['line'], line(current(s), 'floor: Hospital / Ward B'))
        change_draft(floor, extra_node='E')
        scenario, _, parts = services.compose(s)
        self.assertIn('E', scenario.floor.nodes)
        self.assertEqual((parts['floor']['draft'], services.on_draft(parts), scenario.floor.name), (True, True, 'Ward B'))

    def test_a_scenario_is_published_only_on_a_published_map(self):
        floor, s = self.ward_b_day()
        with self.assertRaises(services.ScenarioRefused) as caught:
            services.publish(self.user, s)
        self.assertEqual(caught.exception.problems, [{
            'message': 'Hospital / Ward B has no published map yet: a draft scenario can run on its draft, but a '
                       'published one keeps a published map.', 'line': line(current(s), 'floor: Hospital / Ward B')}])
        published = map_services.publish(None, floors.draft_version(floor), acknowledge_warnings=True, reason='live')
        v1 = services.publish(self.user, s)
        self.assertEqual((v1.parts['floor']['name'], v1.parts['floor']['version'], v1.parts['floor']['map_version'],
                          v1.parts['floor']['draft']), ('Hospital / Ward B', 1, published.pk, False))

    def test_a_published_scenario_keeps_the_map_it_was_published_with(self):
        floor, s = self.ward_b_day()
        map_services.publish(None, floors.draft_version(floor), acknowledge_warnings=True, reason='v1')
        v1 = services.publish(self.user, s)
        draft = change_draft(floor, extra_node='E')
        map_services.publish(None, draft, acknowledge_warnings=True, reason='v2')   # the floor's map v2
        change_draft(floor, extra_node='F')                                         # and a draft after it
        s.refresh_from_db()
        scenario, world, parts = services.compose(s)
        self.assertEqual(('E' in scenario.floor.nodes, parts['floor']['version'], services.on_draft(parts)), (False, 1, False))
        self.assertEqual(world, v1.world)
        services.save_draft(self.user, s, current(s))   # its next draft runs on the floor's draft
        self.assertIn('F', services.compose(s, services.draft_of(s))[0].floor.nodes)
        v2 = services.publish(self.user, s)   # and publishing takes the published map, v2
        self.assertEqual(('E' in parse_world(v2.world).floor.nodes, 'F' in parse_world(v2.world).floor.nodes,
                          v2.parts['floor']['version']), (True, False, 2))

    def test_a_run_keeps_the_world_it_was_asked_with(self):
        floor, s = self.ward_b_day()
        scenario, world, parts = services.compose(s)
        run = SimRun.objects.create(scenario=s, scenario_sha256='x', seed=1, speed=1, duration_s=10,
                                    world=world, parts=parts, on_draft=services.on_draft(parts))
        change_draft(floor, extra_node='E')
        self.assertNotIn('E', services.run_scenario(run).floor.nodes, 'what it was asked with')
        self.assertIn('E', services.compose(s)[0].floor.nodes, 'the next run of the draft gets the changed map')

    def test_a_run_copies_its_floor_and_never_changes_it(self):
        floor, s = self.ward_b_day()
        scenario, _, _ = services.compose(s)
        before = MapVersion.objects.filter(floor=floor).count()
        version, robots = prepare(scenario)
        self.assertEqual((version.floor.site.name, version.floor.name, version.floor.site.is_simulated),
                         ('Sim ward_b_day', 'Ward B', True))
        source = floors.draft_version(floor)
        self.assertEqual((version.grid_sha256, version.width_cells, version.origin_x_m), (source.grid_sha256,
                                                                                          source.width_cells, 0.0))
        self.assertEqual(MapVersion.objects.filter(floor=floor).count(), before, 'the floor itself is as it was')
        text = current(s).replace('site: Sim ward_b_day', 'site: Hospital')
        self.assertIn('the site its runs are copied to', ' '.join(e['message'] for e in services.check(text, s.name)['errors']))

    def test_the_library_floors_are_real_floors(self):
        floor = floors.find('small_loop')
        self.assertEqual((floor.site.name, floor.name, floor.level, floor.site.is_simulated),
                         ('Library small_loop', 'Ground', 0, False))
        self.assertEqual(floors.find('Library small_loop / Ground'), floor)
        self.assertEqual(floors.find('week_level2').site, floors.find('week_level0').site, 'one building')
        self.assertEqual(sorted(Station.objects.filter(floor=floor).values_list('name', flat=True)),
                         ['Charger 1', 'Pharmacy', 'Ward 3'])
        self.assertIsNotNone(floors.published_version(floor))
        self.assertIn('Library small_loop / Ground', services.schemas()[Kind.SCENARIO]['properties']['floor']['enum'])
        sync()
        self.assertEqual(Floor.objects.filter(site__name='Library small_loop').count(), 1, 'made once')

    def test_sharing_a_site_with_another_scenario_is_a_warning(self):
        s = services.create(self.user, 'my_layout')
        text = current(s).replace('site: Sim my_layout', 'site: Sim smoke')
        warnings = services.check(text, 'my_layout')['warnings']
        self.assertIn('smoke_two_robots also uses the site Sim smoke', warnings[0]['message'])
        self.assertIsNone(warnings[0]['line'], 'not marked in the editor')

    def test_the_library_is_read_only_and_sync_leaves_site_ones_alone(self):
        for kind, key in ((Kind.SCENARIO, 'crossing_paths'), (Kind.ROBOT_MODEL, 'tug')):
            library = services.find(kind, key)
            self.assertEqual(library.source, 'library')
            with self.assertRaises(services.ScenarioRefused):
                services.save_draft(self.user, library, 'name: x')
            with self.assertRaises(services.ScenarioRefused):
                services.publish(self.user, library, library.yaml)
        mine = services.create(self.user, 'ward_b')
        services.publish(self.user, mine)
        sync()
        mine.refresh_from_db()
        self.assertEqual((mine.source, mine.versions.count()), ('site', 1))


class RealSiteTest(TestCase):
    """The simulator changes only its own sites and models (apps.sim.setup)."""

    def setUp(self):
        sync()
        self.user, _ = make_user(functions=['SITE_ADMIN'])

    def test_a_scenario_may_not_name_a_real_site(self):
        Site.objects.create(name='Hospital')
        s = services.create(self.user, 'my_layout')
        text = current(s).replace('site: Sim my_layout', 'site: Hospital')
        errors = services.check(text, 'my_layout')['errors']
        self.assertEqual(errors, [{'message': 'Hospital is a real site, not one the simulator made: a scenario must '
                                              'name a site of its own.', 'line': line(text, 'site: Hospital')}])
        with self.assertRaises(SetupRefused):
            prepare(parse(text))

    def test_but_a_model_real_robots_run_on_is_shared_and_never_changed_by_a_run(self):
        """CONVENTIONS 159: one set of robot models; a run reads its models and never writes them."""
        scenario = parse(SMOKE)
        spec = scenario.robot_models[0]
        sync()   # the library's tug_1200wh is in the list, as the FMS's RobotModel
        real = RobotModel.objects.get(name=spec.name)
        RobotModel.objects.filter(pk=real.pk).update(max_speed_mps=0.4)   # say a person's edit, unlike the file
        Robot.objects.create(manufacturer='acme', serial='T1', name='Tug 1', model=real)
        self.assertEqual(services.check(SMOKE)['errors'], [])
        _, robots = prepare(scenario)
        self.assertEqual({r.model_id for r in robots.values()}, {real.pk})
        real.refresh_from_db()
        self.assertEqual(real.max_speed_mps, 0.4)   # as it was: the run did not write the scenario's numbers

    def test_two_robot_models_may_not_share_a_name(self):
        RobotModel.objects.create(key='acme_tug', name='Acme tug', footprint_length_m=1, footprint_width_m=0.6,
                                  max_speed_mps=1, min_run_width_m=0.9)
        m = services.create(self.user, 'acme', kind=Kind.ROBOT_MODEL)
        text = current(m).replace('name: Sim acme', 'name: Acme tug')
        self.assertIn('Another robot model is already called Acme tug',
                      services.check(text, 'acme', Kind.ROBOT_MODEL)['errors'][0]['message'])

    def test_its_own_sites_are_marked_and_old_ones_taken_back(self):
        version, _ = prepare(load('smoke_two_robots')[0])
        site = version.floor.site
        self.assertTrue(site.is_simulated)
        Site.objects.filter(pk=site.pk).update(is_simulated=False)   # made before sites were marked
        prepare(load('smoke_two_robots')[0])
        site.refresh_from_db()
        self.assertTrue(site.is_simulated)


class ScenarioApiTest(ApiMixin, APITestCase):

    def setUp(self):
        sync()
        _, self.admin = make_user(functions=['SITE_ADMIN'])
        _, self.operator = make_user(functions=['OPERATOR'])

    def test_create_edit_publish_and_run_a_version(self):
        self.as_user(self.operator)
        self.assertEqual(self.post('/api/sim/scenarios/', {'name': 'my_layout'}).status_code, 403)
        self.as_user(self.admin)
        res = self.post('/api/sim/scenarios/', {'name': 'my_layout', 'copy_from': 'smoke_two_robots'})
        self.assertEqual(res.status_code, 201, res.data)
        text = res.data['draft_yaml']
        self.assertEqual(self.client.put('/api/sim/scenarios/my_layout/draft/', {'yaml': text + '\n# note'},
                                         format='json').status_code, 200)
        listed = {s['name']: s for s in self.client.get('/api/sim/scenarios/').data['scenarios']}
        self.assertEqual((listed['my_layout']['runnable'], listed['my_layout']['version'], listed['my_layout']['draft']),
                         (True, None, 1))
        self.assertNotIn('small_loop', listed, 'floors are listed apart')
        with mock.patch('apps.sim.views._start'), self.captureOnCommitCallbacks(execute=True):
            res = self.post('/api/sim/runs/', {'scenario': 'my_layout', 'mode': 'headless'})
        self.assertEqual((res.status_code, res.data['on_draft']), (201, True), 'a draft can be run')
        self.assertEqual(self.post('/api/sim/runs/', {'scenario': 'my_layout', 'version': '1'}).status_code, 201)
        self.assertEqual(self.post('/api/sim/runs/', {'scenario': 'my_layout', 'version': '7'}).status_code, 400)
        broken = text.replace('node: B, battery', 'node: Q, battery')
        res = self.post('/api/sim/scenarios/my_layout/publish/', {'yaml': broken})
        self.assertEqual((res.status_code, res.data['errors'][0]['line']), (400, line(broken, 'node: Q')))
        res = self.post('/api/sim/scenarios/my_layout/publish/', {'yaml': text, 'reason': 'first'})
        self.assertEqual(res.data['version']['number'], 1)
        detail = self.client.get('/api/sim/scenarios/my_layout/').data
        self.assertEqual(([(v['number'], v['status']) for v in detail['versions']], detail['draft']), ([(1, 'published')], None))
        self.assertEqual((detail['draft_yaml'], detail['draft_sha256']), (text, None), 'typing starts from what is published')
        with mock.patch('apps.sim.views._start'), self.captureOnCommitCallbacks(execute=True):
            res = self.post('/api/sim/runs/', {'scenario': 'my_layout', 'mode': 'headless', 'duration_s': 10})
        self.assertEqual(res.status_code, 201, res.data)
        run = SimRun.objects.get(pk=res.data['id'])
        self.assertEqual((run.scenario_version.number, run.parts['floor']['name'], run.on_draft), (1, 'small_loop', False))
        self.assertEqual(parse_world(run.world).floor.name, 'Ground')
        with mock.patch('apps.sim.views._start'), self.captureOnCommitCallbacks(execute=True):
            res = self.post('/api/sim/runs/', {'scenario': 'my_layout', 'mode': 'headless', 'robots': 1, 'rate': 0.5})
        self.assertEqual((res.status_code, res.data['options']), (201, {'robots': 1, 'rate': 0.5}))
        self.assertEqual(len(parse_world(SimRun.objects.get(pk=res.data['id']).world).robot_list()), 1)
        res = self.post('/api/sim/runs/', {'scenario': 'my_layout', 'mode': 'headless', 'robots': 9})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.client.get('/api/sim/scenarios/my_layout/versions/1/').data['yaml'], text)
        download = self.client.get('/api/sim/scenarios/my_layout/download/')
        self.assertEqual((download.content.decode(), download['Content-Disposition']),
                         (text, 'attachment; filename="my_layout.yaml"'))

    def test_saving_discarding_and_conflicts_over_the_api(self):
        self.as_user(self.admin)
        made = self.post('/api/sim/scenarios/', {'name': 'smoke_copy', 'copy_from': 'smoke_two_robots'}).data
        url = '/api/sim/scenarios/smoke_copy/draft/'
        saved = self.client.put(url, {'yaml': made['draft_yaml'] + '# a\n', 'base': made['draft_sha256']}, format='json')
        self.assertEqual((saved.status_code, saved.data['draft']), (200, 1))
        stale = self.client.put(url, {'yaml': made['draft_yaml'] + '# b\n', 'base': made['draft_sha256']}, format='json')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.post('/api/sim/scenarios/smoke_copy/publish/', {}).data['version']['number'], 1)
        self.client.put(url, {'yaml': made['draft_yaml'] + '# c\n'}, format='json')
        res = self.client.delete(url, {'reason': 'no'}, format='json')
        self.assertEqual((res.status_code, res.data['draft'], res.data['version']), (200, None, 1))
        self.assertEqual(self.client.delete(url).status_code, 400, 'no draft left')

    def test_floors_are_the_sites_pages_and_try_in_a_scenario_starts_one(self):
        self.as_user(self.admin)
        self.assertEqual(self.client.get('/api/sim/floors/').status_code, 404)
        floor = ward_b_draft()
        res = self.post(f'/api/map/versions/{floors.draft_version(floor).pk}/try-in-scenario/', {'name': 'ward_b_try'})
        self.assertEqual((res.status_code, res.data), (201, {'kind': 'scenario', 'name': 'ward_b_try'}))
        self.assertIn('floor: Hospital / Ward B', current(SimScenario.objects.get(name='ward_b_try')))
        res = self.post('/api/sim/scenarios/', {'name': 'ward_b_again', 'floor': 'Hospital / Ward B'})
        self.assertIn('floor: Hospital / Ward B', res.data['draft_yaml'])
        self.as_user(self.operator)
        res = self.post(f'/api/map/versions/{floors.draft_version(floor).pk}/try-in-scenario/', {'name': 'nope'})
        self.assertEqual(res.status_code, 403)

    def test_anyone_signed_in_may_check_text(self):
        self.as_user(self.operator)
        res = self.post('/api/sim/scenarios/check/', {'yaml': SMOKE, 'name': 'smoke_two_robots'})
        self.assertEqual(res.data['errors'], [])
        self.assertEqual(res.data['preview']['site'], 'Sim smoke')
        self.assertEqual(len(res.data['preview']['graph']['edges']), 6)

    def test_a_live_run_on_a_real_site_is_refused_before_it_starts(self):
        Site.objects.create(name='Hospital')
        self.as_user(self.admin)
        self.post('/api/sim/scenarios/', {'name': 'my_layout'})
        s = SimScenario.objects.get(name='my_layout')
        # Checking would not publish it, but a draft can be run whatever it says.
        changed = current(s).replace('site: Sim my_layout', 'site: Hospital')
        ScenarioVersion.objects.filter(scenario=s).update(yaml=changed)
        res = self.post('/api/sim/runs/', {'scenario': 'my_layout'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('Hospital is a real site', res.data['detail'])


class WorkloadTest(SimpleTestCase):
    """Weighted routes, and a run's options (fewer robots, missions more or less often)."""

    def test_routes_are_picked_by_their_weight(self):
        text = SMOKE + ('missions:\n  - {every_s: 0.3, routes: [{source: Pharmacy, destination: Ward 3, '
                        'weight: 3}, {source: Ward 3, destination: Pharmacy}]}\n')
        scenario = parse(text)
        trips = [(m.source, m.destination) for m in scenario.mission_list()]
        self.assertEqual(len(trips), 400)
        self.assertAlmostEqual(trips.count(('Pharmacy', 'Ward 3')) / 400, 0.75, delta=0.06)

    def test_a_generator_has_stations_or_routes_and_its_stations_exist(self):
        both = SMOKE + ('missions:\n  - {every_s: 10, stations: [Pharmacy, Ward 3], '
                        'routes: [{source: Pharmacy, destination: Ward 3}]}\n')
        self.assertIn('one of stations', diagnose(both)[1][0]['message'])
        unknown = SMOKE + 'missions:\n  - {every_s: 10, routes: [{source: Pharmacy, destination: Ward 9}]}\n'
        self.assertEqual([(p['message'], p['line']) for p in diagnose(unknown)[1]],
                         [('Mission entry 1: there is no station Ward 9.', line(unknown, 'Ward 9'))])

    def test_a_generator_runs_until_the_run_ends_or_until_it_says(self):
        # SMOKE lasts 2 minutes: one every 10 s from 0 is 12 missions, the last at 110 s.
        scenario = parse(SMOKE + 'missions:\n  - {every_s: 10, stations: [Pharmacy, Ward 3]}\n')
        times = [m.at for m in scenario.mission_list()]
        self.assertEqual((len(times), times[0], times[-1]), (12, 0, 110))
        self.assertEqual(len(scenario.mission_list(end_s=300)), 30)   # a run told to last longer
        later = parse(SMOKE + 'missions:\n  - {at: 30, every_s: 10, until: 60, stations: [Pharmacy, Ward 3]}\n')
        self.assertEqual([m.at for m in later.mission_list()], [30, 40, 50])

    def test_an_old_generator_with_a_count_still_makes_that_many(self):
        # Versions published before 2026-12-05 said generate: n; they never change, so they still read.
        old = parse(SMOKE + 'missions:\n  - {generate: 3, at: 5, every_s: 10, stations: [Pharmacy, Ward 3]}\n')
        self.assertEqual([m.at for m in old.mission_list()], [5, 15, 25])

    def test_a_generator_may_not_make_too_many_missions(self):
        text = SMOKE + 'missions:\n  - {every_s: 0.001, stations: [Pharmacy, Ward 3]}\n'
        self.assertIn('at most 10000', diagnose(text)[1][0]['message'])

    def test_paths_go_one_way_each_as_likely(self):
        text = SMOKE + 'missions:\n  - {every_s: 0.3, paths: [[Pharmacy, Ward 3], [Ward 3, Pharmacy]]}\n'
        trips = [(m.source, m.destination) for m in parse(text).mission_list()]
        self.assertEqual(set(trips), {('Pharmacy', 'Ward 3'), ('Ward 3', 'Pharmacy')})
        self.assertAlmostEqual(trips.count(('Pharmacy', 'Ward 3')) / len(trips), 0.5, delta=0.08)
        one_way = SMOKE + 'missions:\n  - {every_s: 10, paths: [[Pharmacy, Ward 3]]}\n'
        self.assertEqual({(m.source, m.destination) for m in parse(one_way).mission_list()}, {('Pharmacy', 'Ward 3')})

    def test_paths_may_be_written_in_brackets_or_parentheses(self):
        brackets = SMOKE + 'missions:\n  - {every_s: 10, paths: [[Pharmacy, Ward 3]]}\n'
        parens = SMOKE + 'missions:\n  - {every_s: 10, paths: [(Pharmacy, Ward 3)]}\n'
        self.assertEqual(parse(brackets).missions[0].paths, parse(parens).missions[0].paths)
        self.assertEqual(parse(parens).missions[0].paths, [('Pharmacy', 'Ward 3')])

    def test_paths_must_name_stations_that_exist(self):
        text = SMOKE + 'missions:\n  - {every_s: 10, paths: [[Pharmacy, Ward 9]]}\n'
        self.assertEqual([(p['message'], p['line']) for p in diagnose(text)[1]],
                         [('Mission entry 1: there is no station Ward 9.', line(text, 'Ward 9'))])
        both = SMOKE + 'missions:\n  - {every_s: 10, stations: [Pharmacy, Ward 3], paths: [[Pharmacy, Ward 3]]}\n'
        self.assertIn('one of stations', diagnose(both)[1][0]['message'])

    def test_a_run_may_use_fewer_robots_and_change_the_rate(self):
        from apps.sim.scenario import ScenarioError, with_options
        scenario = load('crossing_paths')[0]
        fewer = with_options(scenario, robots=2, rate=2)
        self.assertEqual(len(fewer.robot_list()), 2)
        before, after = scenario.mission_list(), fewer.mission_list()
        self.assertEqual(len(after), 2 * len(before))
        self.assertAlmostEqual(after[-1].at, before[-1].at, delta=scenario.missions[0].every_s)
        with self.assertRaises(ScenarioError):
            with_options(scenario, robots=99)
        smoke = with_options(parse(SMOKE), robots=1)
        self.assertEqual({s.robot for s in smoke.script}, {'SIM01'}, 'steps for robots left out go too')


class SchemaTest(ApiMixin, APITestCase):
    """The editor's suggestions come from the same models that check the text."""

    def test_schemas_offer_what_can_be_used(self):
        _, token = make_user(functions=['OPERATOR'])
        self.as_user(token)
        data = self.client.get('/api/sim/schemas/').data
        self.assertEqual(set(data), {'scenario', 'floor', 'robot_model'})
        self.assertIn('small_loop', data['scenario']['properties']['floor']['enum'])
        self.assertNotIn('robot_models', data['scenario']['properties'])
        self.assertIn('tug', data['scenario']['$defs']['RobotSpec']['properties']['model']['enum'])
        self.assertIn('tug', data['scenario']['$defs']['RobotGroup']['properties']['model']['enum'])
        self.assertIn('footprint_length_m', data['robot_model']['properties'])
        self.assertIn('zones', self.client.get('/api/map/graph-schema/').data['properties'])
