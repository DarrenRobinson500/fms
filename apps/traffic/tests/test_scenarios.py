"""S6 acceptance: the crossing-paths and narrow-corridor scenarios run with no collisions (the simulator
referees every pair of robots each step) and no deadlock left unresolved.

The normal suite runs the first half hour of each. The acceptance runs are the full 8 simulated hours, about
ten minutes of wall time together: set FLEET_SOAK=1 to run them."""
import os
import unittest
from collections import Counter
from datetime import timedelta

from django.test import TestCase, tag

from apps.mission.tests.harness import FleetHarness
from apps.sim.scenario import load
from apps.traffic.manager import UNRESOLVED_ALERT_S
from apps.traffic.models import Deadlock

SOAK = os.environ.get('FLEET_SOAK') == '1'


class ScenarioRun:
    name = ''
    least_closed_per_hour = 0

    def run_for(self, seconds):
        scenario, _ = load(self.name)
        h = FleetHarness(scenario)
        h.run(seconds)
        sim, traffic = h.sim.stats(), h.traffic.stats
        self.assertEqual(sim['collisions'], 0, sim['collision_log'])
        self.assertEqual(traffic['unresolved_alerts'], 0, traffic)
        # Any deadlock found long enough ago has been resolved: none is left standing.
        cutoff = Deadlock.objects.order_by('-detected_at').values_list('detected_at', flat=True).first()
        if cutoff is not None:
            settled = Deadlock.objects.filter(detected_at__lt=cutoff - timedelta(seconds=UNRESOLVED_ALERT_S))
            self.assertFalse(settled.filter(resolved_at__isnull=True).exists())
        closed = Counter(h.mission_states().values())['closed']
        if SOAK:   # the acceptance record
            print(f'\n{self.name} {seconds} s: {closed} of {len(h.missions)} missions closed; traffic {traffic}; '
                  f'collisions {sim["collisions"]}')
        self.assertGreaterEqual(closed, self.least_closed_per_hour * seconds / 3600, (closed, traffic))
        return h


class CrossingPathsTest(ScenarioRun, TestCase):
    name = 'crossing_paths'
    least_closed_per_hour = 80   # of 120 asked for an hour

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_half_an_hour(self):
        self.run_for(1800)

    @unittest.skipUnless(SOAK, 'the 8-hour acceptance run: set FLEET_SOAK=1')
    def test_eight_hours(self):
        self.run_for(8 * 3600)


class NarrowCorridorTest(ScenarioRun, TestCase):
    name = 'narrow_corridor'
    least_closed_per_hour = 45   # of 60 asked for an hour

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_half_an_hour(self):
        self.run_for(1800)

    @unittest.skipUnless(SOAK, 'the 8-hour acceptance run: set FLEET_SOAK=1')
    def test_eight_hours(self):
        self.run_for(8 * 3600)
