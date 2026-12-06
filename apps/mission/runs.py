"""Runs (CONVENTIONS 116): one robot carrying several transport missions from one source to several destinations,
a mission in each compartment.

The allocator matches robots and queued missions one to one, as before. Each mission it gives a robot then
anchors a run: queued missions from the same source are added to it, most urgent first, while there is a free
compartment and the payload allows, while every hard time window still holds, and while adding one costs less
than serving it on its own.

    cost of a run = the robot's time (to the source, a pick each, the drives between drops, a drop each)
                  + for each mission: priority weight x (DELAY_WEIGHT x seconds until its drop is done
                                                         + seconds past its latest delivery)

A mission is worth adding when the run's cost goes up by less than the robot time it would take on its own
(source to destination, with a pick and a drop). Its own wait is not counted against it: on its own it would wait
for another robot. The drops are put in the cheapest order: every order is tried up to EXACT_UP_TO drops (6! is
720), beyond that the cheapest place for each new drop. There is never a wait for more work (CONVENTIONS 118).

Plain data in and out: no database; dispatcher.py prepares the inputs."""
import itertools
from dataclasses import dataclass

from .allocator import INF, PRIORITY_WEIGHT

DELAY_WEIGHT = 0.25   # cost per second a mission's drop is put back, times its priority weight
EXACT_UP_TO = 6


@dataclass(frozen=True)
class Stop:
    """A mission's drop in a run."""
    id: int
    node: str
    priority: str = 'normal'
    latest_s: float | None = None   # seconds from now until its latest delivery
    hard: bool = False               # a hard window: the run must keep it
    mass_kg: float = 0.0
    waited_s: float = 0.0


@dataclass
class Run:
    stops: list          # Stops in drop order
    cost: float
    finish_s: float      # seconds from now until the last drop is done
    done_s: dict         # mission id -> seconds from now until its drop is done
    robot_s: float       # the robot's time


def plan(stops, to_source_s, source, seconds, handling_s, loaded=()):
    """The cheapest order for these drops, leaving the source to_source_s from now (picking a mission at the
    source takes handling_s each, a drop the same). loaded: ids already on board (no pick). Returns a Run, or
    None if no order keeps every hard window or a destination cannot be reached."""
    picks = sum(1 for s in stops if s.id not in loaded)
    leave = to_source_s + picks * handling_s
    best = None
    for order in _orders(stops, source, seconds):
        run = _cost(order, leave, source, seconds, handling_s, to_source_s, picks)
        if run is not None and (best is None or run.cost < best.cost):
            best = run
    return best


def fill(anchor, candidates, compartments, payload_kg, to_source_s, source, seconds, handling_s, enough=None):
    """A run for one robot: the anchor mission, then candidates (from the same source) added most urgent first
    while worth it. enough(run): False if the robot's battery will not do the run (FMS-NRG-02). Returns a Run."""
    run = plan([anchor], to_source_s, source, seconds, handling_s)
    if run is None:
        return None
    mass = anchor.mass_kg
    for candidate in sorted(candidates, key=_urgency):
        if len(run.stops) >= compartments:
            break
        if payload_kg and mass + candidate.mass_kg > payload_kg:
            continue
        alone = seconds(source, candidate.node) + 2 * handling_s
        if alone >= INF:
            continue
        bigger = plan(run.stops + [candidate], to_source_s, source, seconds, handling_s)
        if bigger is None:
            continue
        # Its own wait does not count against it: alone, it would wait for another robot.
        own = PRIORITY_WEIGHT.get(candidate.priority, 1.0) * DELAY_WEIGHT * bigger.done_s[candidate.id]
        if bigger.cost - own - run.cost >= alone:
            continue
        if enough is not None and not enough(bigger):
            continue
        run, mass = bigger, mass + candidate.mass_kg
    return run


def _urgency(stop):
    weight = PRIORITY_WEIGHT.get(stop.priority, 1.0)
    slack = stop.latest_s if stop.latest_s is not None else INF
    return (-weight, slack, -stop.waited_s, stop.id)


def _orders(stops, source, seconds):
    if len(stops) <= EXACT_UP_TO:
        yield from itertools.permutations(stops)
        return
    order = []   # cheapest insertion, most urgent first
    for stop in sorted(stops, key=_urgency):
        best = min(range(len(order) + 1), key=lambda i: _drive(order[:i] + [stop] + order[i:], source, seconds))
        order.insert(best, stop)
    yield tuple(order)


def _drive(order, source, seconds):
    total, at = 0.0, source
    for stop in order:
        total += seconds(at, stop.node)
        at = stop.node
    return total


def _cost(order, leave, source, seconds, handling_s, to_source_s, picks):
    t, at, cost, done = leave, source, 0.0, {}
    for stop in order:
        drive = seconds(at, stop.node)
        if drive >= INF:
            return None
        t += drive + handling_s
        at = stop.node
        done[stop.id] = t
        late = max(0.0, t - stop.latest_s) if stop.latest_s is not None else 0.0
        if late > 0 and stop.hard:
            return None
        cost += PRIORITY_WEIGHT.get(stop.priority, 1.0) * (DELAY_WEIGHT * t + late)
    robot_s = t
    return Run(list(order), robot_s + cost, t, done, robot_s)
