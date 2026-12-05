"""S10 acceptance: KPIs match simulator ground truth for a seeded run.

The simulator, the dispatcher and traffic run in one process (apps/mission/tests/harness.py), with robot_event
written as the bridge writes it. The KPIs are then worked out from the FMS's records only (apps.telemetry.kpis)
and set against what the simulator itself measured (apps.sim.agent truth): how far each robot drove, how long it
charged and was faulted, and when each drop really finished. The tolerances are what the FMS cannot see: its
status log is written on fleetcore's one-second tick, a robot's last report may be up to a snapshot interval
(10 s) before the run ends, positions are reported at nodes and on changes (corners are cut by the robots'
lanes), and the watchdog takes 2.5 s to call a silent robot offline."""
import os
from datetime import date

from django.test import TestCase

from apps.mission.models import Mission
from apps.sim.scenario import load
from apps.telemetry.kpis import compute, percentile

from apps.mission.tests.harness import FleetHarness

DAY = date(2026, 1, 1)   # the harness starts at 2026-01-01T00:00Z: 11:00 in Sydney, so a run stays in one day


def run(name, seconds):
    scenario, _ = load(name)
    h = FleetHarness(scenario, record_events=True)
    h.run(seconds)
    values = {k: v for k, (v, _) in compute(h.version.floor, DAY).items()}
    truth = h.sim.truth()
    if os.environ.get('FLEET_SHOW_KPIS') == '1':
        robots = truth['robots'].values()
        print(f'\n{name}: KPIs {values}\ntruth: drops {sum(len(r["drops"]) for r in robots)}, '
              f'km {sum(r["distance_m"] for r in robots) / 1000:.3f}, '
              f'charging_s {sum(r["charging_s"] for r in robots):.0f}, fatal_s {sum(r["fatal_s"] for r in robots):.1f}, '
              f'faults {sum(r["faults"] for r in robots)}, robot_h {len(truth["robots"]) * truth["sim_seconds"] / 3600:.3f}')
    return h, values, truth


class TransportDayTest(TestCase):
    """Two hours of the charging_day scenario: eight tugs, a delivery asked for every 40 s, charging."""

    @classmethod
    def setUpTestData(cls):
        cls.h, cls.kpi, cls.truth = run('charging_day', 7200)
        robots = cls.truth['robots'].values()
        cls.robot_s = len(cls.truth['robots']) * cls.truth['sim_seconds']
        requested = {m.pk: m.requested_at.timestamp() for m in Mission.objects.filter(pk__in=cls.h.missions)}
        cls.drops = sorted((at, int(action.split('-')[0][1:])) for r in robots for at, action in r['drops'])
        cls.delivery_s = [at - requested[pk] for at, pk in cls.drops]

    def test_the_run_did_real_work(self):
        self.assertGreater(len(self.drops), 100)
        self.assertGreater(self.truth['robots']['CT01']['charging_s'] + self.truth['robots']['CT08']['charging_s'], 60)

    def test_deliveries(self):
        # A drop finishing in the run's last second is logged on the next tick, after the run.
        self.assertLessEqual(len(self.drops) - self.kpi['transport_delivered'], 1)
        self.assertGreaterEqual(len(self.drops), self.kpi['transport_delivered'])

    def test_time_to_deliver(self):
        for q, name in ((50, 'transport_delivery_median_s'), (95, 'transport_delivery_p95_s')):
            self.assertAlmostEqual(self.kpi[name], percentile(self.delivery_s, q), delta=1.5, msg=name)

    def test_robot_hours_and_deliveries_per_robot_hour(self):
        self.assertAlmostEqual(self.kpi['fleet_robot_hours'], self.robot_s / 3600, delta=8 * 11 / 3600)
        truth = len(self.drops) / (self.robot_s / 3600)
        self.assertAlmostEqual(self.kpi['transport_per_robot_hour'], truth, delta=0.01 * truth)

    def test_distance(self):
        truth_km = sum(r['distance_m'] for r in self.truth['robots'].values()) / 1000
        self.assertAlmostEqual(self.kpi['fleet_distance_km'], truth_km, delta=0.02 * truth_km)

    def test_charging_time(self):
        truth = 100 * sum(r['charging_s'] for r in self.truth['robots'].values()) / self.robot_s
        self.assertAlmostEqual(self.kpi['fleet_charging_pct'], truth, delta=0.5)

    def test_availability_and_faults(self):
        truth = 100 * (1 - sum(r['fatal_s'] for r in self.truth['robots'].values()) / self.robot_s)
        self.assertAlmostEqual(self.kpi['fleet_availability_pct'], truth, delta=0.5)
        self.assertEqual(self.kpi['fleet_faults'], sum(r['faults'] for r in self.truth['robots'].values()))

    def test_utilisation_is_a_share_of_available_time(self):
        self.assertGreater(self.kpi['fleet_utilisation_pct'], 20)
        self.assertLessEqual(self.kpi['fleet_utilisation_pct'], 100)


class FaultsTest(TestCase):
    """faults_and_changes: a tug bumps something (a FATAL error for 5 s), then loses its link for 8 s."""

    @classmethod
    def setUpTestData(cls):
        cls.h, cls.kpi, cls.truth = run('faults_and_changes', 150)

    def test_faults_and_time_to_recover(self):
        tug = self.truth['robots']['TUG01']
        self.assertEqual(tug['faults'], 1)
        self.assertEqual(self.kpi['fleet_faults'], 1)
        self.assertAlmostEqual(self.kpi['fleet_recover_mean_s'], tug['fatal_s'], delta=1.0)

    def test_availability_counts_the_fault_and_the_lost_link(self):
        robot_s = 2 * self.truth['sim_seconds']
        lost = sum(r['fatal_s'] for r in self.truth['robots'].values()) + 8   # the link is down for 8 s
        truth = 100 * (1 - lost / robot_s)
        # The watchdog calls the tug offline 2.5 s into the 8 s; its last report may come 10 s before the end.
        self.assertAlmostEqual(self.kpi['fleet_availability_pct'], truth, delta=100 * 13 / robot_s)
        self.assertLess(self.kpi['fleet_availability_pct'], 100 * (1 - 5 / robot_s))
