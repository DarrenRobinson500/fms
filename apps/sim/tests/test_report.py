"""The run report (apps.sim.report): empty-floor times as the simulator drives, and congestion measured per path."""
import math

from django.test import SimpleTestCase, TestCase, tag
from rest_framework.test import APITestCase

from apps.core.tests.helpers import ApiMixin, make_user
from apps.mission.tests.harness import FleetHarness
from apps.sim import report
from apps.sim.models import SimRun, SimScenario
from apps.sim.scenario import load
from apps.sim.sync import sync


class EmptyFloorTest(SimpleTestCase):

    def test_a_straight_run_accelerates_cruises_and_brakes(self):
        # 10 m at 1 m/s with 0.5 m/s²: 2 s up (1 m), 8 s at speed, 2 s down (1 m).
        self.assertAlmostEqual(report.empty_floor_seconds([(0, 0), (10, 0)], [1.0], 0.5, 1.0), 12.0, delta=0.15)

    def test_nodes_in_a_line_are_driven_through_without_stopping(self):
        straight = report.empty_floor_seconds([(0, 0), (5, 0), (10, 0)], [1.0, 1.0], 0.5, 1.0)
        self.assertAlmostEqual(straight, 12.0, delta=0.15)

    def test_a_corner_means_stopping_and_turning_on_the_spot(self):
        corner = report.empty_floor_seconds([(0, 0), (5, 0), (5, 5)], [1.0, 1.0], 0.5, 1.0)
        self.assertAlmostEqual(corner, 2 * 7.0 + math.pi / 2, delta=0.2)

    def test_leaving_a_dead_end_starts_with_a_half_turn(self):
        out = report.empty_floor_seconds([(0, 0), (10, 0)], [1.0], 0.5, 1.0, arrivals=[math.pi])   # came in from (10, 0)
        self.assertAlmostEqual(out, 12.0 + math.pi, delta=0.15)
        either = report.empty_floor_seconds([(0, 0), (10, 0)], [1.0], 0.5, 1.0, arrivals=[math.pi, 0.0])
        self.assertAlmostEqual(either, 12.0, delta=0.15, msg='the best way of arriving')

    def test_a_slow_edge_is_driven_at_its_limit(self):
        slow = report.empty_floor_seconds([(0, 0), (10, 0)], [0.5], 0.5, 1.0)
        self.assertAlmostEqual(slow, 1.0 + 19.0 + 1.0, delta=0.15)


def crossing(robots, seconds):
    sync()
    scenario = load('crossing_paths')[0]
    data = scenario.model_dump()
    if robots == 1:
        data['robots'] = [{'serial': 'XT01', 'model': 'Sim tug 20 kWh', 'node': 'P1'}]
    h = FleetHarness(type(scenario).model_validate(data))
    h.run(seconds)
    run = SimRun.objects.create(scenario=SimScenario.objects.get(name='crossing_paths'), scenario_sha256='x',
                                seed=1, speed=1, duration_s=seconds, status='finished',
                                result={'sim_seconds': seconds, 'robots': robots})
    run.missions.set(h.missions)
    return run


class CongestionTest(TestCase):

    def test_one_robot_alone_loses_next_to_nothing(self):
        out = report.build(crossing(1, 900))
        self.assertEqual(out['robots'], 1)
        self.assertGreater(out['trips'], 8)
        self.assertGreater(out['efficiency'], 0.95, out)
        for row in out['paths']:
            self.assertLess(row['lost_average_s'], 2.0, row)

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_six_robots_lose_time_to_each_other_and_it_shows_per_path(self):
        out = report.build(crossing(6, 900))
        self.assertEqual(out['robots'], 6)
        self.assertLess(out['efficiency'], 0.9, out)
        row = out['paths'][0]   # the worst path first
        self.assertEqual(set(row), {'source', 'destination', 'trips', 'shortest_s', 'average_s', 'longest_s',
                                    'empty_floor_s', 'lost_average_s', 'lost_total_s', 'efficiency'})
        self.assertLessEqual(row['shortest_s'], row['average_s'])
        self.assertLessEqual(row['average_s'], row['longest_s'])
        self.assertEqual(row['lost_total_s'], max(r['lost_total_s'] for r in out['paths']))
        self.assertAlmostEqual(sum(r['lost_total_s'] for r in out['paths']), out['lost_s'], delta=1.0)


class ReportApiTest(ApiMixin, APITestCase):

    def test_the_list_carries_each_runs_totals_and_the_detail_its_paths(self):
        run = crossing(1, 300)
        _, token = make_user(functions=['SITE_ADMIN'])
        self.as_user(token)
        listed = next(r for r in self.client.get('/api/sim/runs/').data if r['id'] == run.pk)
        self.assertEqual((listed['summary']['robots'], listed['summary']['sim_seconds']), (1, 300))
        self.assertNotIn('paths', listed['summary'])
        run.refresh_from_db()
        self.assertIn('report', run.result, 'an ended run keeps its totals')
        detail = self.client.get(f'/api/sim/runs/{run.pk}/report/').data
        self.assertEqual(detail['trips'], sum(r['trips'] for r in detail['paths']))
