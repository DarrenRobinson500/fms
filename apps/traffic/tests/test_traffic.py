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


# A 2 m aisle with points along it and a dead end at each end: wide enough for two tugs to pass, keeping left.
LANES = {'nodes': {'A': [2, 5], 'P': [6, 5], 'Q': [10, 5], 'R': [14, 5], 'B': [18, 5]},
         'edges': [['A', 'P', 2.0], ['P', 'Q', 2.0], ['Q', 'R', 2.0], ['R', 'B', 2.0]]}


class LanesTest(TestCase):

    def test_robots_going_opposite_ways_pass_in_an_aisle_keeping_left(self):
        h = world(LANES, {'T1': 'A', 'T2': 'B'})
        go(h, 'T1', ['A', 'P', 'Q', 'R', 'B'])
        go(h, 'T2', ['B', 'R', 'Q', 'P', 'A'])
        seen = []   # (T1's x, T2's x, T1's y, T2's y) while both are inside the aisle

        def watch(h):
            (x1, y1), (x2, y2) = ((h.live.get(key(s), {}).get('x'), h.live.get(key(s), {}).get('y')) for s in ('T1', 'T2'))
            if None not in (x1, x2) and 6 <= x1 <= 14 and 6 <= x2 <= 14:   # between P and R
                seen.append((x1, x2, y1, y2))
            return arrived(h, ('T1', 'B'), ('T2', 'A'))
        self.assertTrue(h.run(120, until=watch), h.traffic.snapshot(h.now)['robots'])
        self.assertEqual(collisions(h), 0)
        self.assertEqual(h.traffic.stats['deadlocks'], 0, 'no one had to wait for the other to get out of the way')
        self.assertTrue(seen, 'both were in the aisle at once')
        # Each on its left, half a metre out: T1 going east (+x) on the +y side, T2 going west on the -y side.
        for _, _, y1, y2 in seen:
            self.assertAlmostEqual(y1, 5.5, delta=0.05)
            self.assertAlmostEqual(y2, 4.5, delta=0.05)

    def test_robots_going_the_same_way_follow_one_another_in_the_lane(self):
        h = world(LANES, {'T1': 'A', 'T2': 'P'})
        go(h, 'T2', ['P', 'Q', 'R', 'B'])
        go(h, 'T1', ['A', 'P', 'Q', 'R'])
        self.assertTrue(h.run(120, until=lambda h: arrived(h, ('T1', 'R'), ('T2', 'B'))))
        self.assertEqual(collisions(h), 0)

    def test_the_lanes_of_an_aisle_point_and_where_a_robot_is_sent(self):
        h = world(LANES, {'T1': 'A'})
        h.run(1)
        tmap = h.traffic.robots[key('T1')].tmap
        self.assertEqual(sorted(tmap.lanes), ['P', 'Q', 'R'], 'A and B are ends: one robot at a time')
        self.assertEqual(tmap.node_resources('P', 'Q'), ['n:Q<P'])
        self.assertEqual(tmap.node_resources('R', 'Q'), ['n:Q<R'])
        self.assertEqual(tmap.node_resources(None, 'Q'), ['n:Q<P', 'n:Q<R'])
        self.assertEqual(tmap.node_resources('P', 'A'), ['n:A'])
        self.assertEqual(tmap.occupy('Q', 10, 5.5), ['n:Q<P'])    # left of going P -> Q -> R
        self.assertEqual(tmap.occupy('Q', 10, 4.5), ['n:Q<R'])
        self.assertEqual(tmap.occupy('Q', 10, 5.0), ['n:Q<P', 'n:Q<R'])
        self.assertEqual(tmap.position('P', 'Q', 'R'), (10, 5.5))
        self.assertEqual(tmap.position('R', 'Q', 'P'), (10, 4.5))
        self.assertEqual(tmap.position(None, 'A', 'P'), (2, 5.5))

    def test_an_order_starts_at_the_node_itself_not_in_a_lane(self):
        # A robot that came in eastbound and is turned round westbound arrived in the other lane: the order's
        # first node is the node's own point, within its 1.0 m of either lane (Nitro, WIP-0001 step 7).
        h = world(LANES, {'T1': 'A'})
        h.run(1)
        tmap = h.traffic.robots[key('T1')].tmap
        plan = Plan('o1', ['Q', 'P', 'A'], {})
        nodes = Traffic._order(h.traffic.robots[key('T1')], plan, 0)['nodes']
        self.assertEqual((nodes[0]['nodePosition']['x'], nodes[0]['nodePosition']['y']), tuple(tmap.positions['Q']))
        self.assertEqual(nodes[0]['nodePosition']['allowedDeviationXY'], 1.0)
        self.assertEqual((nodes[1]['nodePosition']['x'], nodes[1]['nodePosition']['y']), (6, 4.5),
                         'after the first node it keeps left, westbound on the -y side')


class OffTheFloorTest(TestCase):

    def test_a_robot_taken_off_the_floor_lets_go_of_what_it_held(self):
        from apps.robot.models import Robot
        h = world(LANES, {'T1': 'A', 'T2': 'B'})
        go(h, 'T2', ['B', 'R', 'Q'])
        h.run(1)
        self.assertTrue(h.traffic.held[key('T2')])
        Robot.objects.filter(serial='T2').update(current_map_version=None)   # as a run without it sets up
        h.run(3)
        self.assertFalse(h.traffic.held.get(key('T2')))
        self.assertFalse(h.traffic.busy(key('T2')))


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
        # Only where it was last seen standing (at an aisle point, the lane it is in).
        kept = h.traffic.held[t1]
        self.assertTrue(kept)
        self.assertEqual(kept, h.traffic._occupied(t1))
        self.assertTrue(all(r.split('|n:')[1].split('<')[0] in h.traffic.last_occupied[t1] for r in kept), kept)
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
                tmap = h.traffic.robots[robot].tmap
                prev = None
                for node in body['nodes']:
                    if node['released']:
                        # Its lane at an aisle point; the first node, where it is (or was last released to), by
                        # whichever lane it is in.
                        held = [h.traffic.holder.get(f'{floor}|{r}') == robot
                                for r in tmap.node_resources(prev, node['nodeId'])]
                        self.assertTrue(all(held) if prev else any(held), body)
                        checked.append(node['nodeId'])
                    prev = node['nodeId']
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


    def test_a_plan_off_the_current_map_is_dropped_not_halting_fleetcore(self):
        # A run left T1 on a route over an edge (A to B) the map published since no longer has, and restore brings
        # it back. Timing it (snapshot) raised a KeyError and halted fleetcore: it is dropped, with what it held,
        # and T1 can be sent again. T2's plan, on the map, is kept.
        h = world(AISLE, {'T1': 'L', 'T2': 'R'})
        go(h, 'T2', ['R', 'B'])
        h.run(1)
        snap = h.traffic.snapshot(h.now)
        snap['robots'][key('T1')]['plan'] = Plan('old-1', ['L', 'A', 'B'], created=h.now, released=2, sent_upto=2,
                                                 sent_at=h.now).to_dict()
        floor = h.traffic.robots[key('T1')].floor
        snap['robots'][key('T1')]['held'] += [f'{floor}|e:A>B', f'{floor}|n:B']
        h.traffic = h.dispatcher.traffic = Traffic()
        h.traffic.restore(snap)
        h.run(1)
        after = h.traffic.snapshot(h.now)['robots']
        self.assertIsNone(after[key('T1')]['plan'])
        self.assertFalse([r for r in after[key('T1')]['held'] if 'A>B' in r or r.endswith('|n:B')])
        self.assertIsNotNone(h.traffic.plans.get(key('T2')))
        go(h, 'T1', ['L', 'M', 'X'])
        self.assertTrue(h.run(120, until=lambda h: arrived(h, ('T1', 'X'), ('T2', 'B'))))
        self.assertEqual(collisions(h), 0)


class LostUpdateTest(TestCase):

    def test_a_lost_order_update_is_sent_again_unchanged_until_the_robot_shows_it(self):
        # Orders go at QoS 0 (ICD: Repeated commands). The first update to T1 is lost on the way: it is sent
        # again, the same, and nothing newer goes before the robot shows it, so T1 still gets to B.
        h = world(AISLE, {'T1': 'A'})
        lost, deliver = [], h._send

        def lossy(messages):
            kept = []
            for message in messages:
                k, kind, body = message
                if kind == 'order' and body['orderUpdateId'] == 1 and not lost:
                    lost.append(body)
                    continue
                kept.append(message)
            deliver(kept)
        h._send = lossy
        go(h, 'T1', ['A', 'L', 'M', 'R', 'B'])
        done = h.run(120, until=lambda h: arrived(h, ('T1', 'B')))
        self.assertTrue(lost, 'the route was released in one order: no update to lose')
        self.assertTrue(done, h.traffic.snapshot(h.now)['robots'])
        updates = [body for _, k, kind, body in h.sent if kind == 'order' and body['orderUpdateId'] >= 1]
        self.assertEqual(updates[0], lost[0])                       # the first that got through is the lost one
        ids = [body['orderUpdateId'] for body in updates]
        self.assertEqual(ids, sorted(ids))                          # none newer before it was shown
        self.assertEqual(len(set(ids)), len(ids))                   # each sent once once it got through


class ProgressTest(TestCase):

    def test_a_sequence_id_from_another_order_does_not_move_the_robot_along_this_one(self):
        # A robot that stopped on an edge takes an order from the far end and drives there first, still showing
        # the node it left and that node's sequence ID from its old order (WIP-0001 step 7).
        h = world(AISLE, {'T1': 'A'})
        go(h, 'T1', ['A', 'L', 'M', 'R', 'B'])
        h.run(2)
        k = key('T1')
        plan = h.traffic.plans[k]
        h.traffic._release_behind(k, plan, {'last_node_seq': 6, 'last_node_id': 'X9'}, h.now)
        self.assertEqual(plan.progress, 0)
        h.traffic._release_behind(k, plan, {'last_node_seq': 2, 'last_node_id': 'L'}, h.now)
        self.assertEqual(plan.progress, 1)
