"""Traffic management (S6): reservations keep robots apart (the simulator referees: no outlines overlap),
corridors take one robot at a time in priority then arrival order, deadlocks are found and resolved, an idle
robot in the way is moved aside, an offline robot keeps what it holds until an operator releases it, and no
robot is ever released more than it has reserved."""
from django.test import TestCase

from apps.traffic.manager import Plan, Traffic
from apps.traffic.models import Deadlock, TrafficLock

from .helpers import AISLE, CORRIDOR, arrived, collisions, go, key, world


class DeadlockTest(TestCase):

    def test_robots_meeting_head_on_are_untangled_by_a_passing_place(self):
        # T1 goes east, T2 west, on the same aisle. T2 (higher priority) reserves first and reaches M; T1, at L,
        # waits for M, and T2 waits for L. T1 has nowhere to go off T2's way, so T2 steps into X and T1 passes.
        h = world(AISLE, {'T1': 'L', 'T2': 'R'})
        go(h, 'T1', ['L', 'M', 'R', 'B'], priority='low')
        go(h, 'T2', ['R', 'M', 'L', 'A'])
        done = h.run(300, until=lambda h: arrived(h, ('T1', 'B'), ('T2', 'A')))
        self.assertTrue(done, h.traffic.snapshot(h.now)['robots'])
        self.assertEqual(collisions(h), 0)
        row = Deadlock.objects.get()
        self.assertEqual((sorted(row.robots), row.victim.serial, row.action, row.detail['to']),
                         (['T1', 'T2'], 'T2', 'passing_place', 'X'))
        self.assertIsNotNone(row.resolved_at)
        self.assertEqual((h.traffic.stats['deadlocks'], h.traffic.stats['resolved']), (1, 1))


class CorridorTest(TestCase):

    def grants(self):
        return list(TrafficLock.objects.order_by('granted_at', 'id').values_list('robot__serial', 'granted_at',
                                                                                 'released_at'))

    def test_one_robot_in_a_corridor_at_a_time_first_come_first_served(self):
        h = world(CORRIDOR, {'W': 'W1', 'E': 'E1'})
        go(h, 'W', ['W1', 'WC', 'K1', 'K2', 'EC', 'E2'], at=h.now - 1)   # asked for first
        go(h, 'E', ['E1', 'EC', 'K2', 'K1', 'WC', 'W2'])
        self.assertTrue(h.run(300, until=lambda h: arrived(h, ('W', 'E2'), ('E', 'W2'))))
        self.assertEqual(collisions(h), 0)
        (first, _, first_out), (second, second_in, _) = self.grants()
        self.assertEqual((first, second), ('W', 'E'))
        self.assertLessEqual(first_out, second_in)   # never both in it

    def test_priority_comes_before_arrival(self):
        h = world(CORRIDOR, {'W': 'W1', 'E': 'E1'})
        go(h, 'W', ['W1', 'WC', 'K1', 'K2', 'EC', 'E2'], at=h.now - 1)
        go(h, 'E', ['E1', 'EC', 'K2', 'K1', 'WC', 'W2'], priority='high')
        self.assertTrue(h.run(300, until=lambda h: arrived(h, ('W', 'E2'), ('E', 'W2'))))
        self.assertEqual([g[0] for g in self.grants()], ['E', 'W'])
        self.assertEqual(collisions(h), 0)


class NudgeTest(TestCase):

    def test_an_idle_robot_in_the_way_moves_aside(self):
        h = world(AISLE, {'T1': 'A', 'IDLE': 'M'})
        go(h, 'T1', ['A', 'L', 'M', 'R', 'B'])
        self.assertTrue(h.run(300, until=lambda h: arrived(h, ('T1', 'B'))), h.traffic.snapshot(h.now)['robots'])
        self.assertGreaterEqual(h.traffic.stats['nudges'], 1)
        self.assertEqual(collisions(h), 0)


class LostLinkTest(TestCase):

    def test_an_offline_robot_keeps_its_reservations_until_an_operator_releases_them(self):
        h = world(AISLE, {'T1': 'L', 'T2': 'A'})
        go(h, 'T1', ['L', 'M', 'R', 'B'])
        h.run(1)
        t1, held = key('T1'), set(h.traffic.held[key('T1')])
        self.assertIn(f'{h.version.floor_id}|n:M', held)
        # T1's link is lost: the FMS hears nothing more from it (the robot itself drives on in the simulator).
        last_heard, live_view = h.live_view()[t1], h.live_view
        h.live_view = lambda: {**live_view(), t1: {**last_heard, 'online': False}}
        go(h, 'T2', ['A', 'L', 'M'])
        h.run(20)
        self.assertEqual(h.traffic.held[t1], held)          # T1 keeps all it held
        self.assertEqual(h.traffic.waits[key('T2')][0], t1)  # and T2 waits for it
        h.traffic.release(t1, h.now)
        floor = h.version.floor_id
        self.assertEqual(h.traffic.held[t1], {f'{floor}|n:{n}' for n in h.traffic.last_occupied[t1]})
        self.assertIsNotNone(h.traffic.plans[t1].cancelled_at)


class ReleaseRuleTest(TestCase):

    def test_no_robot_is_released_a_node_it_has_not_reserved(self):
        """Rule 4, checked on every order and update traffic sends, through crossings, a corridor wait and a
        deadlock."""
        h = world(AISLE, {'T1': 'L', 'T2': 'R', 'T3': 'A'})
        step, floor, checked = h.traffic.step, h.version.floor_id, []

        def checked_step(now, live=None):
            out = step(now, live)
            for robot, kind, body in out:
                if kind != 'order':
                    continue
                for node in body['nodes']:
                    if node['released']:
                        self.assertEqual(h.traffic.holder.get(f'{floor}|n:{node["nodeId"]}'), robot, body)
                        checked.append(node['nodeId'])
            return out
        h.traffic.step = checked_step
        go(h, 'T1', ['L', 'M', 'R', 'B'], priority='low')
        go(h, 'T2', ['R', 'M', 'L', 'A'])
        h.run(20)
        go(h, 'T3', ['A', 'L', 'M', 'X'])
        self.assertTrue(h.run(300, until=lambda h: arrived(h, ('T1', 'B'), ('T2', 'A'), ('T3', 'X'))))
        self.assertGreater(len(checked), 10)
        self.assertEqual(collisions(h), 0)


class MirrorTest(TestCase):

    def test_the_reservations_carry_over_to_a_new_instance(self):
        h = world(AISLE, {'T1': 'L', 'T2': 'R'})
        go(h, 'T1', ['L', 'M', 'R', 'B'])
        h.run(2)
        snap = h.traffic.snapshot(h.now)
        again = Traffic()
        again.restore(snap)
        self.assertEqual(again.holder, h.traffic.holder)
        self.assertEqual(again.plans[key('T1')].to_dict(), h.traffic.plans[key('T1')].to_dict())

    def test_plans_stamped_ahead_of_the_clock_still_end(self):
        # A faster simulator run left plans stamped an hour ahead; its clock is gone and fleetcore restores them.
        # One was cancelled, one sent but never taken; neither robot is running it. Both must end within the
        # usual limits, not once the clock has caught up, or the robots stay busy to the dispatcher.
        h = world(AISLE, {'T1': 'L', 'T2': 'R'})
        h.run(2)
        ahead = h.now + 3600
        snap = h.traffic.snapshot(h.now)
        snap['robots'][key('T1')]['plan'] = Plan('old-1', ['L', 'M'], created=ahead, released=1, sent_upto=1,
                                                 sent_at=ahead, cancelled_at=ahead).to_dict()
        snap['robots'][key('T2')]['plan'] = Plan('old-2', ['R', 'M'], created=ahead, released=1, sent_upto=1,
                                                 sent_at=ahead).to_dict()
        h.traffic = h.dispatcher.traffic = Traffic()
        h.traffic.restore(snap)
        self.assertTrue(h.traffic.busy(key('T1')) and h.traffic.busy(key('T2')))
        h.run(30)
        self.assertFalse(h.traffic.busy(key('T1')), h.traffic.snapshot(h.now)['robots'][key('T1')])
        self.assertFalse(h.traffic.busy(key('T2')), h.traffic.snapshot(h.now)['robots'][key('T2')])
