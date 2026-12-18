"""A fleet stop with work under way, in-process with the simulator, the dispatcher and traffic (the mission
harness): every robot stops, nothing is taken from its robot or requeued while stopped, no new work goes out,
and after resuming every mission completes."""
import math

from django.db.models import Q
from django.test import TestCase, tag

from apps.mission.models import StatusLog
from apps.mission.tests.harness import FleetHarness
from apps.mission.tests.helpers import scenario
from apps.mission.tests.test_dispatch import all_ended


class FleetStopWithWorkUnderWayTest(TestCase):

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_robots_stop_hold_their_missions_and_finish_them_after_resuming(self):
        h = FleetHarness(scenario(missions=None))
        h.run(120)
        moving = sum(r.v > 0.05 for r in h.sim.robots.values())
        self.assertGreater(moving, 3, 'the test needs robots on the move')
        h.fleet_stop()
        h.run(3)   # braking
        where = {s: (r.x, r.y) for s, r in h.sim.robots.items()}
        sent_before, last_log = len(h.sent), StatusLog.objects.order_by('-id').values_list('id', flat=True).first()
        h.run(60)
        for serial, robot in h.sim.robots.items():
            self.assertLess(math.dist(where[serial], (robot.x, robot.y)), 0.01, f'{serial} moved while stopped')
            self.assertTrue(robot.paused, serial)
        self.assertFalse([m for m in h.sent[sent_before:] if m[2] == 'order'], 'an order went out while stopped')
        arrivals = Q(to_status__in=['requested', 'validated']) | Q(from_status='validated', to_status='queued')
        changed = StatusLog.objects.filter(id__gt=last_log).exclude(arrivals)
        self.assertFalse(changed.exists(), 'a mission was assigned, taken from its robot or moved on while stopped')
        h.resume()
        self.assertTrue(h.run(3600, until=all_ended), h.mission_states())
        self.assertEqual(set(h.mission_states().values()), {'closed'})
