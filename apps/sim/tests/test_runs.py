"""Scenarios, seeded runs, setting a scenario up in the FMS, and the simulator API (build spec S4)."""
import json
import time
from datetime import timedelta
from unittest import mock

import yaml
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.bridge.messages import decode, topic_for
from apps.bridge.vda5050 import MapChanges
from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map.models import MapCurrent
from apps.robot.models import Robot
from apps.robot.tests.helpers import RedisMixin
from apps.sim import runner
from apps.sim.engine import MANUFACTURER, run_headless
from apps.sim.models import SimRun, SimScenario
from apps.sim.scenario import ScenarioError, available, load, parse
from apps.sim.setup import map_id, prepare
from apps.sim.sync import sync

from .helpers import BASE


class ScenarioTest(SimpleTestCase):

    def test_every_scenario_file_loads(self):
        names = [name for name, _, _ in available()]
        self.assertIn('twenty_robots', names)
        for name in names:
            scenario, _ = load(name)
            self.assertEqual(scenario.name, name)

    def test_the_acceptance_scenario_has_twenty_robots(self):
        self.assertEqual(len(load('twenty_robots')[0].robot_list()), 20)

    def bad(self, **changes):
        with self.assertRaises(ScenarioError) as caught:
            parse(yaml.safe_dump({**BASE, **changes}), 'bad')
        return str(caught.exception)

    def test_mistakes_are_found_before_a_run(self):
        self.assertIn('not in nodes', self.bad(robots=[{'serial': 'R1', 'model': 'UV', 'node': 'Z'}]))
        self.assertIn('not in robot_models', self.bad(robots=[{'serial': 'R1', 'model': 'Tug', 'node': 'A'}]))
        self.assertIn('serials must differ', self.bad(robots=[{'serial': 'R1', 'model': 'UV', 'node': 'A'},
                                                              {'serial': 'R1', 'model': 'UV', 'node': 'B'}]))
        self.assertIn('no edge from A to C', self.bad(script=[{'at': 1, 'robot': 'R1', 'order': ['A', 'C']}]))
        self.assertIn('needs duration_s', self.bad(script=[{'at': 1, 'robot': 'R1', 'fault': 'bumper'}]))
        self.assertIn('exactly one of', self.bad(script=[{'at': 1, 'robot': 'R1', 'fault': 'bumper', 'instant': 'x'}]))
        self.assertIn('fault', self.bad(script=[{'at': 1, 'robot': 'R1', 'fault': 'gremlins', 'duration_s': 1}]))
        self.assertIn('capabilities', self.bad(robot_models=[{**BASE['robot_models'][0], 'capabilities': ['flying']}]))
        floor = {**BASE['floor'], 'nodes': {**BASE['floor']['nodes'], 'F': [30, 1]}}
        self.assertIn('outside', self.bad(floor=floor))
        self.assertIn('2 robots need 2 start nodes',
                      self.bad(robots=[{'count': 2, 'serial': 'S{}', 'model': 'UV', 'nodes': ['A']}]))
        with self.assertRaises(ScenarioError):
            parse('name: [unclosed', 'bad')


class SeededRunTest(SimpleTestCase):
    """The same seed gives the same run; another seed does not (build spec S4)."""

    def test_the_same_seed_gives_the_same_run(self):
        scenario, _ = load('twenty_robots')
        first = run_headless(scenario, seed=42, duration_s=60).stats()
        second = run_headless(scenario, seed=42, duration_s=60).stats()
        other = run_headless(scenario, seed=43, duration_s=60).stats()
        self.assertEqual(first, second)
        self.assertNotEqual(first['trace_sha256'], other['trace_sha256'])
        self.assertEqual(first['robots'], 20)

    def test_faults_and_changes_repeat_too(self):
        scenario, _ = load('faults_and_changes')
        self.assertEqual(run_headless(scenario).stats(), run_headless(scenario).stats())

    def test_runs_much_faster_than_real_time(self):
        scenario, _ = load('twenty_robots')
        stats = runner.headless(scenario, duration_s=120)
        self.assertGreaterEqual(stats['speed_achieved'], 10, stats)

    def test_every_message_is_valid_vda_5050(self):
        """The bridge would accept every message the robots send (mapChanges against its custom schema)."""
        kinds = set()
        for name in ('faults_and_changes', 'smoke_two_robots', 'twenty_robots'):
            scenario, _ = load(name)

            def check(sim, messages):
                for serial, kind, body in messages:
                    kinds.add(kind)
                    if kind == 'mapChanges':
                        MapChanges.model_validate(body)
                    else:
                        decode(str(topic_for(MANUFACTURER, serial, kind)), json.dumps(body).encode())
            run_headless(scenario, duration_s=min(scenario.duration_s, 150), on_messages=check)
        self.assertEqual(kinds, {'state', 'visualization', 'mapChanges'})


class SetupTest(TestCase):

    def test_makes_a_published_map_and_virtual_robots(self):
        scenario, _ = load('smoke_two_robots')
        version, robots = prepare(scenario)
        self.assertTrue(version.is_published)
        self.assertEqual(MapCurrent.objects.get(floor=version.floor).version, version)
        self.assertEqual(sorted(version.nodes.values_list('key', flat=True)), ['A', 'B', 'C', 'CH', 'D'])
        self.assertEqual(version.edges.count(), 6)
        self.assertEqual(version.nodes.get(key='CH').station.kind, 'charger')
        self.assertEqual(map_id(version), f'floor{version.floor_id}-v1')
        self.assertEqual(sorted(robots), ['SIM01', 'SIM02'])
        robot = Robot.objects.get(serial='SIM01')
        self.assertEqual((robot.manufacturer, robot.is_virtual, robot.current_map_version), (MANUFACTURER, True, version))
        self.assertTrue(AuditLog.objects.filter(object_type='map.mapversion', action='publish', user=None).exists())

    def test_again_changes_nothing_unless_the_floor_changed(self):
        scenario, text = load('smoke_two_robots')
        first, _ = prepare(scenario)
        again, _ = prepare(scenario)
        self.assertEqual(first.pk, again.pk)
        changed = parse(text.replace('CH: [10, 0.7]', 'CH: [10, 0.9]'), 'changed')
        newer, _ = prepare(changed)
        self.assertNotEqual(newer.pk, first.pk)
        self.assertEqual(newer.number, 2)


class SimApiTest(ApiMixin, APITestCase):

    def setUp(self):
        super().setUp()
        sync()
        _, self.admin = make_user(functions=['SITE_ADMIN'])
        _, self.operator = make_user(functions=['OPERATOR'])

    def start(self, token, **payload):
        self.as_user(token)
        with mock.patch('apps.sim.views._start') as start, self.captureOnCommitCallbacks(execute=True):
            res = self.client.post('/api/sim/runs/', {'scenario': 'smoke_two_robots', **payload}, format='json')
        return res, start

    def test_lists_the_scenario_files(self):
        self.as_user(self.operator)
        res = self.client.get('/api/sim/scenarios/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('twenty_robots', [s['name'] for s in res.data['scenarios']])
        self.assertEqual(res.data['problems'], {})

    def test_starting_a_run_needs_site_simulations(self):
        res, start = self.start(self.operator, mode='headless')
        self.assertEqual(res.status_code, 403)
        start.assert_not_called()
        res, start = self.start(self.admin, mode='headless', seed=5)
        self.assertEqual(res.status_code, 201, res.data)
        start.assert_called_once_with(res.data['id'])
        run = SimRun.objects.get(pk=res.data['id'])
        self.assertEqual((run.seed, run.speed, run.duration_s, run.status), (5, 10, 120, 'requested'))
        self.assertTrue(AuditLog.objects.filter(object_type='sim.simrun', action='create').exists())

    def test_a_headless_run_records_its_result(self):
        res, _ = self.start(self.admin, mode='headless', duration_s=30)
        run = runner.execute(res.data['id'])
        self.assertEqual(run.status, 'finished', run.result)
        again = runner.execute(self.start(self.admin, mode='headless', duration_s=30)[0].data['id'])
        self.assertEqual(run.result['trace_sha256'], again.result['trace_sha256'])
        self.assertEqual(run.result['robots'], 2)

    def test_a_run_that_has_ended_can_be_deleted(self):
        res, _ = self.start(self.admin, mode='headless', duration_s=30)
        pk = res.data['id']
        url = f'/api/sim/runs/{pk}/'
        self.assertEqual(self.client.delete(url).status_code, 409, 'still requested: stop it first')
        runner.execute(pk)
        self.as_user(self.operator)
        self.assertEqual(self.client.delete(url).status_code, 403, 'needs site.simulations')
        self.as_user(self.admin)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(SimRun.objects.filter(pk=pk).exists())
        log = AuditLog.objects.get(object_type='sim.simrun', action='delete')
        self.assertEqual((log.before['scenario'], log.before['status']), ('smoke_two_robots', 'finished'))
        self.assertEqual(self.client.delete(url).status_code, 404)

    def test_each_run_says_which_floor_to_watch_on_the_operator_map(self):
        res, _ = self.start(self.admin, mode='headless')
        self.assertIsNone(res.data['location'], 'not set up yet: there is no floor to watch')
        from apps.sim.scenario import load
        from apps.sim.setup import prepare
        version, _ = prepare(load('smoke_two_robots')[0])
        self.as_user(self.operator)
        [run] = self.client.get('/api/sim/runs/').data
        self.assertEqual(run['location'], {'site': 'Sim smoke', 'floor': 'Ground', 'floor_id': version.floor_id})

    @override_settings(FLEET_CLOCK='wall')
    def test_a_fast_live_run_needs_the_shared_clock(self):
        res, start = self.start(self.admin, mode='live', speed=10)
        self.assertEqual(res.status_code, 400)
        self.assertIn('FLEET_CLOCK=shared', res.data['detail'])
        res, _ = self.start(self.admin, mode='live', speed=1)
        self.assertEqual(res.status_code, 201)

    @override_settings(FLEET_CLOCK='shared')
    def test_one_live_run_at_a_time(self):
        self.assertEqual(self.start(self.admin, mode='live')[0].status_code, 201)
        res, _ = self.start(self.admin, mode='live')
        self.assertEqual(res.status_code, 409)
        self.assertEqual(self.start(self.admin, mode='headless')[0].status_code, 201)

    def test_stopping_a_run(self):
        res, _ = self.start(self.admin, mode='headless')
        self.as_user(self.operator)
        url = f'/api/sim/runs/{res.data["id"]}/stop/'
        self.assertEqual(self.client.post(url).status_code, 403)
        self.as_user(self.admin)
        res = self.client.post(url)
        self.assertEqual((res.status_code, res.data['status'], res.data['stop_requested']), (200, 'stopped', True))
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertEqual(runner.execute(res.data['id']).status, 'stopped', 'a stopped run never starts')

    def test_a_scenario_file_that_does_not_load_is_reported(self):
        from apps.sim import scenario as module
        files = available() + [('broken', 'name: broken\n', 'x')]
        with mock.patch.object(module, 'available', return_value=files), \
                mock.patch('apps.sim.sync.available', return_value=files):
            problems = sync()
        self.assertIn('broken', problems)
        self.assertFalse(SimScenario.objects.filter(name='broken').exists())


class TimeTest(SimpleTestCase):

    def test_headless_wall_time_is_reported(self):
        start = time.perf_counter()
        stats = runner.headless(load('smoke_two_robots')[0], duration_s=10)
        self.assertLessEqual(stats['wall_seconds'], time.perf_counter() - start + 0.01)
        self.assertEqual(stats['sim_seconds'], 10)


class OrphanedRunTest(RedisMixin, ApiMixin, APITestCase):
    """A run whose process has gone (the development worker restarts on every code change) is closed, not shown
    running or stopping for ever."""

    def setUp(self):
        super().setUp()
        sync()
        _, token = make_user(functions=['SITE_ADMIN'])
        self.as_user(token)
        self.scenario = SimScenario.objects.get(name='smoke_two_robots')

    def running(self, seconds_ago=60, **fields):
        started = timezone.now() - timedelta(seconds=seconds_ago)
        run = SimRun.objects.create(scenario=self.scenario, scenario_sha256='x', seed=1, speed=10, duration_s=60,
                                    status='running', **fields)
        SimRun.objects.filter(pk=run.pk).update(started_at=started, requested_at=started)
        return run

    def test_a_run_no_longer_marked_alive_is_closed_when_runs_are_listed(self):
        dead, alive, young = self.running(), self.running(), self.running(seconds_ago=2)
        self.redis.set(runner.alive_key(alive.pk), '1')
        runs = {r['id']: r for r in self.client.get('/api/sim/runs/').data}
        self.assertEqual((runs[dead.pk]['status'], runs[alive.pk]['status'], runs[young.pk]['status']),
                         ('failed', 'running', 'running'))
        self.assertIn('the worker restarted', runs[dead.pk]['result']['failure'])

    def test_stopping_a_run_whose_process_has_gone_ends_it_at_once(self):
        run = self.running(stop_requested=True)
        res = self.client.post(f'/api/sim/runs/{run.pk}/stop/')
        self.assertEqual(res.status_code, 409)   # already stopped
        run.refresh_from_db()
        self.assertEqual(run.status, 'stopped')
        self.assertIsNotNone(run.ended_at)

    def test_a_run_is_marked_alive_while_it_runs_and_not_after(self):
        res = self.post('/api/sim/runs/', {'scenario': 'smoke_two_robots', 'mode': 'headless', 'duration_s': 30}) \
            if False else None
        run = SimRun.objects.create(scenario=self.scenario, scenario_sha256='x', seed=1, speed=10, duration_s=30,
                                    mode='headless')
        seen = []
        real = runner.headless

        def watching(*args, **kwargs):
            seen.append(runner.is_alive(run.pk))
            return real(*args, **kwargs)
        with mock.patch.object(runner, 'headless', watching):
            runner.execute(run.pk)
        self.assertEqual((seen, runner.is_alive(run.pk)), ([True], False))
