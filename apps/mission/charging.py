"""Charging (FMS spec 10): the dispatcher's charge decisions, each step, and following charge missions.

A charge is a mission the FMS gives itself (kind `charge`, via `fms`): to the charger, dock, startCharging,
then charging until full. Its charger is reserved by it (one charge mission per charger, a database
constraint: FMS-NRG-04). Its lifecycle: requested, assigned, to_charger, charging, closed (or cancelled,
failed).

Who charges (FMS-NRG-03, the robot model's levels):

- critical: unstarted work (a mission not yet at its source or area) goes back to the queue, and the robot
  goes to the nearest free charger at once; a loaded payload or a lamp already on goes on (decision 68);
- must charge: given no new mission (the allocator) and sent to charge as soon as it is free;
- opportunistic: sent to charge once idle for IDLE_BEFORE_CHARGE_S, instead of parking (FMS-SCH-06). While
  missions are waiting, at most PEAK_CHARGING_FRACTION of the robots in service charge at once
  (FMS-NRG-04); must and critical are never held back.

The most urgent go first, then the lowest battery. A robot that must charge and finds every charger taken
makes a robot charging only for opportunity give up its charger (it is sent to park). A robot charging is
offered for missions once above its opportunistic level: taking one ends the charge (stopCharging).

A robot below must-charge that cannot reach any charger is a critical alert for an operator; so is a robot
below critical (cleared as it charges)."""
import logging
import math

from django.conf import settings
from django.db import transaction

from apps.core import fleetlog
from apps.fleet import alerts
from apps.fleet.models import Alert
from apps.site.models import Station

from apps.traffic.manager import Plan

from . import energy, orders
from .energy import Level
from .intake import transition
from .models import CHARGE_ACTIVE, Mission, Status, Task

logger = logging.getLogger('fleet.dispatch')

IDLE_BEFORE_CHARGE_S = 10.0
FULL_PCT = 98.0               # a charge ends here (a battery's last per cent is slow)
MAKE_WAY_MARGIN_PCT = 10.0    # a robot charging for opportunity gives way only if this far above must-charge
PRIORITY = {Level.CRITICAL: 'high', Level.MUST: 'normal', Level.OPPORTUNISTIC: 'park'}


def dock_id(mission):
    return f'm{mission.pk}-dock'


def charge_id(mission):
    return f'm{mission.pk}-charge'


def peak_fraction():
    return settings.FLEET_PEAK_CHARGING_FRACTION


class Charging:

    def __init__(self, dispatcher):
        self.d = dispatcher
        self.restarted = set()     # charge mission ids already asked to start charging again
        self.critical = set()      # robot keys with an open battery-critical alert
        self.no_charger = set()    # robot keys with an open no-charger alert
        self._chargers = {}        # floor id -> {node: station id}, for one step

    def new_step(self):
        self._chargers = {}

    # Where the chargers are.

    def chargers(self, view):
        floor = view.version.floor_id
        if floor not in self._chargers:
            ids = Station.objects.filter(floor_id=floor, kind=Station.Kind.CHARGER, is_active=True) \
                .values_list('pk', flat=True)
            self._chargers[floor] = {view.routes.station_node[i]: i for i in ids if i in view.routes.station_node}
        return self._chargers[floor]

    def to_nearest_s(self, view, node):
        """Seconds from node to the nearest charger on the robot's floor (inf if none is reachable)."""
        return min((view.routes.seconds(node, n) for n in self.chargers(view)), default=math.inf)

    # Following a charge mission (called by the dispatcher's _follow, inside its transaction, after it has
    # dealt with cancelling, robot trouble and an order not taken).

    def follow(self, mission, view, now, at, out):
        actions = view.live.get('actions') or {}
        dock, charge = actions.get(dock_id(mission)), actions.get(charge_id(mission))
        if mission.status == Status.ASSIGNED:
            transition(mission, Status.TO_CHARGER, at=at)
            self.d._tasks(mission, 1, None, at)
        if dock == 'FAILED' or charge == 'FAILED':
            return self.d._end(mission, Status.FAILED, at,
                               f'{view.robot.name} could not {"dock" if dock == "FAILED" else "start charging"}'
                               + self.d.because(view, dock_id(mission) if dock == 'FAILED' else charge_id(mission)))
        battery = view.live.get('battery')
        if mission.status == Status.TO_CHARGER and charge == 'FINISHED' and view.live.get('charging'):
            transition(mission, Status.CHARGING, at=at, reason=f'from {battery:.0f}%' if battery is not None else '')
            self.d._tasks(mission, 3, 2, at)
        if mission.status == Status.CHARGING:
            model = view.robot.model
            if battery is not None and (battery >= FULL_PCT or (not view.live.get('charging')
                                                                and battery >= model.charge_opportunistic_pct)):
                self.d._tasks(mission, None, 3, at)
                return self.d._end(mission, Status.CLOSED, at, f'charged to {battery:.0f}%')
            if not view.live.get('charging'):
                if mission.pk in self.restarted:
                    return self.d._end(mission, Status.FAILED, at, f'{view.robot.name} stopped charging at '
                                                                   f'{battery if battery is not None else "?"}%')
                self.restarted.add(mission.pk)
                out.append((view.key, 'instantActions', orders.instant(
                    orders.action('startCharging', f'{charge_id(mission)}-again', 'NONE'))))
        mission.save()

    # Robots in trouble with unstarted work.

    def give_up_for_critical(self, active, views, now, busy):
        """A robot below critical gives back a mission it has not started (FMS-NRG-03). Returns the robot
        ids freed."""
        freed = set()
        for mission in active:
            view = views.get(mission.robot_id)
            if (view is None or view.problem or view.stale or mission.kind == Mission.Kind.CHARGE
                    or mission.status not in (Status.ASSIGNED, Status.TO_SOURCE, Status.TO_AREA)
                    or energy.level(view.robot.model, view.live.get('battery')) != Level.CRITICAL):
                continue
            with transaction.atomic():
                mission = Mission.objects.select_for_update().get(pk=mission.pk)
                if mission.status not in (Status.ASSIGNED, Status.TO_SOURCE, Status.TO_AREA):
                    continue
                self.d.traffic.cancel(view.key, now, mission.order_id)
                self.d._requeue(mission, _dt(now), f'{view.robot.name}: battery critical '
                                                   f'({view.live["battery"]:.0f}%), gone to charge')
            busy.discard(view.robot.pk)
            freed.add(view.robot.pk)
        return freed

    # Who goes to charge.

    def step(self, views, busy, now, out):
        sessions = {m.robot_id: m for m in Mission.objects.filter(kind=Mission.Kind.CHARGE, status__in=CHARGE_ACTIVE)
                    .select_related('destination')}
        reserved = {m.destination_id for m in sessions.values()}
        self._battery_alerts(views, sessions, now)
        in_service = sum(1 for v in views.values() if not v.problem and v.version is not None)
        demand = bool(self.d.queued())
        limit = max(1, math.floor(peak_fraction() * in_service)) if demand else math.inf
        candidates = []
        for view in views.values():
            pk = view.robot.pk
            if (view.problem or view.stale or view.held or pk in busy or pk in sessions or not view.order_done
                    or self.d.traffic.busy(view.key) or view.routes is None):
                continue
            need = energy.level(view.robot.model, view.live.get('battery'))
            if need == Level.FINE:
                continue
            if need == Level.OPPORTUNISTIC:
                since = self.d.idle_since.setdefault(pk, now)
                if now - since < IDLE_BEFORE_CHARGE_S:
                    continue
            candidates.append((-need, view.live.get('battery'), pk, view))
        charging = len(sessions)
        for minus_need, _, _, view in sorted(candidates, key=lambda c: c[:3]):
            need = Level(-minus_need)
            if need == Level.OPPORTUNISTIC and charging >= limit:
                continue
            charger = self._free_charger(view, views, reserved)
            if charger is None:
                if need >= Level.MUST:
                    self._no_charger(view, views, sessions, need, now, busy)
                continue
            node, station = charger
            self._send(view, node, station, need, now)
            reserved.add(station)
            charging += 1

    def _free_charger(self, view, views, reserved):
        # Robots on this floor only: floors built from one layout share node names (CONVENTIONS 121).
        floor = view.version.floor_id
        occupied = {v.node for v in views.values() if v.robot.pk != view.robot.pk and v.node
                    and v.version is not None and v.version.floor_id == floor}
        options = [(view.routes.seconds(view.node, n), n, station) for n, station in self.chargers(view).items()
                   if station not in reserved and n not in occupied]
        options = [o for o in options if o[0] < math.inf]
        if not options:
            return None
        _, node, station = min(options)
        return node, station

    def _no_charger(self, view, views, sessions, need, now, busy):
        """Every charger is taken or none can be reached. A robot charging only for opportunity, well above its
        must-charge level, gives way; if there is no charger the robot can reach at all, an operator is told."""
        if self.to_nearest_s(view, view.node) == math.inf:
            if view.key not in self.no_charger:
                self.no_charger.add(view.key)
                alerts.raise_alert(f'charger:{view.key}', Alert.Kind.BATTERY, Alert.Severity.CRITICAL,
                                   f'{view.robot.name} needs to charge ({view.live.get("battery", 0):.0f}%) but '
                                   f'can reach no charger', robot=view.robot, at=now)
            return
        floor = view.version.floor_id
        battery = view.live.get('battery') or 0.0
        givers = []
        for pk, mission in sessions.items():
            other = views.get(pk)
            if (other is None or other.version is None or other.version.floor_id != floor
                    or mission.status != Status.CHARGING):
                continue
            theirs = other.live.get('battery')
            if theirs is not None and theirs >= other.robot.model.charge_must_pct + MAKE_WAY_MARGIN_PCT \
                    and theirs > battery + MAKE_WAY_MARGIN_PCT:
                givers.append((-theirs, pk, mission, other))
        if not givers:
            return
        _, pk, mission, other = min(givers, key=lambda g: g[:2])
        self.end_for(mission, other, now, f'made way for {view.robot.name} ({battery:.0f}%)')
        sessions.pop(pk)
        busy.discard(pk)
        self.d.idle_since[pk] = now - 1e9   # park it now, off the charger

    def end_for(self, mission, view, now, reason):
        """Ends a charge early (a mission for the robot, or another robot's greater need): stops charging."""
        with transaction.atomic():
            mission = Mission.objects.select_for_update().get(pk=mission.pk)
            if mission.status not in CHARGE_ACTIVE:
                return
            self.d.traffic.cancel(view.key, now, mission.order_id)
            battery = view.live.get('battery')
            self.d._end(mission, Status.CLOSED, _dt(now),
                        f'{reason}, at {battery:.0f}%' if battery is not None else reason)
        self.d.pending_out.append((view.key, 'instantActions', orders.instant(
            orders.action('stopCharging', f'{charge_id(mission)}-stop', 'NONE'))))

    def _send(self, view, node, station, need, now):
        at = _dt(now)
        battery = view.live.get('battery')
        why = {Level.CRITICAL: 'battery critical', Level.MUST: 'must charge',
               Level.OPPORTUNISTIC: 'charging while idle'}[need]
        path = view.routes.path(view.node, node, self.d.traffic.idle_nodes(view.version.floor_id) - {view.node, node})
        if path is None:
            return
        with transaction.atomic():
            mission = Mission.objects.create(
                kind=Mission.Kind.CHARGE, priority='high' if need == Level.CRITICAL else 'normal',
                floor_id=view.version.floor_id, destination_id=station, requested_via=Mission.Via.FMS,
                requested_at=at, robot=view.robot, note=why)
            from .models import StatusLog
            StatusLog.objects.create(mission=mission, to_status=Status.REQUESTED, at=at, robot=view.robot,
                                     reason=f'{why} ({battery:.0f}%)' if battery is not None else why)
            Task.objects.bulk_create([Task(mission=mission, sequence=i + 1, kind=k, parameters=p) for i, (k, p) in
                                      enumerate([(Task.Kind.NAVIGATE, {'to': node}), (Task.Kind.DOCK, {'at': node}),
                                                 (Task.Kind.CHARGE, {'at': node})])])
            order_id = f'm{mission.pk}-{int(now * 1000)}'
            transition(mission, Status.ASSIGNED, at=at, reason=f'{view.robot.name} to charger {node}')
            mission.order_id, mission.order_sent_at, mission.assigned_at = order_id, at, at
            mission.map_version = view.version
            mission.save()
        # VDA 5050's own finePositioning parameters (ICD Draft 3): the robot docks at that station's docking pose,
        # sent in the map package's graph.stations.
        dock = orders.action('finePositioning', dock_id(mission), stationType='charger',
                             stationName=mission.destination.name)
        plan = Plan(order_id, path, {len(path) - 1: [dock,
                                                     orders.action('startCharging', charge_id(mission))]},
                    priority=PRIORITY[need], kind='charge')
        self.d.parking.pop(view.robot.pk, None)
        self.d.idle_since.pop(view.robot.pk, None)
        self.d.traffic.start(view.key, plan, now)
        fleetlog.log(logger, logging.INFO, 'sent to charge', robot=view.key, mission=mission.pk, node=node,
                     battery=battery, why=why)

    def _battery_alerts(self, views, sessions, now):
        """Raised and cleared only as robots cross the critical level: no database work otherwise."""
        for view in views.values():
            if view.problem or view.version is None:
                continue
            battery = view.live.get('battery')
            if energy.level(view.robot.model, battery) == Level.CRITICAL:
                if view.key not in self.critical:
                    self.critical.add(view.key)
                    alerts.raise_alert(f'battery:{view.key}', Alert.Kind.BATTERY, Alert.Severity.CRITICAL,
                                       f'{view.robot.name}: battery critical ({battery:.0f}%)', robot=view.robot,
                                       at=now)
            elif battery is not None and view.key in self.critical:
                self.critical.discard(view.key)
                alerts.clear_alert(f'battery:{view.key}', at=now)
            if view.robot.pk in sessions and view.key in self.no_charger:
                self.no_charger.discard(view.key)
                alerts.clear_alert(f'charger:{view.key}', at=now)


def _dt(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc)
