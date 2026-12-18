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
from apps.mission.intake import Request, submit
from apps.mission.models import Mission, Status
from apps.robot.models import Robot
from apps.robot.tests.helpers import RedisMixin
from apps.sim import runner
from apps.sim.engine import MANUFACTURER, run_headless
from apps.sim.models import SimRun, SimScenario
from apps.sim.scenario import ScenarioError, available, load, parse, parse_world
from apps.sim.setup import map_id, prepare
from apps.sim.sync import sync
from apps.site.models import Station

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
            parse_world(yaml.safe_dump({**BASE, **changes}), 'bad')
        return str(caught.exception)

    def test_mistakes_are_found_before_a_run(self):
        self.assertIn('not in nodes', self.bad(robots=[{'serial': 'R1', 'model': 'UV', 'node': 'Z'}]))
        self.assertIn('not one of its robot models', self.bad(robots=[{'serial': 'R1', 'model': 'Tug', 'node': 'A'}]))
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

    def test_robots_an_earlier_run_left_on_the_floor_are_taken_off_it(self):
        # A run with more robots left SIM09 there, offline, holding what it held: it is not in this run.
        scenario, _ = load('smoke_two_robots')
        version, _ = prepare(scenario)
        left = Robot.objects.create(manufacturer=MANUFACTURER, serial='SIM09', name='Sim SIM09', is_virtual=True,
                                    model=Robot.objects.get(serial='SIM01').model, current_map_version=version)
        prepare(scenario)
        left.refresh_from_db()
        self.assertIsNone(left.current_map_version)
        self.assertEqual(Robot.objects.get(serial='SIM01').current_map_version, version)
        self.assertTrue(AuditLog.objects.filter(object_type='robot.robot', object_id=str(left.pk), action='update').exists())

    def test_missions_an_earlier_runs_robots_had_are_cancelled_and_its_robots_released(self):
        # An earlier run ended with a delivery in transit on SIM01: that order can never finish, so it ends, and
        # fleetcore is asked to release the robots. A queued mission is left (a run's end cancels its own).
        scenario, _ = load('smoke_two_robots')
        version, robots = prepare(scenario)
        stations = list(Station.objects.filter(floor=version.floor)[:2])
        moving = Mission.objects.create(kind='transport', floor=version.floor, source=stations[0],
                                        destination=stations[1], status=Status.IN_TRANSIT, robot=robots['SIM01'],
                                        requested_at=timezone.now())
        queued = Mission.objects.create(kind='transport', floor=version.floor, source=stations[0],
                                        destination=stations[1], status=Status.QUEUED,
                                        requested_at=timezone.now())
        with mock.patch('apps.robot.live.sync_client') as client, self.captureOnCommitCallbacks(execute=True):
            prepare(scenario)
        moving.refresh_from_db()
        queued.refresh_from_db()
        self.assertEqual((moving.status, queued.status), (Status.CANCELLED, Status.QUEUED))
        self.assertIsNotNone(moving.ended_at)
        self.assertTrue(AuditLog.objects.filter(object_type='mission.mission', object_id=str(moving.pk),
                                                action='update').exists())
        released = client.return_value.sadd.call_args[0]
        self.assertEqual(sorted(released[1:]), [f'{MANUFACTURER}/SIM01', f'{MANUFACTURER}/SIM02'])

    def test_again_changes_nothing_unless_the_floor_changed(self):
        scenario, text = load('smoke_two_robots')
        first, _ = prepare(scenario)
        again, _ = prepare(scenario)
        self.assertEqual(first.pk, again.pk)
        floor = scenario.floor.model_copy(update={'nodes': {**scenario.floor.nodes, 'CH': (10, 0.9)}})
        changed = scenario.model_copy(update={'floor': floor})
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

    def test_clear_all_deletes_every_run_that_has_ended(self):
        ended = [self.start(self.admin, mode='headless', duration_s=30)[0].data['id'] for _ in range(2)]
        for pk in ended:
            runner.execute(pk)
        going = self.start(self.admin)[0].data['id']   # live, still requested
        self.as_user(self.operator)
        self.assertEqual(self.client.delete('/api/sim/runs/').status_code, 403, 'needs site.simulations')
        self.as_user(self.admin)
        res = self.client.delete('/api/sim/runs/')
        self.assertEqual(res.data, {'deleted': 2, 'kept': 1})
        self.assertEqual(list(SimRun.objects.values_list('pk', flat=True)), [going])
        self.assertEqual(AuditLog.objects.filter(object_type='sim.simrun', action='delete', reason='clear all').count(), 2)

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
        first = self.start(self.admin, mode='live')[0].data
        res, _ = self.start(self.admin, mode='live')
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.data['running'], {'id': first['id'], 'scenario_name': 'smoke_two_robots', 'stopping': False},
                         'which run is in the way, so the page can offer to stop it')
        self.assertEqual(self.start(self.admin, mode='headless')[0].status_code, 201)

    @override_settings(FLEET_CLOCK='shared')
    def test_the_live_run_going_now(self):
        self.as_user(self.admin)
        self.assertEqual(self.client.get('/api/sim/runs/live/').data, {'run': None})
        self.start(self.admin, mode='headless')
        self.assertEqual(self.client.get('/api/sim/runs/live/').data, {'run': None}, 'headless runs are not live')
        first = self.start(self.admin, mode='live')[0].data
        self.as_user(self.admin)
        run = self.client.get('/api/sim/runs/live/').data['run']
        self.assertEqual((run['id'], run['scenario_name'], run['stop_requested']), (first['id'], 'smoke_two_robots', False))
        self.as_user(self.operator)   # reading needs only the app, as the run list; stopping needs site.simulations
        self.assertEqual(self.client.get('/api/sim/runs/live/').data['run']['id'], first['id'])
        self.assertEqual(self.client.post(f"/api/sim/runs/{first['id']}/stop/").status_code, 403)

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
        real = module.available

        def files(kind='scenario'):
            return real(kind) + ([('broken', 'name: broken\n', 'x')] if kind == 'scenario' else [])
        with mock.patch('apps.sim.sync.available', side_effect=files):
            problems = sync()
        self.assertIn('scenarios/broken.yaml', problems)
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

    def test_a_run_whose_process_has_gone_cancels_the_missions_it_left(self):
        run = self.running()
        version, _ = prepare(load('smoke_two_robots')[0])
        stations = {s.name: s for s in Station.objects.filter(floor=version.floor)}
        left = trip(stations, via=Mission.Via.SIMULATOR)
        self.client.get('/api/sim/runs/')
        left.refresh_from_db()
        self.assertEqual((left.status, left.log.last().reason), ('cancelled', f'simulation ended: run {run.pk}'))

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


@override_settings(FLEET_CLOCK='shared')
class PauseApiTest(RedisMixin, ApiMixin, APITestCase):
    """The test pause: anyone signed in sees whether it is paused; site.simulations pauses and resumes."""

    def setUp(self):
        super().setUp()
        _, self.admin = make_user(functions=['SITE_ADMIN'])
        _, self.operator = make_user(functions=['OPERATOR'])
        from apps.core import clock
        clock.forget()

    def test_pausing_and_resuming_everything(self):
        self.as_user(self.operator)
        self.assertEqual(self.client.get('/api/sim/pause/').data, {'available': True, 'paused': False, 'frozen_at': None})
        self.assertEqual(self.client.post('/api/sim/pause/', {'paused': True}, format='json').status_code, 403)
        self.as_user(self.admin)
        res = self.client.post('/api/sim/pause/', {'paused': True}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data['paused'])
        self.assertIsNotNone(res.data['frozen_at'])
        self.assertTrue(self.client.get('/api/sim/pause/').data['paused'])
        res = self.client.post('/api/sim/pause/', {'paused': False}, format='json')
        self.assertEqual((res.status_code, res.data['paused']), (200, False))

    def test_a_pause_must_say_true_or_false(self):
        self.as_user(self.admin)
        res = self.client.post('/api/sim/pause/', {'paused': 'yes'}, format='json')
        self.assertEqual(res.status_code, 400)

    @override_settings(FLEET_CLOCK='wall')
    def test_there_is_no_pause_on_a_site(self):
        self.as_user(self.admin)
        self.assertFalse(self.client.get('/api/sim/pause/').data['available'])
        res = self.client.post('/api/sim/pause/', {'paused': True}, format='json')
        self.assertEqual(res.status_code, 409)
        self.assertIsNone(self.redis.get('fleet:pause'))


@override_settings(FLEET_CLOCK='shared')
class SpeedApiTest(RedisMixin, ApiMixin, APITestCase):
    """A live run's speed changes while it runs: on the shared clock at once, with no jump in time; audited."""

    def setUp(self):
        super().setUp()
        sync()
        _, self.admin = make_user(functions=['SITE_ADMIN'])
        _, self.operator = make_user(functions=['OPERATOR'])
        self.run = SimRun.objects.create(scenario=SimScenario.objects.get(name='smoke_two_robots'),
                                         scenario_sha256='x', seed=1, speed=2, duration_s=600,
                                         mode=SimRun.Mode.LIVE, status=SimRun.Status.RUNNING,
                                         started_at=timezone.now())
        from apps.core import clock
        self.clock = clock
        clock.forget()
        self.wall0 = time.time()
        clock.publish(self.redis, sim0=self.wall0, speed_=2, run=f'run {self.run.pk}', wall0=self.wall0)
        self.url = f'/api/sim/runs/{self.run.pk}/speed/'

    def tearDown(self):
        self.clock.forget()
        super().tearDown()

    def test_changing_the_speed_of_the_live_run(self):
        self.as_user(self.operator)
        live = self.client.get('/api/sim/runs/live/').data['run']
        self.assertEqual((live['speed'], live['speed_changeable'], live['duration_s']), (2, True, 600))
        self.assertGreaterEqual(live['elapsed_s'], 0)
        self.assertLess(live['elapsed_s'], 30)
        self.assertEqual(self.client.post(self.url, {'speed': 10}, format='json').status_code, 403)
        self.as_user(self.admin)
        with mock.patch.object(runner, 'is_alive', return_value=True):
            before = self.clock.run_clock(self.redis)
            res = self.client.post(self.url, {'speed': 10}, format='json')
        self.assertEqual((res.status_code, res.data['speed']), (200, 10))
        after = self.clock.run_clock(self.redis)
        self.assertEqual(after['speed'], 10)
        expected = before['sim0'] + 2 * (after['wall0'] - before['wall0'])
        self.assertAlmostEqual(after['sim0'], expected, places=6)
        self.run.refresh_from_db()
        self.assertEqual(self.run.speed, 10)
        log = AuditLog.objects.filter(action='set_speed').get()
        self.assertEqual((log.before, log.after), ({'speed': 2.0}, {'speed': 10.0}))

    def test_a_speed_out_of_range_or_not_a_number_is_refused(self):
        self.as_user(self.admin)
        for speed in (0, -1, 51, 'fast', 'nan', None):
            res = self.client.post(self.url, {'speed': speed}, format='json')
            self.assertEqual(res.status_code, 400, speed)
        self.assertEqual(self.clock.run_clock(self.redis)['speed'], 2)

    def test_only_a_live_run_that_is_going(self):
        self.as_user(self.admin)
        SimRun.objects.filter(pk=self.run.pk).update(stop_requested=True)
        with mock.patch.object(runner, 'is_alive', return_value=True):
            self.assertEqual(self.client.post(self.url, {'speed': 5}, format='json').status_code, 409)
        self.assertEqual(self.client.post('/api/sim/runs/999999/speed/', {'speed': 5}, format='json').status_code, 404)

    def test_not_while_another_run_holds_the_clock(self):
        self.clock.withdraw(self.redis)
        self.clock.publish(self.redis, sim0=self.wall0, speed_=1, run='cli', wall0=self.wall0)
        self.as_user(self.admin)
        with mock.patch.object(runner, 'is_alive', return_value=True):
            self.assertEqual(self.client.post(self.url, {'speed': 5}, format='json').status_code, 409)
        self.assertEqual(self.clock.run_clock(self.redis)['speed'], 1)

    @override_settings(FLEET_CLOCK='wall')
    def test_on_a_site_only_real_time(self):
        self.as_user(self.admin)
        live = self.client.get('/api/sim/runs/live/').data['run']
        self.assertFalse(live['speed_changeable'])
        self.assertLess(live['elapsed_s'], 30, 'real time since it started')
        res = self.client.post(self.url, {'speed': 5}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('FLEET_CLOCK', res.data['speed'][0])


class _FakeSim:
    def __init__(self):
        self.t0 = time.time()
        self.elapsed = 0.0

    @property
    def now(self):
        return self.t0 + self.elapsed

    def step(self):
        self.elapsed += runner.DT
        return []


@override_settings(FLEET_CLOCK='shared')
class PacedRunTest(RedisMixin, SimpleTestCase):
    """A live run follows its clock as published: a change of speed takes effect within a moment."""

    def test_a_faster_clock_makes_the_run_go_faster(self):
        import asyncio
        from apps.core import clock
        sim = _FakeSim()
        clock.publish(self.redis, sim0=sim.t0, speed_=1, run='run 1', wall0=sim.t0)
        self.addCleanup(clock.withdraw, self.redis)

        async def go():
            async def faster():
                await asyncio.sleep(0.2)
                await asyncio.to_thread(clock.set_speed, self.redis, 50, 'run 1')
            asyncio.get_running_loop().create_task(faster())
            started = time.time()
            await asyncio.wait_for(runner._pace(sim, {}, 1, sim.t0, 5.0, None, self.redis, {'max': 0.0}), timeout=10)
            return time.time() - started
        took = asyncio.run(go())
        self.assertLess(took, 1.5, '5 simulated seconds: about 0.2 s at 1x, then 0.1 s at 50x')
        self.assertAlmostEqual(sim.elapsed, 5.0, delta=runner.DT)


@override_settings(FLEET_CLOCK='shared')
class PausedRunTest(RedisMixin, SimpleTestCase):
    """A live run waits out a pause, keeping its clock, and can still be stopped meanwhile."""

    def wait(self, should_stop=None, resume_after=None):
        import asyncio
        from apps.core import clock
        clock.pause(self.redis)
        lag = {'paused_s': 0.0}

        async def go():
            if resume_after is not None:
                async def later():
                    await asyncio.sleep(resume_after)
                    await asyncio.to_thread(clock.resume, self.redis)
                asyncio.get_running_loop().create_task(later())
            return await asyncio.wait_for(runner._paused(self.redis, should_stop, lag), timeout=5)
        return asyncio.run(go()), lag

    def test_the_run_goes_on_when_resumed(self):
        stopping, lag = self.wait(resume_after=0.3)
        self.assertFalse(stopping)
        self.assertGreaterEqual(lag['paused_s'], 0.25)

    def test_a_paused_run_can_be_stopped(self):
        stopping, _ = self.wait(should_stop=lambda: True)
        self.assertTrue(stopping)


def trip(stations, via=Mission.Via.API, now=None):
    return submit(None, Request(kind='transport', source=stations['Pharmacy'], destination=stations['Ward 3']),
                  via=via, now=now)


class LeftoverMissionsTest(TestCase):
    """A live run that ends cancels the missions it asked for that no robot started (they would otherwise wait
    for robots that have gone, and then be handed to the next run on the floor)."""

    def setUp(self):
        sync()
        self.scenario = SimScenario.objects.get(name='smoke_two_robots')
        self.version, _ = prepare(load('smoke_two_robots')[0])
        self.stations = {s.name: s for s in Station.objects.filter(floor=self.version.floor)}

    def ask(self, **fields):
        return trip(self.stations, **fields)

    def test_an_ended_run_cancels_only_its_own_missions_no_robot_started(self):
        before = self.ask(via=Mission.Via.SIMULATOR, now=timezone.now() - timedelta(hours=1))   # an earlier run's
        person = self.ask()                                                                     # not the simulator's
        run = SimRun.objects.create(scenario=self.scenario, scenario_sha256='x', seed=1, speed=1, duration_s=60)
        # The run's own: asked for on its clock, which starts when it does (so after started_at).
        later = timezone.now() + timedelta(minutes=1)
        made = {'queued': self.ask(via=Mission.Via.SIMULATOR, now=later),
                'under_way': self.ask(via=Mission.Via.SIMULATOR, now=later)}
        Mission.objects.filter(pk=made['under_way'].pk).update(status=Status.TO_SOURCE)

        async def live(*args, **kwargs):
            return {'missions': [m.pk for m in made.values()]}
        with mock.patch.object(runner, 'live', live):
            runner.execute(run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, 'finished')
        status = lambda m: Mission.objects.get(pk=m.pk).status   # noqa: E731
        self.assertEqual(status(made['queued']), 'cancelled')
        self.assertEqual(status(made['under_way']), 'to_source', 'under way: left to finish')
        self.assertEqual((status(before), status(person)), ('queued', 'queued'), 'not this run\'s')
        self.assertTrue(AuditLog.objects.filter(object_type='mission.mission', action='cancel',
                                                object_id=str(made['queued'].pk)).exists())

    def test_not_the_missions_of_a_later_run_on_the_same_floor(self):
        ended = SimRun.objects.create(scenario=self.scenario, scenario_sha256='x', seed=1, speed=1, duration_s=60,
                                      status='failed', started_at=timezone.now() - timedelta(minutes=5))
        SimRun.objects.create(scenario=self.scenario, scenario_sha256='x', seed=1, speed=1, duration_s=60,
                              status='running', started_at=timezone.now() - timedelta(minutes=1))
        old = self.ask(via=Mission.Via.SIMULATOR, now=timezone.now() - timedelta(minutes=3))
        new = self.ask(via=Mission.Via.SIMULATOR)
        self.assertEqual(runner.cancel_leftovers(ended), 1)
        self.assertEqual((Mission.objects.get(pk=old.pk).status, Mission.objects.get(pk=new.pk).status),
                         ('cancelled', 'queued'))
