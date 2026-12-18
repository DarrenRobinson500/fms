"""S8 acceptance: an 8-hour simulated day (the charging_day scenario) with no robot below its critical level.

In-process with the simulator, the dispatcher and traffic (harness.py). Each robot's lowest battery is taken
from the simulator's own energy, not from what the FMS was told. The normal suite runs the first two hours;
set FLEET_SOAK=1 for the whole day."""
import os
import unittest
from collections import Counter

from django.test import TestCase, tag

from apps.mission.models import Mission, Status
from apps.sim.scenario import load

from .harness import FleetHarness

SOAK = os.environ.get('FLEET_SOAK') == '1'


class ChargingDayTest(TestCase):

    def run_for(self, seconds):
        scenario, _ = load('charging_day')
        h = FleetHarness(scenario)
        h.run(seconds)
        critical = {m.name: m.charge.critical_pct for m in scenario.robot_models}['Sim small tug']
        lowest = {serial: round(pct, 1) for serial, pct in h.lowest.items()}
        charges = Mission.objects.filter(kind=Mission.Kind.CHARGE)
        by_robot = Counter(charges.filter(status=Status.CLOSED).values_list('robot__serial', flat=True))
        closed = Counter(h.mission_states().values())['closed']
        sim = h.sim.stats()
        if SOAK:
            print(f'\ncharging_day {seconds} s: lowest battery {min(lowest.values())}% ({lowest}); '
                  f'{charges.count()} charges ({dict(by_robot)}); {closed} of {len(h.missions)} missions closed; '
                  f'collisions {sim["collisions"]}')
        self.assertGreaterEqual(min(lowest.values()), critical, lowest)
        self.assertEqual(sim['collisions'], 0, sim['collision_log'])
        return h, by_robot, closed

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_two_hours(self):
        h, by_robot, closed = self.run_for(7200)
        self.assertGreaterEqual(len(by_robot), 4, f'robots should have charged: {by_robot}')
        self.assertGreaterEqual(closed, 150, closed)   # of 180 asked for

    @unittest.skipUnless(SOAK, 'the 8-hour acceptance run: set FLEET_SOAK=1')
    def test_eight_hours(self):
        h, by_robot, closed = self.run_for(8 * 3600)
        self.assertEqual(len(by_robot), 8, f'every robot should have charged: {by_robot}')
        self.assertGreaterEqual(closed, 650, closed)   # of 720
