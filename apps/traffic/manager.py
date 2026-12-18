"""Traffic management (FMS spec 9, build spec S6). fleetcore runs step() five times a clock second (FMS-NFR-03),
and only the active fleetcore (rule 5), so this is the one writer of reservations.

Robots are given routes as plans (by the dispatcher: missions, parking). For each robot, every step:

1. Progress. From the robot's report (its order, the sequence id of the node it last reached) the resources
   behind it are released. A robot that is offline, or whose live state is stale, keeps everything it holds
   and gets nothing new (FMS-TRF-07: the others treat its reservations as held until it is back or an
   operator releases them).
2. Reservation. Robots in order of priority (then first come, first served: FIFO with priority, FMS-TRF-02)
   reserve the resources ahead of them (graph.py) until they hold at least HORIZON_S of travel and end where
   they may stop (FMS-TRF-01). Resources up to the next place it may stop are taken together or not at all, so
   a robot never waits inside a corridor, on the node where it would enter one, or on the mouth of one it has
   just left (it may wait at a dead end it holds, such as a station at the end of a spur). A robot kept waiting
   STUCK_ALERT_S, for whatever reason, is an alert.
3. Release. The reserved part of the route is released to the robot, the rest sent as horizon; as more is
   reserved, VDA 5050 order updates release it (rule 4: never more than is reserved).
4. Deadlock. A robot that cannot reserve waits for every robot holding part of what it needs. Groups waiting
   on each other in that wait-for graph (its strongly connected parts) for DEADLOCK_CONFIRM_S, every robot in
   them stopped, are deadlocks (FMS-TRF-03). The lowest-priority robot that can move is sent to the nearest
   free place off the others' routes where it may stop: a dead end (a passing place by preference) before a
   node others pass through, or back along its path. Its route is planned again from there, and it yields:
   once there it reserves nothing more until the others no longer need its next nodes (or YIELD_MAX_S, or
   another robot is kept waiting for it), so it does not take back the way it has just cleared. A robot kept
   waiting by an idle one for NUDGE_AFTER_S asks it to move aside the same way.

Each reservation carries the time window the robot is expected to use it in (snapshot()), for the screens and
the horizon; the check itself is on who holds what, which is what keeps robots apart.

Pure logic over live state (as the bridge keeps it) and the database, so tests drive it in step with the
simulator. fleetcore sends what step() returns and mirrors snapshot() to Redis."""
import heapq
import logging
import math

import networkx as nx
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from apps.core import fleetlog
from apps.map.models import MapCurrent
from apps.mission import routing
from apps.robot.live import LIVE_STALE_S, read_live, reported_at, robot_key
from apps.robot.models import Robot

from apps.fleet import alerts
from apps.fleet.models import Alert

from .graph import PASSING_CLEARANCE_M, traffic_map
from .models import Deadlock, TrafficLock

logger = logging.getLogger('fleet.traffic')

TRAFFIC_EVERY_S = 0.2           # FMS-NFR-03: 5 Hz
HORIZON_S = 10.0                # FMS-TRF-01: reserve at least this much travel ahead
DEADLOCK_CONFIRM_S = 2.0
NUDGE_AFTER_S = 3.0
NUDGE_EVERY_S = 15.0
UNRESOLVED_ALERT_S = 60.0
STUCK_ALERT_S = 600.0           # a robot kept waiting this long, deadlock or not, is an alert
PLAN_TAKE_S = 15.0              # a sent order the robot has not taken after this (by its reports) is dropped
CANCEL_RESEND_S = 2.0
UPDATE_RESEND_S = 2.0          # an order update the robot's state does not show yet is sent again (ICD: Repeated commands)
CANCEL_SETTLE_S = 5.0           # a cancelled order the robot never showed is taken as never received after this
AT_NODE_M = 0.5
FIRST_NODE_DEVIATION_M = 1.0    # a new order's first node: a robot stopped this far along an edge can still start
REFUGE_SEARCH_S = 120.0
REGISTRY_EVERY_S = 1.0
NEAR_NODES = 4                  # failing a refuge off the others' whole routes, one off their next few nodes
YIELD_MAX_S = 90.0              # a robot sent aside waits there at most this long for the others to pass
YIELD_AHEAD_NODES = 6           # ... while any of them still needs one of its next nodes
THROUGH_PENALTY_S = 60.0        # a refuge where others pass through (a junction) only if no dead end is this much nearer
PASSING_BONUS_S = 5.0           # a passing place is preferred over another node this many seconds further
WEIGHT = {'emergency': 20.0, 'nudge': 10.0, 'high': 5.0, 'normal': 1.0, 'low': 0.3, 'park': 0.1}
NOT_DONE = ('WAITING', 'INITIALIZING', 'RUNNING', 'PAUSED')


@dataclass
class Plan:
    """A route given to a robot: its nodes (the first where the robot is) and the actions at each."""
    order_id: str
    nodes: list
    actions: dict = field(default_factory=dict)    # index in nodes -> [VDA 5050 actions]
    priority: str = 'normal'
    kind: str = 'mission'                          # mission, charge, park, patrol or nudge
    created: float = 0.0
    released: int = 0                              # the last node released (reserved) to the robot
    progress: int = 0                              # the last node the robot reached
    update_id: int = 0
    sent_upto: int = -1                            # the last released node the robot has been sent
    sent_at: float | None = None
    update_pending: dict | None = None            # the last update sent, until the robot's state shows it
    update_sent_at: float | None = None
    cancelled_at: float | None = None
    cancel_sent_at: float | None = None
    yield_to: list = field(default_factory=list)   # robots it moved aside for, after a deadlock
    yield_from: int = 0                            # where it waits for them (its refuge)
    yield_until: float = 0.0
    map_id: str | None = None                      # the robot's map when the order was first sent

    def to_dict(self):
        out = asdict(self)
        out['actions'] = {str(k): v for k, v in self.actions.items()}
        return out

    @classmethod
    def from_dict(cls, data):
        data = dict(data)
        data['actions'] = {int(k): v for k, v in data.get('actions', {}).items()}
        return cls(**data)


@dataclass
class Entry:
    """A robot traffic can see: registered, on a floor with a published map."""
    key: str
    robot: Robot
    floor: int
    tmap: object
    routes: object

    @property
    def speed(self):
        return self.robot.model.max_speed_mps


@dataclass
class View:
    entry: Entry
    live: dict
    fresh: bool                 # online, with a report no more than LIVE_STALE_S old
    occupied: set               # nodes its body is on
    occupied_res: set = field(default_factory=set)   # ... as resources: at an aisle point, the lane it is in


def _dt(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


class Traffic:

    def __init__(self):
        self.plans = {}                     # robot key -> Plan
        self.held = defaultdict(set)        # robot key -> resources
        self.holder = {}                    # resource -> robot key
        self.waits = {}                     # robot key -> (robot it waits for, resource, since)
        self.blockers = {}                  # robot key -> every robot holding part of what it waits to reserve
        self.blocked_on = {}                # robot key -> the resources it waits for
        self.cycles = {}                    # frozenset of robot keys -> (first seen, alerted)
        self.nudged = {}                    # robot key -> when last asked to move aside
        self.locks = {}                     # corridor resource -> (TrafficLock id)
        self.last_occupied = {}             # robot key -> nodes, as last seen
        self.occupied_res = {}              # robot key -> those nodes as resources (graph.occupy), unprefixed
        self.pinned = set()                 # robots with work under way (the dispatcher's): never asked to move
        self.stopped = set()                # robots under a fleet stop (fleetcore's): reserve nothing more
        self.stuck = set()                  # robots alerted as kept waiting STUCK_ALERT_S
        self.robots = {}
        self.narrowed = {}                  # floor id -> the dynamic layer (the dispatcher's, apps.map.changes)
        self.stranded = set()               # robot keys: the way already released to them crosses a closed edge
        self._registry_at = -math.inf
        self.registry = None                # (now, robots, {floor id: current version}) the dispatcher read this tick
        self.stats = {'deadlocks': 0, 'resolved': 0, 'unresolved_alerts': 0, 'stuck_alerts': 0, 'nudges': 0,
                      'max_wait_s': 0.0, 'corridor_grants': 0}
        self.changed = True

    # For the dispatcher.

    def start(self, key, plan, now):
        """Gives a robot a route. It is sent (with what can be reserved released) at the next step."""
        old = self.plans.get(key)
        if old is not None and old.cancelled_at is None:
            fleetlog.log(logger, logging.WARNING, 'plan replaced', robot=key, old=old.order_id, new=plan.order_id)
        plan.created = now
        plan.released = plan.progress = 0
        self.plans[key] = plan
        self.changed = True

    def cancel(self, key, now, order_id=None):
        """Stops a robot's plan (only if it is order_id, if given): no more is reserved, the robot is told to
        cancel its order, and what it held ahead is released once it has stopped."""
        plan = self.plans.get(key)
        if plan is None or plan.cancelled_at is not None or (order_id and plan.order_id != order_id):
            return
        plan.cancelled_at = now
        self.changed = True

    def busy(self, key):
        return key in self.plans

    def idle_nodes(self, floor=None):
        """Nodes where robots without a route stand: routes are planned round them where they can be."""
        return {n for key, nodes in self.last_occupied.items() if key not in self.plans
                and (floor is None or (key in self.robots and self.robots[key].floor == floor)) for n in nodes}

    def release(self, key, now):
        """An operator releases an offline robot's reservations (FMS-TRF-07). It keeps only the node it was
        last seen on, and its order is cancelled when it comes back."""
        keep = self._occupied(key)
        for resource in list(self.held.get(key, ())):
            if resource not in keep:
                self._free(key, resource, now)
        plan = self.plans.get(key)
        if plan is not None and plan.cancelled_at is None:
            plan.cancelled_at = now
        self.waits.pop(key, None)
        self.changed = True
        fleetlog.log(logger, logging.WARNING, 'reservations released by an operator', robot=key)

    # The step.

    def step(self, now, live=None):
        """now: the FMS clock. live: {robot key: live state}, read from Redis if not given. Returns the
        messages to send, as (robot key, kind, body)."""
        self._clamp_to(now)
        self._refresh(now)
        if live is None:
            live = read_live(list(self.robots))
        out = []
        views = {key: self._view(entry, live.get(key) or {}, now) for key, entry in self.robots.items()}
        for key in list(self.plans):
            if key not in self.robots:
                self._drop(key, now)
        for key in [k for k, held in self.held.items() if held and k not in self.robots]:
            self._drop(key, now)   # off its floor (no map, or another floor's robot): it holds nothing here
            self.last_occupied.pop(key, None)
            self.occupied_res.pop(key, None)
        for key, view in views.items():
            self._progress(view, now, out)
        self._avoid_closed()
        waits, self._blocking, self._blocked_on = {}, {}, {}
        for key in sorted((k for k in self.plans if k in views), key=self._rank):
            self._reserve(views[key], now, waits)
        for key, view in views.items():
            self._send(view, now, out)
        self._waiting(waits, views, now, out)
        return out

    def _clamp_to(self, now):
        """No time it keeps is later than now. The shared clock can go back (a faster simulator run ends and
        it falls back to wall time, and fleetcore restores the plans that run left): a time in the future
        would make every 'now - then >= limit' wait until the clock caught up, so a cancelled plan would
        never settle, an order never taken never be dropped, and the robot stay busy to the dispatcher."""
        for plan in self.plans.values():
            for name in ('created', 'sent_at', 'update_sent_at', 'cancelled_at', 'cancel_sent_at'):
                value = getattr(plan, name)
                if value is not None and value > now:
                    setattr(plan, name, now)
            plan.yield_until = min(plan.yield_until, now + YIELD_MAX_S)
        for key, (other, resource, since) in list(self.waits.items()):
            if since > now:
                self.waits[key] = (other, resource, now)
        for members, (first, alerted) in list(self.cycles.items()):
            if first > now:
                self.cycles[members] = (now, alerted)
        for key, at in list(self.nudged.items()):
            if at > now:
                self.nudged[key] = now
        if self._registry_at > now:
            self._registry_at = -math.inf

    def _rank(self, key):
        plan = self.plans[key]
        return (-WEIGHT.get(plan.priority, 1.0), plan.created, key)

    def _refresh(self, now):
        if 0 <= now - self._registry_at < REGISTRY_EVERY_S:
            return
        self._registry_at = now
        if self.registry is not None and self.registry[0] == now:
            _, robots, current = self.registry   # the dispatcher's, read moments ago in the same tick
        else:
            robots = list(Robot.objects.select_related('model', 'current_map_version'))
            current = {c.floor_id: c.version for c in MapCurrent.objects.select_related('version')}
        self.registry = None
        widest = max((r.model.footprint_width_m for r in robots), default=0.6)
        passing = round(2 * widest + PASSING_CLEARANCE_M, 3)
        self.robots = {}
        for r in robots:
            version = current.get(r.current_map_version.floor_id) if r.current_map_version_id else None
            if version is None:
                continue
            key = robot_key(r.manufacturer, r.serial)
            self.robots[key] = Entry(key, r, version.floor_id, traffic_map(version.pk, passing),
                                     routing.routes(version, r.model, self.narrowed.get(version.floor_id, frozenset())))
        self._drop_plans_off_the_map(now)

    def _drop_plans_off_the_map(self, now):
        """A plan whose route is not on its robot's current map is dropped, with what it holds: its map has
        changed under it (a new version published while it was offline, a plan taken over from another fleetcore,
        restore). Kept, it could be neither followed nor timed (snapshot), and fleetcore halted on it. The robot keeps
        the node it is on; a mission it had is followed by the dispatcher as for any robot that lost its order."""
        for key, plan in list(self.plans.items()):
            entry = self.robots.get(key)
            if entry is None:
                continue
            edges, positions = entry.tmap.edges, entry.tmap.positions
            if all(n in positions for n in plan.nodes) and all(
                    (a, b) in edges for a, b in zip(plan.nodes, plan.nodes[1:])):
                continue
            keep = self._occupied(key)
            for resource in list(self.held.get(key, ())):
                if resource not in keep:
                    self._free(key, resource, now)
            del self.plans[key]
            self.waits.pop(key, None)
            self.changed = True
            fleetlog.log(logger, logging.WARNING, 'plan dropped: its route is not on the current map', robot=key,
                         order=plan.order_id)

    def _view(self, entry, state, now):
        when = reported_at(state)
        fresh = bool(state.get('online')) and when is not None and now - when <= LIVE_STALE_S
        occupied, occupied_res = set(), set()
        x, y = state.get('x'), state.get('y')
        tmap = entry.tmap
        positions = tmap.positions
        last = state.get('last_node_id')
        if x is not None and positions:
            # Nearest of the node it last passed and those next to it: not some node that happens to be near
            # the aisle it is driving along (the end of a spur beside it).
            graph = entry.routes.graph
            near = {last, *graph.successors(last), *graph.predecessors(last)} if last in graph else positions
            near = [k for k in near if k in positions] or list(positions)
            nearest = min(near, key=lambda k: math.hypot(positions[k][0] - x, positions[k][1] - y))
            occupied.add(nearest)
            occupied_res.update(tmap.occupy(nearest, x, y))
            # Kept left, a robot at a node can be a lane's offset from it, or a little more at a corner.
            if math.hypot(positions[nearest][0] - x, positions[nearest][1] - y) > AT_NODE_M + 1.5 * self._offset(tmap) \
                    and state.get('last_node_id') in positions:
                occupied.add(state['last_node_id'])   # between nodes: both ends are under it
                occupied_res.update(tmap.occupy(state['last_node_id'], x, y))
        elif state.get('last_node_id') in positions:
            occupied.add(state['last_node_id'])
            occupied_res.update(tmap.occupy(state['last_node_id']))
        if fresh:
            self.last_occupied[entry.key] = occupied
            self.occupied_res[entry.key] = occupied_res
        return View(entry, state, fresh, occupied, occupied_res)

    @staticmethod
    def _offset(tmap):
        return max(tmap.lane_offset.values(), default=0.0)

    def _occupied(self, key):
        """The resources under the robot as last seen. Taken over from another fleetcore (restore), only its
        nodes are known: then all of each."""
        if key in self.occupied_res:
            return {self._res(key, r) for r in self.occupied_res[key]}
        if key not in self.robots:
            return set()
        tmap = self.robots[key].tmap
        return {self._res(key, r) for n in self.last_occupied.get(key, ()) if n in tmap.positions
                for r in tmap.occupy(n)}

    # Resources.

    def _res(self, key, resource):
        return f'{self.robots[key].floor}|{resource}' if key in self.robots else resource

    def _free_for(self, key, resource):
        return self.holder.get(resource) in (None, key)

    def _take(self, key, resource, now, waited_s=0.0):
        if self.holder.get(resource) == key:
            return
        self.holder[resource] = key
        self.held[key].add(resource)
        self.changed = True
        if '|c:' in resource:
            self.stats['corridor_grants'] += 1
            entry = self.robots[key]
            row = TrafficLock.objects.create(map_version=entry.tmap.version, robot=entry.robot,
                                             resource=entry.tmap.describe(resource.split('|', 1)[1]),
                                             requested_at=_dt(now - waited_s), granted_at=_dt(now),
                                             waited_s=round(waited_s, 2))
            self.locks[resource] = row.pk

    def _free(self, key, resource, now):
        if self.holder.get(resource) != key:
            return
        del self.holder[resource]
        self.held[key].discard(resource)
        self.changed = True
        row = self.locks.pop(resource, None)
        if row:
            TrafficLock.objects.filter(pk=row).update(released_at=_dt(now))

    def _keep_only(self, key, keep, now):
        for resource in list(self.held.get(key, ())):
            if resource not in keep:
                self._free(key, resource, now)

    def _step_resources(self, key, plan, i):
        """What going from node i to node i + 1 of the plan needs."""
        tmap, a, b = self.robots[key].tmap, plan.nodes[i], plan.nodes[i + 1]
        return [self._res(key, tmap.step_resource(a, b)), *(self._res(key, r) for r in tmap.node_resources(a, b))]

    def _drop(self, key, now):
        self.plans.pop(key, None)
        self._keep_only(key, set(), now)
        self.waits.pop(key, None)

    # 1. Progress.

    def _progress(self, view, now, out):
        key, live = view.entry.key, view.live
        plan = self.plans.get(key)
        if not view.fresh:
            return   # FMS-TRF-07: hold everything, decide nothing
        for resource in self._occupied(key):   # whatever else: the nodes under it are its
            if self._free_for(key, resource):
                self._take(key, resource, now)
        ours = plan is not None and live.get('order_id') == plan.order_id
        if plan is not None and plan.cancelled_at is not None:
            running = ours and (live.get('nodes_left') or 0) > 0
            if running and (plan.cancel_sent_at is None or now - plan.cancel_sent_at >= CANCEL_RESEND_S):
                plan.cancel_sent_at = now
                out.append((key, 'instantActions', {'actions': [{
                    'actionType': 'cancelOrder', 'actionId': f'{plan.order_id}-cancel', 'blockingType': 'NONE',
                    'actionParameters': []}]}))
            settled = not live.get('driving') and (
                (ours and not running) or (not ours and now - plan.cancelled_at >= CANCEL_SETTLE_S))
            if not settled:
                if ours:
                    self._release_behind(key, plan, live, now)
                return
            del self.plans[key]
            plan = None
        if plan is not None:
            if ours:
                self._release_behind(key, plan, live, now)
                if plan.progress == len(plan.nodes) - 1 and not live.get('nodes_left') \
                        and not self._actions_busy(plan, live, plan.progress):
                    del self.plans[key]   # done: it holds where it stands, below
                    self.changed = True
                    plan = None
            elif plan.sent_at is not None and (reported_at(live) or now) - plan.sent_at > PLAN_TAKE_S:
                fleetlog.log(logger, logging.WARNING, 'order not taken: dropped', robot=key, order=plan.order_id,
                             errors=[e.get('description') for e in live.get('errors') or []])
                plan.cancelled_at = now
                return
            if plan is not None:
                return
        keep = self._occupied(key)
        for resource in keep:
            if self._free_for(key, resource):
                self._take(key, resource, now)
        self._keep_only(key, keep, now)

    def _release_behind(self, key, plan, live, now):
        seq = live.get('last_node_seq')
        # Only with the node that sequence ID is in this order: a robot driving from where it stopped on an edge
        # to the first node of a new order still shows the node it left, and that node's sequence ID from its old
        # order (WIP-0001 step 7), which would put it further along this one than it is.
        if (isinstance(seq, int) and seq % 2 == 0 and 0 <= seq // 2 < len(plan.nodes)
                and live.get('last_node_id') in (None, plan.nodes[seq // 2])):
            if seq // 2 != plan.progress:
                plan.progress = seq // 2
                self.changed = True
        tmap, p = self.robots[key].tmap, plan.progress
        keep = self._occupied(key) | {self._res(key, r) for r in tmap.node_resources(
            plan.nodes[p - 1] if p > 0 else None, plan.nodes[p])}
        for i in range(plan.progress, plan.released):
            keep.update(self._step_resources(key, plan, i))
        self._keep_only(key, keep, now)

    # 2. Reservation.

    def _valid_end(self, key, plan, j):
        """May the robot's released path end (may it wait) at node j of its plan?"""
        if j == len(plan.nodes) - 1:
            return True
        tmap, node = self.robots[key].tmap, plan.nodes[j]
        if not tmap.stoppable.get(node, False):
            return False
        came = tmap.corridor_of.get(frozenset((plan.nodes[j - 1], node))) if j > 0 else None
        going = tmap.corridor_of.get(frozenset((node, plan.nodes[j + 1])))
        if came is not None and came == going:
            return True   # turning back at a dead end of a corridor it holds (a station at the end of a spur)
        # Not where it would enter a corridor, nor at the mouth of one it is leaving: others need that node.
        return not (going is not None and tmap.enters_corridor(node, plan.nodes[j + 1])) and came is None

    def _ahead_s(self, key, plan, upto):
        entry = self.robots[key]
        return sum(entry.tmap.seconds(plan.nodes[i], plan.nodes[i + 1], entry.speed)
                   for i in range(plan.progress, upto))

    def _reserve(self, view, now, waits):
        key, plan = view.entry.key, self.plans[view.entry.key]
        if not view.fresh or plan.cancelled_at is not None or key in self.stopped:
            return   # a stopped robot keeps what it holds and is released no more (FMS-SAF-08)
        if plan.sent_upto >= 0 and view.live.get('order_id') != plan.order_id:
            return   # sent, not yet taken: no updates to an order the robot does not know
        if plan.yield_to and self._yielding(key, plan, now):
            return
        last = len(plan.nodes) - 1
        r = plan.released
        closed = view.entry.routes.closed
        while r < last:
            if closed and tuple(sorted(plan.nodes[r:r + 2])) in closed:
                break   # the dynamic layer closed the way and no other was found (_avoid_closed): wait
            if self._ahead_s(key, plan, r) >= HORIZON_S and self._valid_end(key, plan, r):
                break
            j = r + 1
            while j < last and not self._valid_end(key, plan, j):
                j += 1
            need = [res for i in range(r, j) for res in self._step_resources(key, plan, i)]
            blocked = next((res for res in need if not self._free_for(key, res)), None)
            if blocked is not None:
                since = self.waits[key][2] if key in self.waits and self.waits[key][1] == blocked else now
                waits[key] = (self.holder[blocked], blocked, since)
                self._blocked_on[key] = {res for res in need if not self._free_for(key, res)}
                self._blocking[key] = {self.holder[res] for res in self._blocked_on[key]}
                break
            waited = now - self.waits[key][2] if key in self.waits else 0.0
            for res in need:
                self._take(key, res, now, waited)
            r = j
        if r != plan.released:
            plan.released = r
            self.changed = True

    def _avoid_closed(self):
        """Routes a plan whose part not yet released crosses an edge the dynamic layer has closed (an obstacle,
        a hazard: apps.map.changes) another way, from its last released node on to its remaining stops. Where
        there is no other way the plan stays, and _reserve releases nothing onto the closed edge."""
        self.stranded = set()
        for key, plan in self.plans.items():
            entry = self.robots.get(key)
            if entry is None or not entry.routes.closed or plan.cancelled_at is not None:
                continue
            r = plan.released
            if any(tuple(sorted(plan.nodes[i:i + 2])) in entry.routes.closed for i in range(plan.progress, r)):
                # Already released to the robot (it may be stopped in front of the obstacle): an order update
                # cannot take that back. The dispatcher cancels the order and sends the work again (_turn_back, CONVENTIONS 120).
                self.stranded.add(key)
                continue
            if not any(tuple(sorted(plan.nodes[i:i + 2])) in entry.routes.closed for i in range(r, len(plan.nodes) - 1)):
                continue
            stops = sorted({i for i in range(r + 1, len(plan.nodes)) if plan.actions.get(i)} | {len(plan.nodes) - 1})
            tail, actions, here = [plan.nodes[r]], {}, plan.nodes[r]
            for i in stops:
                leg = entry.routes.path(here, plan.nodes[i])
                if leg is None:
                    tail = None
                    break
                tail.extend(leg[1:])
                if plan.actions.get(i):
                    actions[r + len(tail) - 1] = plan.actions[i]
                here = plan.nodes[i]
            if tail is None:
                continue
            plan.nodes = plan.nodes[:r] + tail
            plan.actions = {i: a for i, a in plan.actions.items() if i <= r} | actions
            self.changed = True
            fleetlog.log(logger, logging.INFO, 'route changed for the dynamic map layer', robot=key,
                         order=plan.order_id)

    def _yielding(self, key, plan, now):
        """Is a robot that moved aside still waiting for the others to pass?"""
        ahead = set(plan.nodes[plan.yield_from + 1:plan.yield_from + 1 + YIELD_AHEAD_NODES])
        plan.yield_to = [k for k in plan.yield_to if k in self.plans and self.plans[k].cancelled_at is None
                         and ahead & self._remaining(k)]
        # Once there, it stops yielding as soon as it is in anyone's way: where it waits is then no refuge.
        # (On the way there it is still in the deadlock's waits, which moving aside is ending.)
        there = (plan.progress >= plan.yield_from   # and all of it there, clear of the way in
                 and self.last_occupied.get(key) == {plan.nodes[plan.yield_from]})
        # In the way: another robot waits for something it holds there (not what it held on the way).
        in_the_way = there and any(res in self.held.get(key, ()) for wanted in self.blocked_on.values()
                                   for res in wanted)
        if plan.yield_to and now < plan.yield_until and not in_the_way:
            return True
        plan.yield_to = []
        self.changed = True
        return False

    # 3. Release to the robot.

    def _send(self, view, now, out):
        key = view.entry.key
        plan = self.plans.get(key)
        if plan is None or plan.cancelled_at is not None or not view.fresh:
            return
        if plan.sent_upto < 0:
            # The map the robot is on, if an earlier one of its floor (it gets the new one when idle,
            # apps.map.push): node keys and positions carry over, so the route is the same on either.
            on = str(view.live.get('map_id') or '')
            plan.map_id = on if on.startswith(f'floor{view.entry.floor}-v') else None
            out.append((key, 'order', self._order(view.entry, plan, 0)))
            plan.sent_upto, plan.sent_at = plan.released, now
        elif view.live.get('order_id') == plan.order_id:
            if plan.update_pending is not None:
                if (view.live.get('order_update_id') or 0) >= plan.update_id:
                    plan.update_pending = None   # the robot has it
                else:
                    # Not shown yet: lost (QoS 0), or the robot's state is still on its way. The same update,
                    # unchanged: a robot that has it already ignores a repeat, so one with more released would
                    # be lost. Nothing newer until it is shown, as a newer one would start where the robot
                    # was never released to (orderUpdateError).
                    if now - plan.update_sent_at >= UPDATE_RESEND_S:
                        fleetlog.log(logger, logging.INFO, 'order update not shown: sent again', robot=key,
                                     order=plan.order_id, update=plan.update_id)
                        out.append((key, 'order', plan.update_pending))
                        plan.update_sent_at = now
                    return
            if plan.released > plan.sent_upto:
                plan.update_id += 1
                plan.update_pending = self._order(view.entry, plan, plan.sent_upto)
                plan.update_sent_at = now
                out.append((key, 'order', plan.update_pending))
                plan.sent_upto = plan.released

    @staticmethod
    def _order(entry, plan, start):
        """The order, or an update starting at the last node the robot was released (VDA 5050)."""
        tmap = entry.tmap
        map_id = plan.map_id or tmap.version.vda_map_id
        nodes = []
        last = len(plan.nodes) - 1
        for i in range(start, len(plan.nodes)):
            if i == 0:
                # Where it starts: the node's own point, the one the FMS measured the robot from when it took it to
                # be on the node (within FIRST_NODE_DEVIATION_M, dispatcher). Not kept left of the way out: a robot
                # turning round arrived in the other lane, a full lane width (1.0 m in a 2 m aisle) from it.
                x, y = tmap.positions[plan.nodes[i]]
            else:
                # Kept left on wide paths (graph.position): where it comes from and goes next decide which side.
                x, y = tmap.position(plan.nodes[i - 1], plan.nodes[i], plan.nodes[i + 1] if i < last else None)
            x, y = round(x, 3), round(y, 3)
            position = {'x': x, 'y': y, 'mapId': map_id}
            if i == 0:   # it may have stopped a little off the node, or on an edge (VDA 5050: trivially reachable)
                position['allowedDeviationXY'] = FIRST_NODE_DEVIATION_M
            nodes.append({'nodeId': plan.nodes[i], 'sequenceId': 2 * i, 'released': i <= plan.released,
                          'nodePosition': position, 'actions': plan.actions.get(i, [])})
        edges = []
        for i in range(start, len(plan.nodes) - 1):
            a, b = plan.nodes[i], plan.nodes[i + 1]
            edges.append({'edgeId': f'{a}-{b}', 'sequenceId': 2 * i + 1, 'released': i + 1 <= plan.released,
                          'startNodeId': a, 'endNodeId': b, 'maxSpeed': tmap.edges[(a, b)]['max_speed'],
                          'corridor': tmap.corridor(a, b), 'actions': []})
        return {'orderId': plan.order_id, 'orderUpdateId': plan.update_id, 'nodes': nodes, 'edges': edges}

    # 4. Waiting: deadlocks and robots in the way.

    def _waiting(self, waits, views, now, out):
        for key, (other, resource, since) in waits.items():
            if key in self.waits and self.waits[key][1] != resource:
                since = self.waits[key][2]   # still kept waiting, now for something else: one wait
                waits[key] = (other, resource, since)
            self.stats['max_wait_s'] = max(self.stats['max_wait_s'], round(now - since, 1))
            if now - since >= STUCK_ALERT_S and key not in self.stuck:
                self.stuck.add(key)
                self.stats['stuck_alerts'] += 1
                fleetlog.log(logger, logging.ERROR, 'robot kept waiting: an operator may be needed', robot=key,
                             waiting_for=other, resource=resource, for_s=round(now - since))
                if key in self.robots:
                    entry = self.robots[key]
                    alerts.raise_alert(f'stuck:{key}', Alert.Kind.STUCK, Alert.Severity.WARNING,
                                       f'{entry.robot.name} has been kept waiting {round((now - since) / 60)} min '
                                       f'for {self.robots[other].robot.name if other in self.robots else other}',
                                       robot=entry.robot, at=now)
        for key in self.stuck - set(waits):
            alerts.clear_alert(f'stuck:{key}', at=now)
        self.stuck &= set(waits)
        if set(waits) != set(self.waits):
            self.changed = True
        self.waits, self.blockers, self.blocked_on = waits, self._blocking, self._blocked_on
        found = set()
        for cycle in self._cycles(self.blockers):
            members = frozenset(cycle)
            found.add(members)
            first, alerted = self.cycles.setdefault(members, (now, False))
            if first == now:
                self.stats['deadlocks'] += 1
                fleetlog.log(logger, logging.INFO, 'deadlock found', robots=sorted(members))
            if now - first < DEADLOCK_CONFIRM_S or any(views[k].live.get('driving') for k in members):
                continue
            if self._resolve(cycle, views, now, first):
                self.cycles.pop(members)
                found.discard(members)
            elif not alerted and now - first >= UNRESOLVED_ALERT_S:
                self.cycles[members] = (first, True)
                self.stats['unresolved_alerts'] += 1
                self._record_deadlock(members, now, first, None, Deadlock.Action.UNRESOLVED, {})
                fleetlog.log(logger, logging.ERROR, 'deadlock not resolved: an operator is needed',
                             robots=sorted(members), for_s=round(now - first))
                names = ', '.join(self.robots[k].robot.name for k in sorted(members) if k in self.robots)
                alerts.raise_alert(self._deadlock_alert(members), Alert.Kind.DEADLOCK, Alert.Severity.CRITICAL,
                                   f'Deadlock not resolved for a minute: {names}', at=now,
                                   detail={'robots': sorted(members)})
        for members, (_, alerted) in self.cycles.items():
            if alerted and members not in found:
                alerts.clear_alert(self._deadlock_alert(members), at=now)
        self.cycles = {m: v for m, v in self.cycles.items() if m in found}
        for key, (other, _, since) in waits.items():
            if (other not in self.plans and other not in self.pinned and other not in self.stopped
                    and other in views and views[other].fresh
                    and now - since >= NUDGE_AFTER_S
                    and now - self.nudged.get(other, -math.inf) >= NUDGE_EVERY_S):
                self.nudged[other] = now
                self._nudge(other, key, views, now)

    @staticmethod
    def _deadlock_alert(members):
        return 'deadlock:' + ','.join(sorted(members))

    @staticmethod
    def _cycles(edges):
        """Groups of robots each waiting, through the others, on itself: the strongly connected parts of the
        wait-for graph (edges: robot -> the robots it waits for). Every robot holding part of what a robot
        needs counts, not just the first, or a deadlock hides behind a robot only passing through."""
        graph = nx.DiGraph((k, o) for k, others in edges.items() for o in others if o != k)
        return [sorted(c) for c in nx.strongly_connected_components(graph) if len(c) > 1]

    def _remaining(self, key, limit=None):
        plan = self.plans.get(key)
        if plan is None:
            return set(self.last_occupied.get(key, ()))
        end = len(plan.nodes) if limit is None else plan.progress + limit + 1
        return set(plan.nodes[plan.progress:end])

    def _resolve(self, cycle, views, now, first):
        """Sends the lowest-priority robot that can move aside to a refuge, and plans its route again."""
        for key in sorted(cycle, key=self._rank, reverse=True):
            plan, view = self.plans[key], views[key]
            if plan.released != plan.progress or view.live.get('driving'):
                continue   # it is not standing at the end of its released path
            if self._actions_busy(plan, view.live, plan.progress):
                continue   # busy at a station (loading, unloading): not the one to move
            route = None
            for limit in (None, NEAR_NODES):
                avoid = set().union(*(self._remaining(k, limit) for k in cycle if k != key))
                route = self._refuge(key, plan.nodes[plan.progress], avoid)
                if route is not None:
                    break
            if route is None or not self._detour(key, plan, route, now):
                continue
            plan.yield_to = sorted(k for k in cycle if k != key)
            plan.yield_from, plan.yield_until = plan.released, now + YIELD_MAX_S
            backed = len(plan.nodes) > 1 and plan.progress > 0 and route[1] == plan.nodes[plan.progress - 1]
            action = Deadlock.Action.BACK_OFF if backed else Deadlock.Action.PASSING_PLACE
            self.stats['resolved'] += 1
            self._record_deadlock(frozenset(cycle), now, first, key, action, {'to': route[-1], 'route': route})
            fleetlog.log(logger, logging.WARNING, 'deadlock resolved', robot=key, robots=sorted(cycle),
                         action=action.value, to=route[-1])
            return True
        return False

    @staticmethod
    def _actions_busy(plan, live, index):
        ids = {a['actionId'] for a in plan.actions.get(index, [])}
        return any(s in NOT_DONE for a, s in (live.get('actions') or {}).items() if a in ids)

    def _record_deadlock(self, members, now, first, victim, action, detail):
        entries = [self.robots[k] for k in sorted(members) if k in self.robots]
        if not entries:
            return
        Deadlock.objects.create(map_version=entries[0].tmap.version, detected_at=_dt(first),
                                resolved_at=_dt(now) if victim else None,
                                robots=[e.robot.serial for e in entries],
                                victim=self.robots[victim].robot if victim else None, action=action, detail=detail)

    def _refuge(self, key, start, avoid):
        """The nearest node off `avoid` where the robot may stop, reachable through free resources only, as a
        path from start. A dead end (a passing place by preference, or the end of any spur) is out of everyone's
        way; a node others pass through is taken only failing one. None if there is none."""
        entry = self.robots[key]
        tmap, graph = entry.tmap, entry.routes.graph
        if start not in graph:
            return None
        best, dist, came = None, {start: 0.0}, {start: None}
        heap = [(0.0, start)]
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist.get(u, math.inf) or d > REFUGE_SEARCH_S:
                continue
            if u != start and tmap.stoppable.get(u) and u not in avoid:
                dead_end = len(set(graph.successors(u)) | set(graph.predecessors(u))) == 1
                score = d - (PASSING_BONUS_S if tmap.kind.get(u) == 'passing' else 0.0)                     + (0.0 if dead_end or tmap.kind.get(u) == 'passing' else THROUGH_PENALTY_S)
                if best is None or score < best[0]:
                    best = (score, u)
            for v in graph.successors(u):
                if v in came and dist.get(v, math.inf) <= d:
                    continue
                if not (self._free_for(key, self._res(key, tmap.step_resource(u, v)))
                        and all(self._free_for(key, self._res(key, r)) for r in tmap.node_resources(u, v))):
                    continue
                nd = d + graph[u][v]['seconds']
                if nd < dist.get(v, math.inf):
                    dist[v], came[v] = nd, u
                    heapq.heappush(heap, (nd, v))
        if best is None:
            return None
        path, node = [], best[1]
        while node is not None:
            path.append(node)
            node = came[node]
        return path[::-1]

    def _detour(self, key, plan, route, now):
        """Re-plans from the robot's node: first `route` (to a refuge, reserved and released now), then on to
        the plan's remaining stops, keeping their actions. False if that cannot be planned."""
        entry, p = self.robots[key], plan.progress
        stops = [i for i in range(p + 1, len(plan.nodes)) if plan.actions.get(i)] + [len(plan.nodes) - 1]
        tail, actions, here = list(route), {}, route[-1]
        for i in sorted(set(stops)):
            leg = entry.routes.path(here, plan.nodes[i])
            if leg is None:
                return False
            tail.extend(leg[1:])
            if plan.actions.get(i):
                actions[p + len(tail) - 1] = plan.actions[i]
            here = plan.nodes[i]
        plan.nodes = plan.nodes[:p] + tail
        plan.actions = {i: a for i, a in plan.actions.items() if i <= p} | actions
        for i in range(p, p + len(route) - 1):
            for res in self._step_resources(key, plan, i):
                self._take(key, res, now)
        plan.released = p + len(route) - 1
        self.changed = True
        return True

    def _nudge(self, key, waiter, views, now):
        """Asks an idle robot in another's way to move aside."""
        view = views[key]
        if len(view.occupied) != 1:
            return
        start = next(iter(view.occupied))
        route = self._refuge(key, start, self._remaining(waiter) | {start})
        if route is None:
            return
        entry = self.robots[key]
        plan = Plan(f'nudge-{entry.robot.pk}-{int(now * 1000)}', route, priority='nudge', kind='nudge')
        self.start(key, plan, now)
        for i in range(len(route) - 1):
            for res in self._step_resources(key, plan, i):
                self._take(key, res, now)
        plan.released = len(route) - 1
        self.stats['nudges'] += 1
        fleetlog.log(logger, logging.INFO, 'asked to move aside', robot=key, for_robot=waiter, to=route[-1])

    # For the screens and for a fleetcore that takes over.

    def snapshot(self, now):
        """Who holds what, the time window each robot is expected to use each node in, who waits for whom."""
        robots = {}
        for key, entry in self.robots.items():
            plan = self.plans.get(key)
            windows = []
            if plan:
                t = 0.0
                for i in range(plan.progress, plan.released + 1):
                    leave = t + (entry.tmap.seconds(plan.nodes[i], plan.nodes[i + 1], entry.speed)
                                 if i + 1 < len(plan.nodes) else 0.0)
                    windows.append([plan.nodes[i], round(now + t, 1), round(now + leave, 1)])
                    t = leave
            wait = self.waits.get(key)
            robots[key] = {'held': sorted(self.held.get(key, ())), 'plan': plan.to_dict() if plan else None,
                           'windows': windows, 'waiting_for': wait[0] if wait else None,
                           'waiting_on': wait[1] if wait else None,
                           'waiting_s': round(now - wait[2], 1) if wait else 0.0,
                           'occupied': sorted(self.last_occupied.get(key, ()))}
        return {'at': now, 'robots': robots, 'stats': dict(self.stats)}

    def restore(self, snapshot):
        """Takes over the reservations and plans a previous fleetcore left (rule 5: one writer at a time)."""
        for key, data in (snapshot or {}).get('robots', {}).items():
            for resource in data.get('held', []):
                if resource not in self.holder:
                    self.holder[resource] = key
                    self.held[key].add(resource)
            if data.get('plan'):
                self.plans[key] = Plan.from_dict(data['plan'])
            if data.get('occupied'):
                self.last_occupied[key] = set(data['occupied'])
        self.changed = True
