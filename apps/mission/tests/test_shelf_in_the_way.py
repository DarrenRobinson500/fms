"""A shelf moved for good into a corridor robots are using (the week's level 1, the first 7-day run): the robot
stopped in front of it is turned back once it has been there ten minutes, the corridor is closed to routing, and
the floor carries on (CONVENTIONS 120)."""
from datetime import datetime, timezone

from django.test import TestCase, tag

from apps.map.models import MapChange
from apps.mission.models import Mission, Status
from apps.sim.scenario import load

from .harness import FleetHarness

FINISHED = (Status.CLOSED, Status.FAILED, Status.CANCELLED, Status.REJECTED)


class ShelfInTheWayTest(TestCase):

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_the_floor_carries_on_round_a_shelf_moved_into_a_corridor(self):
        scenario = load('week_level1')[0]
        shelf = next(s for s in scenario.script if s.obstacle and s.obstacle.name == 'moved_shelf')
        scenario = scenario.model_copy(update={'script': [shelf.model_copy(update={'at': 300})]})
        h = FleetHarness(scenario)
        h.run(3 * 3600)
        blocking = MapChange.objects.filter(status=MapChange.Status.BLOCKING, klass=MapChange.Class.SEMI_STATIC)
        self.assertTrue(any(abs(c.x_m - 20) < 1.5 and abs(c.y_m - 20) < 1.5 for c in blocking),
                        list(MapChange.objects.values('klass', 'status', 'x_m', 'y_m', 'passes')))
        states = h.mission_states()
        cutoff = datetime.fromtimestamp(h.now - 3600, timezone.utc)
        old = Mission.objects.filter(pk__in=h.missions, requested_at__lt=cutoff).values_list('pk', flat=True)
        self.assertFalse({pk: states[pk] for pk in old if states[pk] not in FINISHED})
        critical = scenario.robot_models[0].charge.critical_pct
        self.assertGreaterEqual(min(h.lowest.values()), critical, h.lowest)
        self.assertEqual(h.sim.stats()['collisions'], 0)
