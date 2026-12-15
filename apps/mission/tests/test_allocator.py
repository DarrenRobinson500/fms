"""The allocator (FMS-SCH-01): cost terms, greedy then optimal, the 2 s budget, the emergency reserve."""
import math
import random
import time

from django.test import SimpleTestCase

from apps.mission import allocator
from apps.mission.allocator import Need, Offer, allocate

TUG = frozenset({'transport'})


def offer(i, battery=90.0, caps=TUG, payload=100.0, floor=1):
    return Offer(id=i, capabilities=caps, payload_kg=payload, battery_pct=battery, floor_id=floor)


def need(i, priority='normal', latest=None, waited=0.0, caps=TUG, mass=0.0, floor=1):
    return Need(id=i, priority=priority, waited_s=waited, latest_s=latest, capabilities=caps, mass_kg=mass,
                floor_id=floor)


def table(times):
    """eta from a {(mission, robot): seconds} table."""
    return lambda n, o: times.get((n.id, o.id), math.inf)


class AllocatorTest(SimpleTestCase):

    def test_beats_greedy_where_greedy_is_wrong(self):
        # Greedy gives mission 1 (served first) its nearest robot, A, leaving 2 with the far robot B.
        # Giving 1 to B and 2 to A costs less overall.
        times = {(1, 'A'): 10, (1, 'B'): 12, (2, 'A'): 10, (2, 'B'): 100}
        result = allocate([need(1, waited=5), need(2)], [offer('A'), offer('B')], table(times))
        self.assertEqual({m: r for m, (r, _, _) in result.assignments.items()}, {1: 'B', 2: 'A'})
        self.assertEqual(result.method, 'optimised')
        self.assertAlmostEqual(result.total_cost, 22)

    def test_more_missions_than_robots_serves_the_urgent_and_the_long_waiting(self):
        times = {(m, 'A'): 30 for m in range(1, 5)}
        needs = [need(1, 'low'), need(2, 'normal'), need(3, 'high'), need(4, 'normal', waited=10_000)]
        result = allocate(needs, [offer('A')], table(times))
        self.assertEqual(list(result.assignments), [4], 'a normal mission waiting ~3 h outranks a fresh high one')
        result = allocate(needs[:3], [offer('A')], table(times))
        self.assertEqual(list(result.assignments), [3])

    def test_a_low_mission_counts_as_normal_after_half_an_hour(self):
        def claim(priority, minutes):
            return allocator.defer_cost(need(1, priority, waited=minutes * 60))

        # From the back of the normal queue: level with a normal one asked for half an hour after it.
        self.assertEqual(claim('low', 90), claim('normal', 60))
        self.assertLess(claim('low', 90), claim('normal', 61))
        self.assertEqual(claim('low', 29), 0.3 * (300 + 29 * 60))
        # Nothing else is raised, however long it waits: urgent work is not held up by a backlog.
        self.assertEqual(claim('normal', 600), 300 + 36000)
        self.assertEqual(claim('high', 600), 5 * (300 + 36000))
        claims = [claim('low', m) for m in range(0, 200)]   # waiting longer never loses it its place
        self.assertEqual(claims, sorted(claims))

    def test_lateness_is_weighted_by_priority(self):
        # Robot A is fast, B slow. Both missions are due in 60 s; the high one must get A.
        times = {(1, 'A'): 50, (1, 'B'): 90, (2, 'A'): 50, (2, 'B'): 90}
        result = allocate([need(1, 'normal', latest=60), need(2, 'high', latest=60)], [offer('A'), offer('B')],
                          table(times))
        self.assertEqual(result.assignments[2][0], 'A')

    def test_battery(self):
        times = {(1, 'A'): 30, (1, 'B'): 40}
        result = allocate([need(1)], [offer('A', battery=30), offer('B', battery=95)], table(times))
        self.assertEqual(result.assignments[1][0], 'B', '30 % costs 60 s of penalty: more than the 10 s saved')
        result = allocate([need(1)], [offer('A', battery=20)], table(times))
        self.assertEqual(result.assignments, {}, 'below the must-charge level a robot takes no mission')

    def test_capability_payload_and_floor(self):
        uv = frozenset({'uv_surface'})
        times = {(1, 'A'): 10, (1, 'B'): 10, (1, 'C'): 10, (1, 'D'): 10}
        robots = [offer('A', caps=uv), offer('B', payload=10), offer('C', floor=2), offer('D')]
        result = allocate([need(1, mass=50)], robots, table(times))
        self.assertEqual(result.assignments[1][0], 'D')

    def test_keeps_a_robot_free_for_emergencies(self):
        times = {(m, r): 10 for m in range(1, 4) for r in 'ABC'}
        robots = [offer(r) for r in 'ABC']
        result = allocate([need(1), need(2), need(3)], robots, table(times), reserve=1)
        self.assertEqual(len(result.assignments), 2)
        result = allocate([need(1), need(2), need(3, 'emergency')], robots, table(times), reserve=1)
        self.assertEqual(len(result.assignments), 3, 'an emergency may take the reserved robot')

    def test_twenty_robots_and_two_hundred_missions_well_inside_the_budget(self):
        rng = random.Random(1)
        robots = [offer(r) for r in range(20)]
        needs = [need(m, rng.choice(list(allocator.PRIORITY_WEIGHT)), waited=rng.uniform(0, 600)) for m in range(200)]
        times = {(n.id, o.id): rng.uniform(20, 300) for n in needs for o in robots}
        started = time.perf_counter()
        result = allocate(needs, robots, table(times))
        self.assertLess(time.perf_counter() - started, allocator.BUDGET_S)
        self.assertEqual(len(result.assignments), 20)
        greedy = allocator._total(needs, [[allocator.cost(n, o, times[(n.id, o.id)]) for o in robots] for n in needs],
                                  allocator._greedy(needs, [[allocator.cost(n, o, times[(n.id, o.id)]) for o in robots]
                                                            for n in needs], 20))
        self.assertLessEqual(result.total_cost, greedy + 1e-6)

    def test_falls_back_to_greedy_when_out_of_time(self):
        times = {(m, r): 10 + m + r for m in range(5) for r in range(5)}
        result = allocate([need(m) for m in range(5)], [offer(r) for r in range(5)], table(times), budget_s=-1)
        self.assertEqual(result.method, 'greedy (optimiser timed out)')
        self.assertEqual(len(result.assignments), 5)
