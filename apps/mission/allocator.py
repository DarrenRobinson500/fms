"""The allocator (FMS-SCH-01): which free robot takes which queued mission.

Cost of giving mission m to robot r:

    travel time (r to the source, then source to destination, with handling)
  + priority weight x lateness (seconds past the latest delivery, if any)
  + battery penalty (seconds per % below the robot model's opportunistic charge level)

Leaving m in the queue costs its priority weight x (DEFER_S + how long it has already waited), so urgent
and long-waiting missions are served first. A low-priority mission that has waited RAISE_AFTER_S counts as a
normal one just asked for, so it is not passed over for as long as normal work keeps coming; nothing is raised
to high, so urgent work does not wait behind a backlog (CONVENTIONS 152). Robots below their must-charge level, and pairs the robot cannot
do (the dispatcher's eta is inf, which includes a mission that would leave too little charge), are not
considered.

It is solved twice: greedily (most urgent mission first, cheapest robot) and exactly as an assignment
problem (Hungarian method). The cheaper answer is used; if the exact solve runs past its 2 s budget, the
greedy answer stands. A robot takes one mission at a time, and an assignment is not revisited except on a
fault (FMS-SCH-02), so each round only matches free robots to queued missions.

Plain data in and out: no database, no Redis; dispatcher.py prepares the inputs.
"""
import math
import time
from dataclasses import dataclass, field

PRIORITY_WEIGHT = {'emergency': 20.0, 'high': 5.0, 'normal': 1.0, 'low': 0.3}
DEFER_S = 300.0
RAISE_AFTER_S = 1800.0
BATTERY_PENALTY_S_PER_PCT = 2.0
BUDGET_S = 2.0
DEFER_GAIN_FLOOR = 1e6   # serve a mission a robot can do, however far: waiting never gets it there sooner
INF = math.inf


@dataclass(frozen=True)
class Need:
    """A queued mission."""
    id: int
    priority: str
    waited_s: float = 0.0
    latest_s: float | None = None          # seconds from now until the latest delivery
    capabilities: frozenset = frozenset()   # all needed
    mass_kg: float = 0.0
    floor_id: int | None = None


@dataclass(frozen=True)
class Offer:
    """A free robot."""
    id: int
    capabilities: frozenset
    payload_kg: float
    battery_pct: float | None
    floor_id: int | None
    must_pct: float = 25.0             # FMS-NRG-03 defaults; the robot model's own in practice
    opportunistic_pct: float = 60.0


@dataclass
class Result:
    assignments: dict = field(default_factory=dict)   # mission id -> (robot id, cost, eta_s)
    method: str = 'none'
    total_cost: float = 0.0
    seconds: float = 0.0


def can_do(need, offer):
    return (need.capabilities <= offer.capabilities and need.mass_kg <= offer.payload_kg
            and need.floor_id == offer.floor_id
            and (offer.battery_pct is None or offer.battery_pct >= offer.must_pct))


def defer_cost(need):
    own = PRIORITY_WEIGHT[need.priority] * (DEFER_S + need.waited_s)
    raised_s = need.waited_s - RAISE_AFTER_S
    if need.priority == 'low' and raised_s >= 0:
        return max(own, PRIORITY_WEIGHT['normal'] * (DEFER_S + raised_s))   # never less than it had
    return own


def cost(need, offer, eta_s):
    """eta_s: seconds from now until the mission would be done with this robot (inf if it cannot)."""
    if eta_s == INF or not can_do(need, offer):
        return INF
    late = max(0.0, eta_s - need.latest_s) if need.latest_s is not None else 0.0
    battery = 0.0 if offer.battery_pct is None else max(0.0, offer.opportunistic_pct - offer.battery_pct)
    return eta_s + PRIORITY_WEIGHT[need.priority] * late + BATTERY_PENALTY_S_PER_PCT * battery


def allocate(needs, offers, eta, reserve=0, budget_s=BUDGET_S):
    """eta(need, offer) -> seconds until done. reserve: robots to keep free for emergencies (FMS-SCH-05);
    only emergency missions may take the last `reserve` free robots."""
    started = time.perf_counter()
    needs, offers = list(needs), list(offers)
    result = Result()
    if not needs or not offers:
        return result
    costs = [[cost(n, o, eta(n, o)) for o in offers] for n in needs]
    etas = {}
    for i, n in enumerate(needs):
        for j, o in enumerate(offers):
            if costs[i][j] < INF:
                etas[(i, j)] = eta(n, o)
    limit_other = max(0, len(offers) - reserve)

    greedy = _greedy(needs, costs, limit_other)
    best, method = greedy, 'greedy'
    deadline = started + budget_s
    try:
        exact = _exact(needs, costs, limit_other, deadline)
        if _total(needs, costs, exact) < _total(needs, costs, greedy) - 1e-9:
            best, method = exact, 'optimised'
        else:
            method = 'optimised (greedy was optimal)'
    except TimeoutError:
        method = 'greedy (optimiser timed out)'
    for i, j in best.items():
        result.assignments[needs[i].id] = (offers[j].id, costs[i][j], etas[(i, j)])
    result.method = method
    result.total_cost = _total(needs, costs, best)
    result.seconds = time.perf_counter() - started
    return result


def _total(needs, costs, pairs):
    total = sum(costs[i][j] for i, j in pairs.items())
    return total + sum(defer_cost(n) for i, n in enumerate(needs) if i not in pairs)


def _order(needs):
    return sorted(range(len(needs)), key=lambda i: (-defer_cost(needs[i]), needs[i].id))


def _greedy(needs, costs, limit_other):
    taken, pairs, others = set(), {}, 0
    for i in _order(needs):
        emergency = needs[i].priority == 'emergency'
        if not emergency and others >= limit_other:
            continue
        options = [(costs[i][j], j) for j in range(len(costs[i])) if j not in taken and costs[i][j] < INF]
        if not options:
            continue
        c, j = min(options)
        if c >= defer_cost(needs[i]) + DEFER_GAIN_FLOOR:
            continue
        pairs[i] = j
        taken.add(j)
        others += not emergency
    return pairs



def _exact(needs, costs, limit_other, deadline):
    """Optimal assignment. Columns: the robots, then one 'stay queued' column per mission."""
    n, m = len(needs), len(costs[0])
    big = 1e12
    matrix = []
    for i in range(n):
        row = [costs[i][j] if costs[i][j] < INF else big for j in range(m)]
        # Serving beats waiting (DEFER_GAIN_FLOOR, as greedy): staying queued costs more than any robot.
        row += [defer_cost(needs[i]) + DEFER_GAIN_FLOOR if k == i else big for k in range(n)]
        matrix.append(row)
    assignment = _hungarian(matrix, deadline)
    pairs = {i: j for i, j in enumerate(assignment) if j < m and matrix[i][j] < big}
    others = [i for i in pairs if needs[i].priority != 'emergency']
    if len(others) > limit_other:   # keep the reserve: drop the non-emergency pairs that gain least
        others.sort(key=lambda i: (defer_cost(needs[i]) - costs[i][pairs[i]], -needs[i].id))
        for i in others[:len(others) - limit_other]:
            del pairs[i]
    return pairs


def _hungarian(a, deadline):
    """Minimum-cost assignment of every row to a distinct column (rows <= columns). O(n^2 m)."""
    n, m = len(a), len(a[0])
    u, v = [0.0] * (n + 1), [0.0] * (m + 1)
    p, way = [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        if time.perf_counter() > deadline:
            raise TimeoutError
        p[0] = i
        j0 = 0
        minv = [INF] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], INF, 0
            row = a[i0 - 1]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = row[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    out = [None] * n
    for j in range(1, m + 1):
        if p[j]:
            out[p[j] - 1] = j - 1
    return out
