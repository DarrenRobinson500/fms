"""Runs (CONVENTIONS 116): which missions share a robot from one source, and in which order they are dropped."""
from django.test import SimpleTestCase

from apps.mission.allocator import INF
from apps.mission.runs import Stop, fill, plan

# Stations on a straight corridor: the source S at 0, the others at their x (metres), a robot doing 1 m/s.
X = {'S': 0, 'A': 10, 'B': 20, 'C': 30, 'D': 40, 'E': 50, 'F': 60, 'G': 70, 'W': -100, 'Z': None}
H = 5.0   # a pick or a drop


def seconds(a, b):
    if X[a] is None or X[b] is None:
        return INF
    return abs(X[a] - X[b])


def stop(i, node, **kw):
    return Stop(id=i, node=node, **kw)


class PlanTest(SimpleTestCase):

    def test_drops_in_the_order_the_robot_passes_them(self):
        run = plan([stop(1, 'B'), stop(2, 'A')], to_source_s=0, source='S', seconds=seconds, handling_s=H)
        self.assertEqual([s.node for s in run.stops], ['A', 'B'])
        self.assertEqual(run.done_s, {2: 2 * H + 10 + H, 1: 2 * H + 20 + 2 * H})

    def test_an_urgent_drop_goes_first_even_out_of_the_way(self):
        run = plan([stop(1, 'A'), stop(2, 'B', priority='emergency')], 0, 'S', seconds, H)
        self.assertEqual([s.id for s in run.stops], [2, 1])

    def test_a_hard_window_is_kept_or_there_is_no_run(self):
        tight = stop(1, 'B', latest_s=2 * H + 20 + H, hard=True)   # only if B is dropped first
        run = plan([tight, stop(2, 'A')], 0, 'S', seconds, H)
        self.assertEqual([s.id for s in run.stops], [1, 2])
        self.assertIsNone(plan([stop(1, 'B', latest_s=10, hard=True)], 0, 'S', seconds, H))

    def test_loaded_missions_need_no_pick(self):
        run = plan([stop(1, 'A')], 0, 'S', seconds, H, loaded={1})
        self.assertEqual(run.done_s[1], 10 + H)

    def test_unreachable_is_no_run(self):
        self.assertIsNone(plan([stop(1, 'Z')], 0, 'S', seconds, H))

    def test_beyond_exact_the_cheapest_insertion(self):
        stops = [stop(i, n) for i, n in enumerate('GDAFBEC')]
        run = plan(stops, 0, 'S', seconds, H)
        self.assertEqual([s.node for s in run.stops], list('ABCDEFG'))


class FillTest(SimpleTestCase):

    def test_missions_the_same_way_share_the_robot(self):
        run = fill(stop(1, 'B'), [stop(2, 'A'), stop(3, 'C')], compartments=3, payload_kg=0, to_source_s=0,
                   source='S', seconds=seconds, handling_s=H)
        self.assertEqual([s.id for s in run.stops], [2, 1, 3])

    def test_one_the_other_way_is_left_for_another_robot(self):
        run = fill(stop(1, 'B'), [stop(2, 'W')], 3, 0, 0, 'S', seconds, H)
        self.assertEqual([s.id for s in run.stops], [1])

    def test_no_more_than_the_compartments_and_the_payload(self):
        others = [stop(2, 'A'), stop(3, 'C'), stop(4, 'D')]
        self.assertEqual(len(fill(stop(1, 'B'), others, 2, 0, 0, 'S', seconds, H).stops), 2)
        heavy = [stop(2, 'A', mass_kg=60), stop(3, 'C', mass_kg=30)]
        run = fill(stop(1, 'B', mass_kg=50), heavy, 4, 100, 0, 'S', seconds, H)
        self.assertEqual(sorted(s.id for s in run.stops), [1, 3])

    def test_not_if_it_would_break_a_hard_window(self):
        anchor = stop(1, 'A', latest_s=H + 10 + H, hard=True)   # no second pick allowed before it
        run = fill(anchor, [stop(2, 'A')], 3, 0, 0, 'S', seconds, H)
        self.assertEqual([s.id for s in run.stops], [1])

    def test_the_most_urgent_candidates_first(self):
        run = fill(stop(1, 'B'), [stop(2, 'A'), stop(3, 'C', priority='high')], 2, 0, 0, 'S', seconds, H)
        self.assertEqual(sorted(s.id for s in run.stops), [1, 3])

    def test_not_if_the_battery_will_not_do_it(self):
        run = fill(stop(1, 'B'), [stop(2, 'C')], 3, 0, 0, 'S', seconds, H, enough=lambda r: r.robot_s < 40)
        self.assertEqual([s.id for s in run.stops], [1])
