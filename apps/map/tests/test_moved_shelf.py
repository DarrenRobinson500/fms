"""S9 acceptance: the moved shelf (scenarios/moved_shelf.yaml) gives a semi-static block, then a static
proposal; approved, the new map reaches each robot only when it is idle.

Run in-process with the real dispatcher, traffic and simulator (apps.mission.tests.harness). The normal suite
shortens the static test's 24 hours to 30 minutes; with FLEET_SOAK=1 the whole 26-hour day runs on the
spec's defaults."""
import os
import unittest

from django.test import TestCase, override_settings, tag

from apps.core.tests.helpers import make_user
from apps.map import change_services
from apps.map.models import MapChange
from apps.mission import routing
from apps.mission.models import Mission
from apps.mission.tests.harness import FleetHarness
from apps.robot.models import Robot
from apps.sim.scenario import load


def first_change():
    return MapChange.objects.filter(kind='obstacle').order_by('pk').first()


class MovedShelfTest(TestCase):

    def check(self, h, static_by_s):
        # Placed at 600 s: seen, but one pass is not enough to act on.
        h.run(900)
        change = first_change()
        self.assertIsNotNone(change, 'robots passing reported the shelf')
        self.assertAlmostEqual(change.x_m, 4.0, delta=0.3)
        self.assertAlmostEqual(change.y_m, 10.25, delta=0.3)
        # Semi-static: two passes at least ten minutes apart; the store corridor is closed to the tugs.
        h.run(900, until=lambda h: first_change().klass == 'semi_static')
        change = first_change()
        self.assertEqual((change.klass, change.status), ('semi_static', 'blocking'))
        self.assertGreaterEqual(change.last_seen.timestamp() - change.first_seen.timestamp(), 600)
        [[a, b, left]] = change.edges
        self.assertEqual((a, b), ('G01', 'ST'))
        self.assertLess(left, 0.9, 'too narrow for the tug')
        robot = Robot.objects.select_related('model').first()
        r = routing.routes(h.version, robot.model, h.dispatcher.map_changes.narrowed[h.version.floor_id])
        self.assertFalse(r.graph.has_edge('G01', 'ST'))
        # Static: three passes by two robots, consistent, over the static span: proposed, not approved.
        h.run(static_by_s, until=lambda h: first_change().klass == 'static')
        change = first_change()
        self.assertEqual((change.klass, change.status), ('static', 'proposed'))
        self.assertGreaterEqual(len(change.robots), 2)
        self.assertGreaterEqual(change.evidence.count(), 3)
        self.assertEqual(MapChange.objects.filter(status='approved').count(), 0, 'never approved by itself')
        # Approved: a new version without the corridor; each robot gets it when idle, and takes it.
        user, _ = make_user(functions=['SITE_ADMIN'])
        with self.assertRaises(change_services.ChangeError):   # the store becomes unreachable: a warning
            change_services.approve(user, change)
        version, _ = change_services.approve(user, change, acknowledge_warnings=True)
        self.assertEqual(version.number, h.version.number + 1)
        self.assertFalse(version.edges.filter(from_node__key='G01', to_node__key='ST').exists())
        h.run(1200, until=lambda h: all(r.map_id == version.vda_map_id for r in h.sim.robots.values()))
        self.assertEqual({r.map_id for r in h.sim.robots.values()}, {version.vda_map_id})
        self.assertTrue(h.map_sent)
        self.assertFalse([s for s in h.map_sent if s[2]], 'a map was sent to a robot that was busy')
        self.assertEqual(set(Robot.objects.values_list('current_map_version', flat=True)), {version.pk})
        # Work goes on, on the new map.
        before = Mission.objects.filter(status='closed', kind='transport').count()
        h.run(900)
        self.assertGreater(Mission.objects.filter(status='closed', kind='transport').count(), before)
        self.assertEqual(h.sim.collisions, [])

    @override_settings(FLEET_MAP_CHANGES={'static_s': 1800})
    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_shelf_with_a_short_static_span(self):
        self.check(FleetHarness(load('moved_shelf')[0]), static_by_s=3600)

    @unittest.skipUnless(os.environ.get('FLEET_SOAK'), 'set FLEET_SOAK=1 for the 26-hour day')
    def test_shelf_over_a_day_on_the_defaults(self):
        self.check(FleetHarness(load('moved_shelf')[0]), static_by_s=26 * 3600)
