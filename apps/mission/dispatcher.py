"""The dispatcher: fleetcore runs step() once a clock second (rule 5: only the active fleetcore). Each step
it

1. follows every mission that has a robot, from what the robot reports (its order, the node it last
   reached, its action states, its lamp), moving the mission through its lifecycle (FMS spec 6.2);
2. handles faults: a robot that goes offline, reports a fatal error, is e-stopped or is put into
   maintenance loses a mission it has not loaded yet, which goes back to the queue (FMS-SCH-02); a loaded
   mission stays with it and goes on when it recovers;
3. carries out cancellations asked for through the API (only fleetcore talks to robots);
4. allocates queued missions to free robots (allocator.py) and gives each its route, as a plan, to traffic
   (apps.traffic.manager), which reserves the way ahead and releases the order to the robot a piece at a time;
5. sends robots to charge (charging.py, FMS spec 10): a robot below its critical level gives back work it
   has not started; one below must-charge gets no new mission and charges as soon as it is free; an idle one
   below its opportunistic level charges rather than parks. No mission is given that would leave a robot
   without its reserve on reaching a charger afterwards (FMS-NRG-02);
6. sends a robot that has stood idle for IDLE_BEFORE_PARK_S, and needs no charge, to a free parking space,
   preferring those nearest where missions have lately begun (FMS-SCH-06), or on patrol if part of the
   floor has gone unobserved too long (patrol.py, FMS-MCH-05);
7. turns robots' change candidates into map changes and the dynamic layer that narrows or closes edges
   (apps.map.changes, FMS spec 5.2), and sends a robot a newly published map once it is idle
   (apps.map.push, FMS-MCH-03).

It acts only on live state it can trust. A robot online but whose newest report (its own VDA 5050 timestamp)
is more than LIVE_STALE_S behind the FMS clock is stale: the bridge is behind, or the robot's clock is wrong.
A stale robot is left alone (no following, allocating or parking; a cancellation still goes) until fresh
reports arrive: fail to stop, not to continue (rule 2). Offline is not stale: an offline robot loses a
mission it has not loaded, as above. In the same spirit an order counts as not taken only when the robot
has reported, more than ORDER_ACCEPT_TIMEOUT_S after it was sent, that it is running something else.

It returns the instant actions to send (lamp), as (robot key, 'instantActions', body); orders and their
cancelling go through traffic. fleetcore queues both for the bridge. It works on plain live state, so tests can drive it from the simulator in-process.

Simple UV (until dose planning): the robot drives to the station; there, with the robot online (so its
heartbeat is current) and the station outside any UV-prohibited zone, the FMS asks for the lamp for the
mission's time (rule 1). The robot's own interlocks still decide; if its lamp goes off early the mission
fails, recording the time it got (resuming the shortfall comes with dose maps)."""
import logging
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q

from apps.core import fleetlog
from apps.fleet import alerts
from apps.fleet.models import Alert
from apps.map.changes import MapChanges, ReportReader
from apps.map.models import MapCurrent
from apps.map.push import MapPush
from apps.robot.live import LIVE_STALE_S, read_live, reported_at, robot_key
from apps.robot.models import Robot
from apps.site.models import Station

from apps.traffic.manager import FIRST_NODE_DEVIATION_M, Plan, Traffic

from . import allocator, charging, energy, orders, routing, runs
from .charging import Charging
from .patrol import Patrol
from .intake import HANDLING_S, needed_capabilities, transition
from .models import CHARGE_ACTIVE, FINAL, LOADED_OR_LATER, WITH_ROBOT, Mission, Status, Task

logger = logging.getLogger('fleet.dispatch')

DISPATCH_EVERY_S = 1.0
ORDER_ACCEPT_TIMEOUT_S = 15.0
LAMP_START_TIMEOUT_S = 10.0
IDLE_BEFORE_PARK_S = 10.0
DEMAND_WINDOW_S = 7200.0       # parking looks at where missions began in the last two hours (FMS-SCH-06)
PARK_TRAVEL_WEIGHT = 0.25      # of the trip to a space, against its distance from that demand
EARLY_DISPATCH_S = 60.0        # a mission with an earliest pickup is dispatched this long before it
UV_TOLERANCE_S = 1.5           # lamp-on time counts as enough within this (the dispatcher samples once a second)
UV_SAMPLE_GAP_S = 2.5          # longer than this between samples, a lamp found off is not counted as on until now
QUEUE_LIMIT = 200              # queued missions a floor the allocator weighs at once (_needs_in_reach)
EMERGENCY_RESERVE = {8: 1}     # FMS-SCH-05: from 8 robots in service, keep 1 free for emergencies
NOT_DONE = ('WAITING', 'INITIALIZING', 'RUNNING', 'PAUSED')
# A robot that has not taken this many orders in a row (e.g. it lacks an action the order needs) is not offered
# more: an alert opens, and it gets no new work until someone acknowledges it. Otherwise its missions would be
# sent to it again and again, unnoticed.
REFUSALS_BEFORE_ALERT = 3
# A robot that has reported pathBlocked on the same edge this long is sent another way, if there is one, without
# waiting for the obstacle to be judged semi-static (10 minutes, apps.map.changes: that still decides the map
# for everyone). The edge is kept out of that robot's routes for BLOCKED_AVOID_S. Darren, 12 December 2026.
BLOCKED_REROUTE_S = 60.0
BLOCKED_AVOID_S = 600.0
# A robot a person drives in MANUAL keeps its mission; an alert if it is not back in AUTOMATIC within this
# (Darren, 14 December 2026: ICD, Manual and service modes).
MANUAL_ALERT_S = 600.0
# A robot reporting stuck (ICD Errors: no progress along a released path for 30 s, nothing seen in the way) gets an
# alert after this: GZ01 stood 12 minutes on mission 2938 with none (Darren, 14 December 2026, WIP-0001 step 7).
STUCK_ALERT_S = 120.0
# The same for one reporting pathBlocked, which it still does only if the FMS found no way round (BLOCKED_REROUTE_S).
# Darren, 24 December 2026: GZ01 stood in front of a person and nobody was told.
BLOCKED_ALERT_S = 120.0


def _navigation_down(view):
    """Whether the robot says its navigation software is not running (ICD, navigationDown): it has dropped its order."""
    return any(e.get('type') == 'navigationDown' for e in view.live.get('errors') or [])


@dataclass
class RobotView:
    robot: Robot
    key: str
    live: dict
    version: object = None      # the current map version of its floor
    routes: object = None
    node: str | None = None
    problem: str = ''           # why it cannot work now ('' if it can)
    reported_at: float | None = None   # the robot's timestamp on its newest message (FMS clock seconds)
    stale: str = ''             # why its live state is not to be acted on now ('' if it is)
    map_behind: bool = False    # on an earlier map of its floor (the new one goes to it when it is idle)
    map_missing: str = ''       # on no map, or another floor's: why it gets no work until it has its floor's
    refusing: bool = False      # its refusing alert is open: no orders at all until someone acknowledges it
    held: str = ''              # why it takes no new work though it keeps what it has ('' if it would)

    @property
    def order_done(self):
        live = self.live
        return (not live.get('nodes_left') and not live.get('driving')
                and not any(s in NOT_DONE for s in (live.get('actions') or {}).values()))


def because(view, action_id):
    """The robot's own words for why this action failed (resultDescription), as ' (...)', or ''."""
    reason = (view.live.get('action_reasons') or {}).get(action_id)
    return f' ({reason})' if reason else ''


def left_aboard(view):
    """Compartments (as strings) holding a load no mission of the robot's is for: left on after a failed drop
    (ICD Draft 3, state.loads). Read only when the robot has no transport under way, so every load is left over."""
    return {str(load.get('position') or '1') for load in view.live.get('loads') or []}


def free_compartments(view):
    """The robot's compartments with nothing left aboard, numbered from 1."""
    aboard = left_aboard(view)
    return [c for c in range(1, view.robot.model.compartments + 1) if str(c) not in aboard]


def emergency_reserve(in_service):
    return max([n for size, n in EMERGENCY_RESERVE.items() if in_service >= size], default=0)


class Dispatcher:
    because = staticmethod(because)   # for charging.py

    def __init__(self, traffic=None):
        self.traffic = traffic if traffic is not None else Traffic()
        self.parking = {}      # robot id -> (node, order id)
        self.idle_since = {}   # robot id -> clock time it became free
        self.lamp = {}         # mission id -> (lamp asked for at, last sample time, lamp was on)
        self.last_allocation = None
        self.seen = {}         # mission id -> what it was last followed on (skip it while that is unchanged)
        self.stale_logged = set()   # robot ids whose staleness has been logged
        self.stopped = set()   # robot keys under a fleet stop (fleetcore's): left alone, as if stale
        self.scanning = set()  # robot keys scanning a floor (apps.map.scans, fleetcore's): no work, no map pushes
        self._spaces = {}      # floor id -> parking nodes, for one step
        self._demand = {}      # floor id -> {node: missions begun there lately}, for one step
        self.charging = Charging(self)
        self.pending_out = []  # instant actions decided outside a step's own list (stopCharging)
        self.map_changes = MapChanges()
        self.reports = ReportReader()
        self.map_push = MapPush(self)
        self.aboard = {}   # robot key -> compartments with a load left on after a failed drop (alerts open)
        self.patrol = Patrol(self)
        self.current = {}      # floor id -> MapCurrent, for one step
        self.replan = set()    # robots whose run lost a mission: re-sent once they have stopped (runs.py)
        self._queued = None    # this step's queued missions (queued()), read once a step
        self._assigned = set()   # mission ids assigned this step
        self.refusals = {}     # robot id -> orders not taken in a row (REFUSALS_BEFORE_ALERT)
        self.blocked = {}      # robot key -> (edge, since): reporting pathBlocked on that edge (BLOCKED_REROUTE_S)
        self.avoid = {}        # robot id -> {edge: until}: edges kept out of its own routes after a reroute
        self.taken_over = {}   # mission id -> (since, order id the robot dropped: MANUAL or navigationDown)
        self.positioned = set()   # robot keys whose position an operator has just set (fleetcore's)
        self.held_since = None  # alert key (robot-stuck:, robot-blocked:) -> when first reported, this time

    # The step.

    def step(self, now, live=None, reports=None):
        """now: the FMS clock (seconds). live: {robot key: live state}, read from Redis if not given.
        reports: [(robot key, change candidate)] since the last step, read from Redis if not given."""
        robots = {r.pk: r for r in Robot.objects.select_related('model', 'current_map_version')}
        if live is None:
            live = read_live([robot_key(r.manufacturer, r.serial) for r in robots.values()])
        if reports is None:
            reports = self.reports.read()
        self.current = {c.floor_id: c for c in MapCurrent.objects.select_related('version__floor__site')}
        current = {floor: c.version for floor, c in self.current.items()}
        self.traffic.registry = (now, list(robots.values()), current)   # traffic's step follows in the same tick
        views = {pk: self._view(robot, live, current, now) for pk, robot in robots.items()}
        self._hold_refusing(views)
        self.map_changes.step(now, views, reports)
        if self.map_changes.changed:
            for view in views.values():
                if view.version is not None and view.routes is not None:
                    view.routes = self._routes_for(view.version, view.robot, now)
        self.traffic.narrowed = self.map_changes.narrowed
        self._loads_taken_off(views, now)
        out = []
        self._spaces = {}
        self._demand = {}
        self._queued = None
        self._assigned = set()
        self.charging.new_step()
        self._position_set(views, now)   # before following: the actions its cancel fails are not failures
        active = list(Mission.objects.filter(status__in=WITH_ROBOT).select_related('source', 'destination', 'robot'))
        self.patrol.new_step(now, active)
        busy = set()
        for mission in active:
            view = views.get(mission.robot_id)
            if view is not None:
                self._follow(mission, view, now, out)
                if mission.status in WITH_ROBOT:
                    busy.add(mission.robot_id)
        self.charging.give_up_for_critical([m for m in active if m.status in WITH_ROBOT], views, now, busy)
        self._held_alerts(views, active, now)
        self._taken_over_unasked(views, now)
        self._turn_back(views, now)
        self._reroute_blocked(views, now)
        self._replan_runs(views, now)
        self.map_push.step(views, busy, now, out)
        # A robot with a mission under way (unloading, irradiating, charging) is not asked to move aside.
        self.traffic.pinned = {views[pk].key for pk in busy if pk in views}
        self._cancel_queued_requests(now)
        self._allocate(views, busy, now, out)
        self.patrol.pre_empt(views, now)
        self.charging.step(views, busy, now, out)
        self._park(views, busy, now, out)
        out += self.pending_out
        self.pending_out = []
        return out

    def _loads_taken_off(self, views, now):
        """Clears the alert for a load left aboard once the robot's state.loads no longer shows it."""
        if not self.aboard:
            return
        by_key = {v.key: v for v in views.values()}
        for key, where in list(self.aboard.items()):
            view = by_key.get(key)
            if view is None or view.stale:
                continue
            gone = where - left_aboard(view)
            if gone:
                alerts.clear_alerts([f'aboard:{key}:{c}' for c in gone], at=now)
                where -= gone
            if not where:
                del self.aboard[key]

    def _hold_refusing(self, views):
        """Robots with an open refusing alert keep what they have but get no new work. Read from the alerts, so
        it holds across a fleetcore restart, and ends when someone acknowledges the alert."""
        refusing = set(Alert.objects.filter(kind=Alert.Kind.REFUSING, cleared_at__isnull=True)
                       .values_list('key', flat=True))
        if not refusing:
            return
        for view in views.values():
            if f'refusing:{view.key}' in refusing:
                view.refusing = True
                view.held = view.held or 'refusing orders (acknowledge its alert to give it work again)'

    def _refused(self, mission, view, at, why):
        """Counts an order the robot did not take; the alert opens at REFUSALS_BEFORE_ALERT in a row."""
        pk = view.robot.pk
        self.refusals[pk] = self.refusals.get(pk, 0) + 1
        if self.refusals[pk] < REFUSALS_BEFORE_ALERT:
            return
        n = self.refusals.pop(pk)
        alerts.raise_alert(f'refusing:{view.key}', Alert.Kind.REFUSING, Alert.Severity.WARNING,
                           f'{view.robot.name} has not taken its last {n} orders ({why}). It gets no new work '
                           f'until this alert is acknowledged.',
                           robot=view.robot, mission=mission, detail={'refusals': n, 'last': why}, at=at)

    def _narrowed(self, version):
        return self.map_changes.narrowed.get(version.floor_id, frozenset())

    def _routes_for(self, version, robot, now, also=()):
        """The robot's routes: its model's on the floor's dynamic layer, less the edges it was sent round
        (_reroute_blocked) and any in also."""
        avoid = self.avoid.get(robot.pk)
        if avoid:
            for edge in [e for e, until in avoid.items() if until <= now]:
                del avoid[edge]
            if not avoid:
                del self.avoid[robot.pk]
        closed = {(a, b, 0.0) for a, b in list(avoid or ()) + list(also)}
        narrowed = self._narrowed(version)
        return routing.routes(version, robot.model, narrowed | closed if closed else narrowed)

    def _view(self, robot, live, current, now):
        key = robot_key(robot.manufacturer, robot.serial)
        state = live.get(key) or {}
        view = RobotView(robot, key, state, reported_at=reported_at(state))
        if robot.status != Robot.Status.ACTIVE:
            view.problem = 'in maintenance'
        elif not state.get('online'):
            view.problem = 'offline'
        elif any(e.get('level') == 'FATAL' for e in state.get('errors') or []):
            view.problem = 'fatal error: ' + ', '.join(e['type'] for e in state['errors'] if e.get('level') == 'FATAL')
        elif state.get('e_stop') not in (None, 'NONE'):
            view.problem = f'e-stop {state["e_stop"]}'
        elif state.get('position_initialized') is False:
            view.problem = 'not localised'
        elif key in self.scanning or state.get('operating_mode') == 'TEACHIN':
            # Scanning a floor (ICD Draft 4): from the moment it is asked, so no work reaches it before it says so.
            view.problem = 'scanning a floor'
        elif state.get('operating_mode') not in (None, 'AUTOMATIC'):
            # A person has it (ICD Draft 3, Recovery): no new work, missions as for a fatal error. Traffic keeps
            # holding the nodes under it as it moves, so others keep clear.
            view.problem = f'in {state["operating_mode"].lower()} mode'
        elif state.get('pause_button'):
            view.held = 'paused at the robot'   # ICD Draft 3: only its button resumes it; its missions wait with it
        if robot.current_map_version_id:
            view.version = current.get(robot.current_map_version.floor_id)
        if view.version is None:
            view.problem = view.problem or 'no current map for its floor'
            return view
        if not view.problem and state.get('map_id') != view.version.vda_map_id:
            # An earlier map of its floor: it gets the new one when idle, carrying on meanwhile (push.py). No
            # map, or another floor's: it gets its floor's map the same way, and no work until it has it.
            view.map_behind = True
            if not str(state.get('map_id') or '').startswith(f'floor{view.version.floor_id}-v'):
                view.map_missing = f'on map {state.get("map_id") or "none"}, not {view.version.vda_map_id}'
        view.routes = self._routes_for(view.version, robot, now)
        last = state.get('last_node_id')
        if last and view.routes.has(last):
            view.node = last
        elif state.get('x') is not None:
            # No last node (a robot just restarted): the node it stands near, as far off as an order's first node
            # may be (ICD: allowedDeviationXY 1.0 m), so it can be sent an order starting there.
            view.node = view.routes.nearest(state['x'], state['y'], within=FIRST_NODE_DEVIATION_M)
        far = self._far_end(view) if view.node is not None else None
        if far is not None:
            # Stopped on an edge, its order over, and it cannot drive back to its last node (ICD, Stopped between
            # nodes): it reports pathBlocked on that edge and takes an order starting at either end. Not if that
            # edge is the one it was sent round (_reroute_blocked): the far end is beyond what blocks it.
            view.node = far
        if view.node is None and not view.problem:
            view.problem = 'not on the route graph'
        if not view.problem:
            behind = now - view.reported_at if view.reported_at is not None else None
            if behind is None or behind > LIVE_STALE_S:
                view.stale = 'no timestamped report' if behind is None else f'its newest report is {behind:.0f} s old'
                if robot.pk not in self.stale_logged:
                    self.stale_logged.add(robot.pk)
                    fleetlog.log(logger, logging.WARNING, 'live state stale: robot left alone (is the bridge behind, '
                                 'or the robot clock wrong?)', robot=key, why=view.stale)
            elif robot.pk in self.stale_logged:
                self.stale_logged.discard(robot.pk)
                fleetlog.log(logger, logging.INFO, 'live state fresh again', robot=key)
        if key in self.stopped:
            # Under a fleet stop: no new work, and its missions keep it (nothing is requeued) until resumed.
            view.stale = view.stale or 'stopped by a fleet stop'
        return view

    # Following a mission.

    def _signature(self, mission, view, now):
        """What following a mission depends on. None: follow it whatever (it has timers running)."""
        if mission.pk in self.taken_over:
            return None   # the MANUAL alert's timer (_taken_over)
        ours = view.live.get('order_id') == mission.order_id
        if (mission.status in (Status.IRRADIATING, Status.AT_AREA) or not ours
                or mission.kind == Mission.Kind.PATROL):
            return None
        actions = view.live.get('actions') or {}
        if mission.kind == Mission.Kind.CHARGE:
            # Everything charging.follow decides on: no timers, so a robot sitting on a charger is not re-read
            # and saved every second (S11: most of a 20-robot fleet's dispatcher time went there).
            battery, model = view.live.get('battery'), view.robot.model
            if mission.status == Status.CHARGING and not view.live.get('charging'):
                return None   # stopped charging: asked to start again, then failed if it still has not (follow)
            return ('charge', mission.status, mission.cancel_requested, view.problem,
                    actions.get(charging.dock_id(mission)), actions.get(charging.charge_id(mission)),
                    bool(view.live.get('charging')), battery is None,
                    battery is not None and battery >= charging.FULL_PCT,
                    battery is not None and battery >= model.charge_opportunistic_pct)
        return (mission.status, mission.cancel_requested, view.problem, view.order_done, view.node,
                actions.get(orders.pick_id(mission)), actions.get(orders.drop_id(mission)))

    def _follow(self, mission, view, now, out):
        if view.stale and not mission.cancel_requested:
            return   # before the signature: a change seen only in stale state must not be skipped later
        signature = self._signature(mission, view, now)
        if signature is not None and self.seen.get(mission.pk) == signature:
            return
        self.seen[mission.pk] = signature
        with transaction.atomic():
            mission = Mission.objects.select_for_update(of=('self',)).select_related('source', 'destination', 'robot').get(pk=mission.pk)
            if mission.status not in WITH_ROBOT:
                return
            at = _dt(now)
            ours = view.live.get('order_id') == mission.order_id and bool(mission.order_id)
            charge = mission.kind == Mission.Kind.CHARGE
            own = mission.kind in (Mission.Kind.CHARGE, Mission.Kind.PATROL)   # the FMS's own: never requeued
            if mission.cancel_requested:
                self._leave_run(mission, view, now)
                if mission.status == Status.IRRADIATING and view.live.get('online'):
                    out.append((view.key, 'instantActions', orders.instant(
                        orders.action('stopIrradiation', f'm{mission.pk}-uv-stop', 'NONE'))))
                if charge and mission.status == Status.CHARGING and view.live.get('online'):
                    out.append((view.key, 'instantActions', orders.instant(
                        orders.action('stopCharging', f'm{mission.pk}-charge-stop', 'NONE'))))
                self._end(mission, Status.CANCELLED, at, 'cancelled at the operator\'s request')
                return
            mode = view.live.get('operating_mode')
            if view.problem:
                if own:   # nothing to requeue: the FMS sends it again once the robot is well
                    self.traffic.cancel(view.key, now, mission.order_id)
                    return self._end(mission, Status.CANCELLED, at, f'{view.robot.name}: {view.problem}')
                if (mission.kind == Mission.Kind.TRANSPORT and mode in ('MANUAL', 'SERVICE')
                        and view.live.get('online') and view.robot.status == Robot.Status.ACTIVE):
                    return self._taken_over(mission, view, mode, now, at)
                if (mission.status == Status.IRRADIATING and ours and view.live.get('online')
                        and view.robot.status == Robot.Status.ACTIVE):
                    # Its lamp is still followed: the fault has turned it off, and that ends the irradiation (ICD).
                    return self._follow_uv(mission, view, now, at, out)
                if (mission.kind == Mission.Kind.TRANSPORT and mission.status in LOADED_OR_LATER
                        and _navigation_down(view) and view.robot.status == Robot.Status.ACTIVE):
                    return self._order_dropped(mission, view, now, 'navigation down: its loaded mission kept, sent '
                                                                   'again when it is back')
                self._robot_trouble(mission, view, now, at)
                return
            if mission.pk in self.taken_over:
                self._back_from_manual(mission, view, at)
            if not ours:
                if view.robot.pk in self.replan:
                    return   # its run is sent again once it has stopped (_replan_runs): not an order refused
                # Judged on what the robot said after the order had time to arrive, not on time since sending.
                reported = view.reported_at if view.reported_at is not None else now
                if mission.order_sent_at and mission.order_sent_at.timestamp() > now:
                    # The shared clock went back (a faster simulator run ended): time it from now, or it
                    # would wait for the clock to catch up, with the robot busy all that while.
                    mission.order_sent_at = at
                    mission.save(update_fields=['order_sent_at'])
                    return
                if mission.order_sent_at and reported - mission.order_sent_at.timestamp() > ORDER_ACCEPT_TIMEOUT_S:
                    errors = ', '.join(e.get('description') or e['type'] for e in view.live.get('errors') or [])
                    self._leave_run(mission, view, now)
                    why = f'{view.robot.name} did not take the order' + (f' ({errors})' if errors else '')
                    self._refused(mission, view, at, errors or 'no reason given')
                    if own:
                        return self._end(mission, Status.FAILED, at, why)
                    if mission.status in LOADED_OR_LATER:
                        # Its load is aboard: no other robot can do it. It is sent again from where the robot is.
                        self.replan.add(view.robot.pk)
                        return
                    self._requeue(mission, at, why)
                return
            self.refusals.pop(view.robot.pk, None)   # it took this one
            if charge:
                self.charging.follow(mission, view, now, at, out)
            elif mission.kind == Mission.Kind.PATROL:
                self.patrol.follow(mission, view, now, at)
            elif mission.kind == Mission.Kind.TRANSPORT:
                self._follow_transport(mission, view, now, at)
            else:
                self._follow_uv(mission, view, now, at, out)

    def _follow_transport(self, mission, view, now, at):
        actions = view.live.get('actions') or {}
        if (view.robot.pk in self.replan or actions.get(f'{mission.order_id}-cancel') is not None
                or self.taken_over.get(mission.pk, (None, None))[1] == mission.order_id):
            # The FMS cancelled this order to send the work again (a way closed, the 60 s reroute, a run that lost
            # a mission). VDA 5050 reports every action of a cancelled order not yet done as FAILED: those are
            # the cancel's, not a pick or drop that failed. Found when GZ01 was rerouted (WIP-0001 step 7).
            # Likewise an order a robot dropped by itself (_order_dropped).
            return
        pick, drop = actions.get(orders.pick_id(mission)), actions.get(orders.drop_id(mission))
        if 'FAILED' in (pick, drop):
            which = 'load' if pick == 'FAILED' else 'unload'
            if drop == 'FAILED':
                # Nobody took the load (ICD Draft 3): it is still aboard, and its compartment takes no new pick
                # until the robot's state.loads shows it gone.
                where = mission.compartment or 1
                self.aboard.setdefault(view.key, set()).add(str(where))
                alerts.raise_alert(f'aboard:{view.key}:{where}', Alert.Kind.MISSION_FAILED, Alert.Severity.CRITICAL,
                                   f'The load for mission {mission.pk} is still on {view.robot.name} (compartment '
                                   f'{where}): nobody took it at {mission.destination.name}. Someone must take it off.',
                                   robot=view.robot, mission=mission, at=at)
            if pick == 'FAILED':
                # Nothing aboard to deliver (ICD: after a failed pick the robot waits for its next order): its
                # order is cancelled, so it does not drive on to the destination; the rest of a run is sent again.
                self._leave_run(mission, view, now)
            failed = orders.pick_id(mission) if pick == 'FAILED' else orders.drop_id(mission)
            return self._end(mission, Status.FAILED, at, f'{view.robot.name} could not {which}{because(view, failed)}')
        started, done = ('RUNNING', 'FINISHED'), 'FINISHED'
        # (from, condition, to, task finished, task started): followed as far as the robot has got.
        steps = [(Status.ASSIGNED, True, Status.TO_SOURCE, None, 1),
                 (Status.TO_SOURCE, pick in started, Status.AT_SOURCE, 1, 2),
                 (Status.AT_SOURCE, pick == done, Status.LOADED, 2, None),
                 (Status.LOADED, True, Status.IN_TRANSIT, None, 3),
                 (Status.IN_TRANSIT, drop in started, Status.AT_DESTINATION, 3, 4),
                 (Status.AT_DESTINATION, drop == done, Status.DELIVERED, 4, None)]
        moved = False
        for frm, ok, to, finish, start in steps:   # in lifecycle order, so one pass goes as far as it can
            if mission.status == frm and ok:
                transition(mission, to, at=at)
                self._tasks(mission, start, finish, at)
                moved = True
        if mission.status == Status.DELIVERED:
            return self._end(mission, Status.CLOSED, at, f'delivered by {view.robot.name}')
        if moved:
            mission.save()

    def _follow_uv(self, mission, view, now, at, out):
        target = view.routes.station_node.get(mission.destination_id)
        if mission.status == Status.ASSIGNED:
            transition(mission, Status.TO_AREA, at=at)
            mission.save()
        if mission.status == Status.TO_AREA and view.order_done and view.node == target:
            transition(mission, Status.AT_AREA, at=at)
            self._tasks(mission, 2, 1, at)
            mission.save()
        if mission.status == Status.AT_AREA:
            # Rule 1: the FMS's own conditions. The robot is online (heartbeat current), it is on the
            # mission's station, and the station is outside every UV-prohibited zone.
            if view.node != target or view.routes.uv_prohibited_at(target):
                return self._end(mission, Status.FAILED, at, 'the lamp conditions do not hold at the station')
            remaining = max(1.0, (mission.duration_s or 0) - mission.irradiated_s)
            out.append((view.key, 'instantActions', orders.instant(
                orders.action('startIrradiation', f'm{mission.pk}-uv', 'NONE', duration_s=round(remaining, 1)))))
            transition(mission, Status.IRRADIATING, at=at, reason=f'lamp asked for {remaining:.0f} s')
            mission.save()
            self.lamp[mission.pk] = (now, now, False)
            return
        if mission.status == Status.IRRADIATING:
            started, last, was_on = self.lamp.get(mission.pk, (now, now, False))
            on = bool(view.live.get('lamp_on'))
            action = (view.live.get('actions') or {}).get(f'm{mission.pk}-uv')
            why = because(view, f'm{mission.pk}-uv')
            # After a gap (link lost, fleet stop) with the lamp now off, when it went off is not known: the gap
            # is not lamp time, whatever the action's status says. Too little is safe; too much is not.
            if was_on and (on or now - last <= UV_SAMPLE_GAP_S):
                mission.irradiated_s += max(0.0, now - last)
            self.lamp[mission.pk] = (started, now, on)
            if action == 'FAILED' and not was_on and not mission.irradiated_s:
                return self._end(mission, Status.FAILED, at, f'{view.robot.name} refused to start its lamp{why}')
            if not on:
                if mission.irradiated_s >= (mission.duration_s or 0) - UV_TOLERANCE_S:
                    transition(mission, Status.COMPLETED, at=at, reason=f'lamp on for {mission.irradiated_s:.0f} s')
                    self._tasks(mission, None, 2, at)
                    return self._end(mission, Status.CLOSED, at, 'irradiation completed')
                if was_on or mission.irradiated_s > 0:
                    return self._end(mission, Status.FAILED, at,
                                     f'irradiation interrupted after {mission.irradiated_s:.0f} s of '
                                     f'{mission.duration_s:.0f} s{why}')
                if now - started > LAMP_START_TIMEOUT_S:
                    return self._end(mission, Status.FAILED, at, f'{view.robot.name} did not turn its lamp on')
            mission.save()

    def _taken_over(self, mission, view, mode, now, at):
        """A person has taken a transport's robot over (ICD, Manual and service modes; Darren, 14 December 2026).
        The robot drops its order on any takeover, its actions FAILED (amr CONVENTIONS 21): those are not a pick or
        drop that failed. SERVICE (maintenance): the mission fails and staff are alerted, with the load still
        aboard if it had one. MANUAL (someone moving it, say out of a bed's way): the mission stays with it and its
        run is sent again from where it stands once it is back in AUTOMATIC (_replan_runs), loaded or not; an
        alert if it is not back within MANUAL_ALERT_S."""
        name = view.robot.name
        if mode == 'SERVICE':
            self.taken_over.pop(mission.pk, None)
            alerts.clear_alert(f'manual:{view.key}', at=at)
            self._leave_run(mission, view, now)
            if mission.status in LOADED_OR_LATER:
                where = mission.compartment or 1
                self.aboard.setdefault(view.key, set()).add(str(where))
                alerts.raise_alert(f'aboard:{view.key}:{where}', Alert.Kind.MISSION_FAILED, Alert.Severity.CRITICAL,
                                   f'The load for mission {mission.pk} is still on {name} (compartment {where}): '
                                   f'it was taken into service mode before delivering it. Someone must take it off.',
                                   robot=view.robot, mission=mission, at=at)
            return self._end(mission, Status.FAILED, at, f'{name} was taken into service mode')
        self._order_dropped(mission, view, now, 'robot in manual mode: its mission kept, sent again when back')
        if now - self.taken_over[mission.pk][0] >= MANUAL_ALERT_S:
            alerts.raise_alert(f'manual:{view.key}', Alert.Kind.FAULT, Alert.Severity.WARNING,
                               f'{name} has been in manual mode for over {round(MANUAL_ALERT_S / 60)} minutes with '
                               f'mission {mission.pk}. The mission is sent again once it is back in automatic.',
                               robot=view.robot, mission=mission, at=at)

    def _order_dropped(self, mission, view, now, why):
        """The robot has dropped its order by itself, its actions FAILED (taken into MANUAL, or navigationDown, ICD):
        those are not a pick or drop that failed. The mission stays with it, and its run is sent again from where
        it stands once it is well (_replan_runs)."""
        if mission.pk in self.taken_over:
            return
        self.taken_over[mission.pk] = (now, mission.order_id)
        self.traffic.cancel(view.key, now, mission.order_id)   # it dropped the order: traffic lets go of it
        self.replan.add(view.robot.pk)
        fleetlog.log(logger, logging.WARNING, why, robot=view.key, mission=mission.pk)

    def _back_from_manual(self, mission, view, at):
        """Back in AUTOMATIC, or its navigation back: the alert, if any, clears; it is over once the run has been
        sent again."""
        alerts.clear_alert(f'manual:{view.key}', at=at)
        if mission.order_id != self.taken_over[mission.pk][1]:
            del self.taken_over[mission.pk]

    def _taken_over_unasked(self, views, now):
        """A robot taken over (MANUAL, SERVICE), or whose navigation went down, on a trip no mission asked for, parking
        or moving aside for traffic: it dropped the order (amr CONVENTIONS 21), so the trip is let go of, and once it is back in
        AUTOMATIC it is parked afresh (_park). Missions' own orders are dealt with in _follow (_taken_over).
        Found in WIP-0001 step 7: GZ01, put in MANUAL on its way to park, got nothing after AUTOMATIC."""
        for pk, view in views.items():
            if not view.live.get('online') or not (view.live.get('operating_mode') in ('MANUAL', 'SERVICE')
                                                   or _navigation_down(view)):
                continue
            plan = self.traffic.plans.get(view.key)
            if plan is not None and plan.kind in ('park', 'nudge') and plan.cancelled_at is None:
                self.traffic.cancel(view.key, now, plan.order_id)
                self.parking.pop(pk, None)
                fleetlog.log(logger, logging.INFO, f'robot taken over on a {plan.kind} trip: trip dropped',
                             robot=view.key, order=plan.order_id)

    def _held_alerts(self, views, active, now):
        """An alert for a robot that has reported stuck for STUCK_ALERT_S, or pathBlocked for BLOCKED_ALERT_S (one
        with a way round has been sent it by then, _reroute_blocked), cleared once it stops reporting it. Not the
        traffic's 'kept waiting' alert: these robots are not waiting for other robots."""
        if self.held_since is None:   # alerts left open by the fleetcore before this one: cleared here once over
            self.held_since = {key: now for key in Alert.objects.filter(cleared_at__isnull=True).filter(
                Q(key__startswith='robot-stuck:') | Q(key__startswith='robot-blocked:')).values_list('key', flat=True)}
        missions = {m.robot_id: m for m in active if m.status in WITH_ROBOT}
        for pk, view in views.items():
            if not view.live.get('online'):
                continue   # offline has its own alert; these stay as they were until the robot is heard again
            errors = {e.get('type'): e for e in view.live.get('errors') or []}
            for error, prefix, limit, what, otherwise in (
                    ('stuck', 'robot-stuck', STUCK_ALERT_S, 'reported stuck', 'no progress along its path'),
                    ('pathBlocked', 'robot-blocked', BLOCKED_ALERT_S, 'been blocked', 'something is in its way')):
                key = f'{prefix}:{view.key}'
                if error not in errors:
                    if self.held_since.pop(key, None) is not None:
                        alerts.clear_alert(key, at=_dt(now))
                    continue
                if now - self.held_since.setdefault(key, now) < limit:
                    continue
                mission = missions.get(pk)
                with_ = f' with mission {mission.pk}' if mission else ''
                alerts.raise_alert(key, Alert.Kind.FAULT, Alert.Severity.WARNING,
                                   f'{view.robot.name} has {what}{with_} for over {round(limit / 60)} minutes: '
                                   f'{(errors[error].get("description") or otherwise).rstrip(". ")}. '
                                   f'Someone should look at it.', robot=view.robot, mission=mission, at=_dt(now))

    def _robot_trouble(self, mission, view, now, at):
        if mission.status in LOADED_OR_LATER or mission.status == Status.IRRADIATING:
            if view.robot.status != Robot.Status.ACTIVE:
                self._end(mission, Status.FAILED, at, f'{view.robot.name} was taken out of service with the '
                                                      f'mission under way')
            return   # it stays with its robot, which goes on when it recovers
        self._leave_run(mission, view, now)   # sent when the robot can hear it
        self._requeue(mission, at, f'{view.robot.name}: {view.problem}')

    def _leave_run(self, mission, view, now):
        """A mission's order is cancelled. If others of its run are still on the robot, the robot is sent what is
        left of the run once it has stopped (_replan_runs)."""
        self.traffic.cancel(view.key, now, mission.order_id)
        if mission.order_id and Mission.objects.filter(robot_id=view.robot.pk, order_id=mission.order_id,
                                                       status__in=WITH_ROBOT).exclude(pk=mission.pk).exists():
            self.replan.add(view.robot.pk)

    def _turn_back(self, views, now):
        """A robot whose way already released to it has been closed (an obstacle in front of it long enough to be
        semi-static, apps.map.changes) cannot be rerouted by an order update: its order is cancelled and its work
        sent again another way. Transport: what is left of its run, once it has stopped (_replan_runs); a charge
        ends (the next step sends it to a charger again); a patrol ends; a trip to park is forgotten, to be sent
        again; a UV clean not yet begun goes back to the queue."""
        by_key = {v.key: v for v in views.values()}
        for key in sorted(self.traffic.stranded):
            view, plan = by_key.get(key), self.traffic.plans.get(key)
            if view is None or plan is None or plan.cancelled_at is not None:
                continue
            self._send_another_way(view, plan, now, 'way closed ahead: order cancelled, sent again another way')

    def _position_set(self, views, now):
        """An operator has set a robot's position: its order is from where it thought it was, so it is cancelled
        (fleetcore sends cancelOrder ahead of initPosition) and its work is sent again from where it is. Found in
        WIP-0001 step 7: GZ01, set after it got lost, tried to drive its old order (mission 2946)."""
        positioned, self.positioned = self.positioned, set()
        for view in views.values():
            plan = self.traffic.plans.get(view.key)
            if view.key in positioned and plan is not None and plan.cancelled_at is None:
                self._send_another_way(view, plan, now, 'position set by an operator: order cancelled, sent again',
                                       'its position was set by an operator')

    def _send_another_way(self, view, plan, now, why, ended='its way was closed'):
        """Cancels the robot's order and sends its work again, by the routes it has now (_turn_back)."""
        key, pk, at = view.key, view.robot.pk, _dt(now)
        missions = list(Mission.objects.filter(robot_id=pk, order_id=plan.order_id).exclude(status__in=FINAL))
        fleetlog.log(logger, logging.WARNING, why, robot=key, order=plan.order_id, missions=[m.pk for m in missions])
        self.traffic.cancel(key, now, plan.order_id)
        self.parking.pop(pk, None)
        for m in missions:
            if m.kind == Mission.Kind.TRANSPORT and m.status in WITH_ROBOT:
                self.replan.add(pk)
            elif m.kind == Mission.Kind.CHARGE and m.status in CHARGE_ACTIVE:
                self.charging.end_for(m, view, now, 'its way to the charger was closed'
                                      if ended == 'its way was closed' else ended)
            elif m.kind == Mission.Kind.PATROL:
                self._end(m, Status.CLOSED, at, f'ended: {ended}')
                self.patrol._active.pop(pk, None)
            elif m.status in (Status.ASSIGNED, Status.TO_AREA):
                with transaction.atomic():
                    self._requeue(m, at, f'{view.robot.name}: {ended}')

    def _reroute_blocked(self, views, now):
        """A robot that has reported pathBlocked on the same edge of its order for BLOCKED_REROUTE_S is sent
        another way if there is one: the edge is kept out of its routes for BLOCKED_AVOID_S, its order cancelled
        and its work sent again (as _turn_back). With no way round it waits, and the map change rules decide."""
        seen = set()
        for view in views.values():
            key, plan = view.key, self.traffic.plans.get(view.key)
            if (view.problem or view.stale or view.version is None or plan is None or plan.cancelled_at is not None
                    or not any(e.get('type') == 'pathBlocked' for e in view.live.get('errors') or [])):
                continue
            edge = self._blocked_edge(view, plan)
            if edge is None:
                continue
            seen.add(key)
            was = self.blocked.get(key)
            if was is None or was[0] != edge:
                self.blocked[key] = (edge, now)
                continue
            if now - was[1] < BLOCKED_REROUTE_S:
                continue
            around = self._routes_for(view.version, view.robot, now, also=[edge])
            stops = {plan.nodes[i] for i in plan.actions if i > plan.progress} | {plan.nodes[-1]}
            if view.node is None or any(around.path(view.node, n) is None for n in stops):
                continue   # no way round: it waits, as before
            self.avoid.setdefault(view.robot.pk, {})[edge] = now + BLOCKED_AVOID_S
            del self.blocked[key]
            seen.discard(key)
            view.routes = around
            self._send_another_way(view, plan, now, f'blocked on {edge[0]}-{edge[1]} for '
                                   f'{now - was[1]:.0f} s: order cancelled, sent again another way')
        for key in [k for k in self.blocked if k not in seen]:
            del self.blocked[key]

    def _far_end(self, view):
        """The other end of the edge the robot says it is stopped on, with no order left (ICD, Stopped between
        nodes, 2), or None."""
        if not view.order_done:
            return None
        avoid = self.avoid.get(view.robot.pk, {})
        for e in view.live.get('errors') or []:
            named = (e.get('references') or {}).get('edgeId') if e.get('type') == 'pathBlocked' else None
            if not named:
                continue
            a, _, b = str(named).partition('-')
            if view.node not in (a, b) or tuple(sorted((a, b))) in avoid:
                continue
            other = b if view.node == a else a
            if view.routes.has(other) and (view.node, other) in view.routes.edges:
                return other
        return None

    @staticmethod
    def _blocked_edge(view, plan):
        """The edge of its order the robot says is blocked (errorReferences edgeId), else the one it is on."""
        edges = {tuple(sorted(plan.nodes[i:i + 2])) for i in range(plan.progress, len(plan.nodes) - 1)}
        for e in view.live.get('errors') or []:
            if e.get('type') != 'pathBlocked':
                continue
            named = (e.get('references') or {}).get('edgeId')
            if named:
                edge = tuple(sorted(str(named).split('-', 1)))
                if edge in edges:
                    return edge
        if plan.progress + 1 < len(plan.nodes):
            return tuple(sorted(plan.nodes[plan.progress:plan.progress + 2]))
        return None

    def _replan_runs(self, views, now):
        for pk in list(self.replan):
            view = views.get(pk)
            if view is None:
                self.replan.discard(pk)
                continue
            if (view.problem or view.stale or view.refusing or not view.order_done or self.traffic.busy(view.key)
                    or view.node is None or view.routes is None):
                continue   # once it has stopped, at a node, and traffic has let go of its old order
            self.replan.discard(pk)
            left = list(Mission.objects.filter(robot_id=pk, kind=Mission.Kind.TRANSPORT, status__in=WITH_ROBOT)
                        .select_related('source', 'destination'))
            if left:
                self._start_run(left, view, now, reason='the rest of its run, sent again')

    def _requeue(self, mission, at, reason):
        transition(mission, Status.QUEUED, at=at, reason=reason)
        mission.robot, mission.order_id, mission.order_sent_at, mission.assigned_at = None, '', None, None
        mission.run, mission.compartment = '', None
        mission.tasks.update(status=Task.State.PENDING, started_at=None, ended_at=None)
        mission.save()
        fleetlog.log(logger, logging.WARNING, 'mission back in the queue', mission=mission.pk, reason=reason)

    def _end(self, mission, to, at, reason):
        transition(mission, to, at=at, reason=reason)
        mission.ended_at = at
        if to in (Status.CANCELLED, Status.FAILED):
            mission.tasks.filter(status__in=[Task.State.PENDING, Task.State.RUNNING]).update(
                status=Task.State.FAILED if to == Status.FAILED else Task.State.SKIPPED, ended_at=at)
        mission.save()
        self.lamp.pop(mission.pk, None)
        level = logging.WARNING if to == Status.FAILED else logging.INFO
        fleetlog.log(logger, level, f'mission {to}', mission=mission.pk, reason=reason)
        if to == Status.FAILED:
            alerts.raise_alert(f'mission:{mission.pk}', Alert.Kind.MISSION_FAILED, Alert.Severity.WARNING,
                               f'Mission {mission.pk} failed: {reason}', robot=mission.robot, mission=mission,
                               floor=mission.source.floor if mission.source_id else None, at=at)

    @staticmethod
    def _tasks(mission, start, finish, at):
        if finish:
            mission.tasks.filter(sequence__lte=finish).exclude(status=Task.State.DONE).update(
                status=Task.State.DONE, ended_at=at)
        if start:
            mission.tasks.filter(sequence=start, status=Task.State.PENDING).update(status=Task.State.RUNNING,
                                                                                    started_at=at)

    def queued(self):
        """This step's queued missions not marked for cancelling, oldest first, less those assigned since. Read
        once a step (in _cancel_queued_requests), for allocating, patrol and charging."""
        if self._queued is None:
            self._queued = list(Mission.objects.filter(status=Status.QUEUED, cancel_requested=False)
                                .select_related('source', 'destination').order_by('requested_at', 'id'))
        return [m for m in self._queued if m.pk not in self._assigned]

    def _cancel_queued_requests(self, now):
        """Missions the API marked for cancelling between being queued and assigned."""
        queued = list(Mission.objects.filter(status=Status.QUEUED).select_related('source', 'destination')
                      .order_by('requested_at', 'id'))
        self._queued = [m for m in queued if not m.cancel_requested]
        for mission in queued:
            if not mission.cancel_requested:
                continue
            with transaction.atomic():
                mission = Mission.objects.select_for_update().get(pk=mission.pk)
                if mission.status == Status.QUEUED:
                    self._end(mission, Status.CANCELLED, _dt(now), 'cancelled at the operator\'s request')

    # Allocating.

    def _allocate(self, views, busy, now, out):
        # A robot charging is offered too once above its opportunistic level: a mission ends the charge.
        self._charging_now = {m.robot_id: m for m in Mission.objects.filter(
            kind=Mission.Kind.CHARGE, status=Status.CHARGING)}
        offered = {pk for pk, m in self._charging_now.items() if pk in views and
                   (views[pk].live.get('battery') or 0) >= views[pk].robot.model.charge_opportunistic_pct}
        free = [v for v in views.values() if not v.problem and not v.stale and not v.held
                and (v.robot.pk not in busy or v.robot.pk in offered)
                and v.order_done and not self.traffic.busy(v.key)]
        if not free:
            self.last_allocation = None
            return
        queued = [m for m in self.queued()
                  if not m.earliest_pickup or m.earliest_pickup.timestamp() <= now + EARLY_DISPATCH_S]
        # In service: robots that could take work now. Offline, faulted or unlocalised robots are not, so a fleet
        # with one robot working is not made to keep it free for emergencies because others are switched off.
        in_service = sum(1 for v in views.values() if not v.problem)
        offers = {v.robot.pk: v for v in free}
        offer_list = [allocator.Offer(id=v.robot.pk, capabilities=frozenset(v.robot.model.capabilities),
                                      payload_kg=v.robot.model.payload_kg, battery_pct=v.live.get('battery'),
                                      floor_id=v.version.floor_id, must_pct=v.robot.model.charge_must_pct,
                                      opportunistic_pct=v.robot.model.charge_opportunistic_pct) for v in free]
        needs = self._needs_in_reach(queued, offer_list, now)
        if not needs:
            self.last_allocation = None
            return
        wanted = {n.id for n in needs}
        missions = {m.pk: m for m in queued if m.pk in wanted}

        def eta(need, offer):
            return self._eta(missions[need.id], offers[offer.id])

        result = allocator.allocate(needs, offer_list, eta, reserve=emergency_reserve(in_service))
        self.last_allocation = result
        taken = set(result.assignments)
        for mission_id, (robot_id, cost, eta_s) in result.assignments.items():
            pool = [m for pk, m in missions.items() if pk not in taken]
            run = self._fill(missions[mission_id], offers[robot_id], pool, now)
            taken.update(m.pk for m in run)
            self._assign(run, offers[robot_id], cost, eta_s, result.method, now, out)

    @staticmethod
    def _needs_in_reach(queued, offer_list, now):
        """The queued missions the allocator considers: those some free robot could do (its floor, capabilities
        and payload), at most QUEUE_LIMIT a floor, the most urgent first (the allocator's own cost of leaving
        them queued). Undoable missions, or another floor's, never hide the ones a free robot can take."""
        by_floor = {}
        for m in queued:
            need = allocator.Need(
                id=m.pk, priority=m.priority, waited_s=max(0.0, now - m.requested_at.timestamp()),
                latest_s=(m.latest_delivery.timestamp() - now) if m.latest_delivery else None,
                capabilities=needed_capabilities(m.kind, m.handling), mass_kg=m.mass_kg, floor_id=m.floor_id)
            if any(allocator.can_do(need, o) for o in offer_list):
                by_floor.setdefault(m.floor_id, []).append(need)
        needs = []
        for floor_needs in by_floor.values():   # queued is oldest first; sorted() keeps that among equals
            needs += sorted(floor_needs, key=allocator.defer_cost, reverse=True)[:QUEUE_LIMIT]
        return needs

    def _fill(self, anchor, view, pool, now):
        """The missions the robot takes from the anchor's source in one run, in drop order (runs.py)."""
        model, r = view.robot.model, view.routes
        free = len(free_compartments(view))
        if anchor.kind != Mission.Kind.TRANSPORT or free <= 1:
            return [anchor]
        source = r.station_node.get(anchor.source_id)
        can = set(model.capabilities)
        stops = {}
        for m in [anchor] + pool:
            node = r.station_node.get(m.destination_id)
            if node is None or (m is not anchor and (
                    m.kind != Mission.Kind.TRANSPORT or m.source_id != anchor.source_id or m.floor_id != anchor.floor_id
                    or not needed_capabilities(m.kind, m.handling) <= can)):
                continue
            stops[m.pk] = runs.Stop(id=m.pk, node=node, priority=m.priority, mass_kg=m.mass_kg,
                                    latest_s=(m.latest_delivery.timestamp() - now) if m.latest_delivery else None,
                                    hard=m.window_hard, waited_s=max(0.0, now - m.requested_at.timestamp()))
        if anchor.pk not in stops or source is None:
            return [anchor]

        def enough(run):
            still = 2 * len(run.stops) * HANDLING_S
            after = self.charging.to_nearest_s(view, run.stops[-1].node) if self.charging.chargers(view) else 0.0
            return energy.enough(model, view.live.get('battery'), energy.wh(model, run.robot_s - still, still, 0.0),
                                 energy.wh(model, after))

        run = runs.fill(stops.pop(anchor.pk), list(stops.values()), free, model.payload_kg,
                        r.seconds(view.node, source), source, r.seconds, HANDLING_S, enough)
        if run is None:
            return [anchor]
        by_pk = {m.pk: m for m in [anchor] + pool}
        return [by_pk[s.id] for s in run.stops]

    def _eta(self, mission, view):
        """Seconds until the robot would have done the mission; inf if it cannot, including when it would not
        then reach a charger with its reserve left (FMS-NRG-02). On a floor with no chargers only the mission
        itself is counted: there is nowhere to charge either way."""
        r, model = view.routes, view.robot.model
        if mission.kind == Mission.Kind.TRANSPORT:
            src, dst = r.station_node.get(mission.source_id), r.station_node.get(mission.destination_id)
            if src is None or dst is None or not free_compartments(view):
                return allocator.INF   # (no compartment free: a load is still aboard from a failed drop)
            travel, still, lamp, end = r.seconds(view.node, src) + r.seconds(src, dst), 2 * HANDLING_S, 0.0, dst
        else:
            end = r.station_node.get(mission.destination_id)
            if end is None:
                return allocator.INF
            travel, still, lamp = r.seconds(view.node, end), 0.0, mission.duration_s or 0.0
        if travel == allocator.INF:
            return allocator.INF
        after = self.charging.to_nearest_s(view, end) if self.charging.chargers(view) else 0.0
        if not energy.enough(model, view.live.get('battery'), energy.wh(model, travel, still, lamp),
                             energy.wh(model, after)):
            return allocator.INF
        if lamp and not energy.enough_for_lamp(model, view.live.get('battery'), energy.wh(model, travel, still, lamp)):
            return allocator.INF
        return travel + still + lamp

    def _assign(self, run, view, cost, eta_s, method, now, out):
        """run: the missions the robot takes, in drop order (one, unless it carries several, runs.py)."""
        r = view.routes
        with transaction.atomic():
            run = list(Mission.objects.select_for_update(of=('self',)).filter(pk__in=[m.pk for m in run]).select_related(
                'source', 'destination'))
            order = {m.pk: i for i, m in enumerate(run)}
            run = sorted((m for m in run if m.status == Status.QUEUED and not m.cancel_requested), key=lambda m: order[m.pk])
            if not run:
                return
            self._assigned.update(m.pk for m in run)
            mission = run[0]
            order_id = f'm{mission.pk}-{int(now * 1000)}'
            free = free_compartments(view)
            if len(run) > 1:   # numbered before the order is made: each pick and drop names its compartment
                for i, m in enumerate(run):
                    m.run, m.compartment = order_id, free[i]
            elif mission.kind == Mission.Kind.TRANSPORT and free and free[0] != 1:
                mission.compartment = free[0]   # compartment 1 still holds a load from a failed drop
            if mission.kind == Mission.Kind.TRANSPORT:
                plan = self._run_plan(order_id, run, view, picks=run)
            else:
                avoid = self.traffic.idle_nodes(view.version.floor_id) - {view.node}
                path = r.path(view.node, r.station_node[mission.destination_id], avoid)
                plan = Plan(order_id, path, priority=mission.priority)
            at = _dt(now)
            together = f' with {len(run) - 1} other mission(s) from {mission.source.name}' if len(run) > 1 else ''
            for i, m in enumerate(run):
                m.robot = view.robot
                transition(m, Status.ASSIGNED, at=at,
                           reason=f'{view.robot.name}, done in about {eta_s:.0f} s ({method}){together}')
                m.order_id, m.order_sent_at, m.assigned_at = order_id, at, at
                m.map_version = view.version
                m.estimate = {'cost': round(cost, 1), 'eta_s': round(eta_s, 1), 'method': method,
                              'done_by': (at.timestamp() + eta_s)}
                m.save()
                self._tasks(m, 1, None, at)
        session = getattr(self, '_charging_now', {}).get(view.robot.pk)
        if session is not None:
            self.charging.end_for(session, view, now, f'for mission {mission.pk}')
        self.parking.pop(view.robot.pk, None)
        self.idle_since.pop(view.robot.pk, None)
        self.traffic.start(view.key, plan, now)
        fleetlog.log(logger, logging.INFO, 'mission assigned', robot=view.key, mission=mission.pk,
                     eta_s=round(eta_s, 1), method=method, **({'run': [m.pk for m in run]} if len(run) > 1 else {}))

    def _run_plan(self, order_id, run, view, picks):
        """The route and actions for transport missions in drop order: to their source and a pick for each in
        picks (if any), then a drop at each destination in turn."""
        r = view.routes
        avoid = self.traffic.idle_nodes(view.version.floor_id) - {view.node}
        many = view.robot.model.compartments > 1
        secured = {'secured': True} if view.robot.model.compartments_lock else {}
        # How long the robot waits for its confirm button, set per site (ICD Draft 3: pick and drop).
        wait = {'confirmTimeout_s': view.version.floor.site.confirm_timeout_s}

        def params(m):
            if not many:
                return wait
            return {'lhd': str(m.compartment or 1), 'loadId': f'mission-{m.pk}', **secured, **wait}
        path, actions = [view.node], {}
        if picks:
            path = r.path(view.node, r.station_node[run[0].source_id], avoid)
            actions[len(path) - 1] = [orders.action('pick', orders.pick_id(m), **params(m)) for m in picks]
        for m in run:
            leg = r.path(path[-1], r.station_node[m.destination_id], avoid)
            path += leg[1:]
            actions.setdefault(len(path) - 1, []).append(orders.action('drop', orders.drop_id(m), **params(m)))
        return Plan(order_id, path, actions, priority=min((m.priority for m in run), key=_rank))

    def _start_run(self, left, view, now, reason):
        """Sends a robot what is left of its run: loaded missions straight to their drops; any not yet picked to
        the source first. Statuses an interrupted pick or drop had moved on are moved back."""
        loaded = [m for m in left if m.status in LOADED_OR_LATER]
        to_pick = [m for m in left if m not in loaded]
        source = view.routes.station_node.get(left[0].source_id)
        if to_pick and source is None:
            for m in to_pick:   # its source is off the map now: back in the queue, to be checked again
                with transaction.atomic():
                    self._requeue(m, _dt(now), 'its source cannot be reached')
            left, to_pick = loaded, []
            if not left:
                return
        stops = [runs.Stop(id=m.pk, node=view.routes.station_node.get(m.destination_id), priority=m.priority,
                           latest_s=(m.latest_delivery.timestamp() - now) if m.latest_delivery else None)
                 for m in left]
        start = source if to_pick else view.node
        plan = runs.plan(stops, view.routes.seconds(view.node, source) if to_pick else 0.0, start,
                         view.routes.seconds, HANDLING_S, loaded={m.pk for m in loaded})
        order = {s.id: i for i, s in enumerate(plan.stops)} if plan else {m.pk: i for i, m in enumerate(left)}
        left = sorted(left, key=lambda m: order[m.pk])
        order_id = f'm{left[0].pk}-{int(now * 1000)}'
        at = _dt(now)
        with transaction.atomic():
            for m in left:
                if m.status == Status.AT_SOURCE:
                    transition(m, Status.TO_SOURCE, at=at, reason=reason)
                elif m.status == Status.AT_DESTINATION:
                    transition(m, Status.IN_TRANSIT, at=at, reason=reason)
                m.order_id, m.order_sent_at = order_id, at
                m.save()
        self.traffic.start(view.key, self._run_plan(order_id, left, view, picks=[m for m in left if m in to_pick]), now)
        fleetlog.log(logger, logging.INFO, 'run sent again', robot=view.key, missions=[m.pk for m in left])

    # Parking.

    def _park(self, views, busy, now, out):
        for view in views.values():
            pk = view.robot.pk
            if (view.problem or view.stale or view.held or pk in busy or not view.order_done
                    or self.traffic.busy(view.key)):
                self.idle_since.pop(pk, None)
                continue
            trip = self.parking.get(pk)
            if trip and view.node != trip[0] and view.live.get('order_id') == trip[1]:
                continue   # on its way
            since = self.idle_since.setdefault(pk, now)
            if now - since < IDLE_BEFORE_PARK_S:
                continue
            if self.patrol.instead_of_parking(view, now):
                continue   # FMS-MCH-05: part of its floor has gone unobserved too long
            if trip and (view.node == trip[0] or view.live.get('order_id') == trip[1]):
                continue   # parked
            spaces = self._parking_nodes(view)
            if view.node in spaces:
                self.parking[pk] = (view.node, view.live.get('order_id'))
                continue
            # Robots on this floor only: floors built from one layout share node names (CONVENTIONS 121).
            floor = view.version.floor_id
            here = {v.robot.pk for v in views.values() if v.version is not None and v.version.floor_id == floor}
            taken = {v.node for v in views.values() if v.robot.pk != pk and v.robot.pk in here} | {
                node for other, (node, _) in self.parking.items() if other != pk and other in here}
            demand = self._demand_at(view, now)
            options = []
            for n in spaces - taken:
                trip = view.routes.seconds(view.node, n)
                if trip < allocator.INF:
                    options.append((PARK_TRAVEL_WEIGHT * trip + self._demand_s(view, n, demand), n))
            if not options:
                continue
            node = min(options)[1]
            order_id = f'park-{pk}-{int(now * 1000)}'
            avoid = self.traffic.idle_nodes(view.version.floor_id) - {view.node, node}
            self.traffic.start(view.key, Plan(order_id, view.routes.path(view.node, node, avoid), priority='park',
                                              kind='park'), now)
            self.parking[pk] = (node, order_id)
            self.idle_since.pop(pk, None)
            fleetlog.log(logger, logging.INFO, 'sent to park', robot=view.key, node=node)

    def _demand_at(self, view, now):
        """{node: how many missions began there} on the robot's floor in the last DEMAND_WINDOW_S: the pickup
        of a transport, the station of a UV clean. The recent past stands in for the forecast for now."""
        floor = view.version.floor_id
        if floor not in self._demand:
            counts = {}
            recent = Mission.objects.filter(floor_id=floor, requested_at__gte=_dt(now - DEMAND_WINDOW_S))                 .exclude(kind=Mission.Kind.CHARGE).values_list('kind', 'source_id', 'destination_id')
            for kind, source, destination in recent:
                node = view.routes.station_node.get(source if kind == Mission.Kind.TRANSPORT else destination)
                if node is not None:
                    counts[node] = counts.get(node, 0) + 1
            self._demand[floor] = counts
        return self._demand[floor]

    @staticmethod
    def _demand_s(view, space, demand):
        """Average seconds from a parking space to where missions began (0 with no demand to go by)."""
        total = sum(demand.values())
        if not total:
            return 0.0
        seconds = sum(count * view.routes.seconds(space, node) for node, count in demand.items())
        return seconds / total if seconds < allocator.INF else allocator.INF

    def _parking_nodes(self, view):
        floor = view.version.floor_id
        if floor in self._spaces:
            return self._spaces[floor]
        ids = Station.objects.filter(floor_id=view.version.floor_id, kind=Station.Kind.PARKING,
                                     is_active=True).values_list('pk', flat=True)
        self._spaces[floor] = {view.routes.station_node[i] for i in ids if i in view.routes.station_node}
        return self._spaces[floor]


def _rank(priority):
    return {'emergency': 0, 'high': 1, 'normal': 2, 'low': 3}.get(priority, 2)


def _dt(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc)
