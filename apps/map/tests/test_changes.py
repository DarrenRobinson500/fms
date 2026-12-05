"""Map changes (S9, FMS spec 5.2) on the moved_shelf floor, fed reports directly: clustering, passes, each
class on the spec's default thresholds, seeing a place clear, people's decisions, and the dynamic layer."""
from types import SimpleNamespace

from django.test import TestCase, override_settings

from apps.core.tests.helpers import make_user
from apps.fleet.models import Alert
from apps.map import change_services
from apps.map.changes import FloorEdges, MapChanges
from apps.map.models import MapChange, MapEdgeSeen
from apps.mission import routing
from apps.robot.live import robot_key
from apps.sim.scenario import load
from apps.sim.setup import prepare

T0 = 1_800_000_000.0
DAY = 86400.0


def report(x, y, kind='obstacle', extent=0.5, confidence=0.8):
    return {'geometry': {'type': 'Point', 'coordinates': [x, y]}, 'kind': kind, 'extentM': extent,
            'confidence': confidence}


class World:
    """The moved_shelf floor and its three robots, with views as the dispatcher builds them."""

    def __init__(self):
        routing.forget()
        self.version, self.robots = prepare(load('moved_shelf')[0])
        self.engine = MapChanges()
        self.where = {s: (30.0, 30.0) for s in self.robots}   # off the floor: seeing nothing

    def views(self):
        return {r.pk: SimpleNamespace(robot=r, key=robot_key(r.manufacturer, r.serial), version=self.version,
                                      stale='', live={'x': self.where[s][0], 'y': self.where[s][1], 'online': True})
                for s, r in self.robots.items()}

    def step(self, now, *reports):
        """reports: (serial, candidate)."""
        self.engine.step(now, self.views(), [(robot_key('fleetsim', s), c) for s, c in reports])

    def passing(self, serial, start, seconds=10, x=4.0, y=10.25, **kw):
        """A robot beside the shelf for `seconds`, reporting it each second, then gone."""
        self.where[serial] = (3.0, 12.0)
        for i in range(seconds):
            self.step(start + i, (serial, report(x, y, **kw)))
        self.where[serial] = (30.0, 30.0)
        self.step(start + seconds)


def change():
    return MapChange.objects.order_by('pk').last()


class ClassificationTest(TestCase):

    def setUp(self):
        self.w = World()

    def test_reports_close_together_are_one_change_counted_in_passes(self):
        w = self.w
        w.passing('MS01', T0)
        w.passing('MS01', T0 + 15, x=4.3)   # within the pass gap: the same pass
        w.passing('MS02', T0 + 100)
        c = change()
        self.assertEqual(MapChange.objects.count(), 1)
        self.assertEqual((c.passes, sorted(c.robots), c.sightings), (2, ['MS01', 'MS02'], 30))
        self.assertEqual(c.evidence.count(), 2)
        self.assertEqual((c.klass, c.status), ('pending', 'watching'))

    def test_something_seen_clear_within_a_minute_is_transient(self):
        w = self.w
        w.passing('MS01', T0, seconds=3)
        w.where['MS01'] = (3.0, 12.0)   # still looking at the place: nothing there
        for i in range(8):
            w.step(T0 + 4 + i)
        c = change()
        self.assertEqual((c.klass, c.status), ('transient', 'ignored'))

    def test_nobody_looking_is_not_evidence_either_way(self):
        w = self.w
        w.passing('MS01', T0)
        w.step(T0 + 3600)
        self.assertEqual(change().status, 'watching')
        w.step(T0 + 2 * DAY)
        self.assertEqual((change().status, change().reason), ('ignored', 'not seen again for a day'))

    def test_two_passes_ten_minutes_apart_block_the_corridor_until_seen_clear(self):
        w = self.w
        w.passing('MS01', T0)
        w.passing('MS02', T0 + 300)
        self.assertEqual(change().klass, 'pending', 'five minutes is not enough')
        w.passing('MS01', T0 + 620)
        c = change()
        self.assertEqual((c.klass, c.status), ('semi_static', 'blocking'))
        self.assertEqual([e[:2] for e in c.edges], [['G01', 'ST']])
        floor = self.w.version.floor_id
        self.assertEqual({(a, b) for a, b, _ in w.engine.narrowed[floor]}, {('G01', 'ST')})
        # Seen clear: a robot has the place in view for five seconds without reporting it.
        w.where['MS03'] = (3.0, 12.0)
        for i in range(6):
            w.step(T0 + 700 + i)
        c = change()
        self.assertEqual(c.status, 'cleared')
        self.assertIn('seen clear by', c.reason)
        self.assertEqual(w.engine.narrowed, {})

    def test_static_needs_two_robots_three_passes_a_day_apart_in_the_same_place(self):
        w = self.w
        w.passing('MS01', T0)
        w.passing('MS01', T0 + 700)
        w.passing('MS01', T0 + DAY + 10)
        self.assertEqual(change().klass, 'semi_static', 'one robot only')
        w.passing('MS02', T0 + DAY + 100)
        c = change()
        self.assertEqual((c.klass, c.status), ('static', 'proposed'))
        self.assertIsNotNone(c.proposed_at)
        alert = Alert.objects.get(key=f'map_change:{c.pk}')
        self.assertIn('proposed', alert.message)

    @override_settings(FLEET_MAP_CHANGES={'cluster_m': 2.0})   # so its reports stay one change
    def test_a_change_that_moves_about_is_not_proposed(self):
        w = self.w
        w.passing('MS01', T0, x=3.4)
        w.passing('MS02', T0 + 700, x=4.6)
        w.passing('MS01', T0 + DAY + 10, x=3.4)
        w.passing('MS02', T0 + DAY + 100, x=4.6)
        self.assertEqual(change().klass, 'semi_static', 'its passes are more than 0.5 m apart')

    def test_a_hazard_closes_its_edges_at_once_until_a_person_clears_it(self):
        w = self.w
        w.where['MS01'] = (3.0, 12.0)
        w.step(T0, ('MS01', report(4.0, 10.25, kind='hazard', extent=0.2)))
        c = change()
        self.assertEqual((c.klass, c.status), ('hazard', 'blocking'))
        self.assertEqual(c.edges, [['G01', 'ST', 0.0]])
        alert = Alert.objects.get(key=f'map_change:{c.pk}')
        self.assertEqual(alert.severity, 'critical')
        for i in range(10):   # in view and not reported: still closed, a spill is a person's to clear
            w.step(T0 + 1 + i)
        self.assertEqual(change().status, 'blocking')
        user, _ = make_user(functions=['SITE_ADMIN'])
        change_services.clear(user, c, 'mopped up')
        w.step(T0 + 20)
        self.assertEqual(w.engine.narrowed, {})
        alert.refresh_from_db()
        self.assertIsNotNone(alert.cleared_at)

    def test_poor_localisation_on_three_passes_is_an_alert(self):
        w = self.w
        for k in range(3):
            w.passing('MS01', T0 + 100 * k, kind='localisation', extent=2.0)
        c = change()
        self.assertEqual(c.klass, 'localisation')
        self.assertIn('re-survey', Alert.objects.get(key=f'map_change:{c.pk}').message)

    def test_a_persons_decision_is_not_overwritten_by_what_robots_report(self):
        w = self.w
        w.passing('MS01', T0)
        w.passing('MS01', T0 + 700)
        c = change()
        user, _ = make_user(functions=['SITE_ADMIN'])
        change_services.clear(user, c, 'moved back')
        w.where['MS01'] = (3.0, 12.0)
        w.step(T0 + 800, ('MS01', report(4.0, 10.25)))   # still reported: a new change, not the old one reopened
        c.refresh_from_db()
        self.assertEqual(c.status, 'cleared')
        self.assertEqual(MapChange.objects.count(), 2)

    def test_edges_in_view_are_counted_observed(self):
        w = self.w
        w.where['MS01'] = (2.0, 12.0)   # at West 2
        w.engine._seen_saved_at = -1e18
        w.step(T0)
        seen = {(s.a, s.b) for s in MapEdgeSeen.objects.filter(floor_id=w.version.floor_id)}
        self.assertIn(('G01', 'S_W1'), seen)
        self.assertNotIn(('G21', 'S_E1'), seen)


class NarrowingTest(TestCase):

    def test_width_left_beside_an_obstacle(self):
        e = FloorEdges(1, [(('A', 'B'), (0.0, 0.0), (10.0, 0.0), 2.0)])
        self.assertEqual(e.narrowed_by(5, 0, 0.5), [['A', 'B', 0.5]])        # in the middle
        self.assertEqual(e.narrowed_by(5, 0.8, 0.5), [['A', 'B', 1.3]])      # to one side
        self.assertEqual(e.narrowed_by(5, 1.6, 0.5), [])                     # clear of it
        self.assertEqual(e.narrowed_by(5, 0, 2.0), [['A', 'B', 0.0]])        # wider than the aisle

    def test_routes_leave_out_only_the_edges_too_narrow_for_the_model(self):
        routing.forget()
        version, robots = prepare(load('moved_shelf')[0])
        model = next(iter(robots.values())).model
        layer = frozenset({('G01', 'G01_11', 1.0), ('G01', 'ST', 0.5)})
        r = routing.routes(version, model, layer)
        self.assertTrue(r.graph.has_edge('G01', 'G01_11'), '1.0 m left: the tug fits (0.9 m)')
        self.assertFalse(r.graph.has_edge('G01', 'ST') or r.graph.has_edge('ST', 'G01'))
        self.assertTrue(routing.routes(version, model).graph.has_edge('G01', 'ST'), 'the version is unchanged')
