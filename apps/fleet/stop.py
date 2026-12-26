"""Fleet stop (FMS-SAF-08, build spec rule 7): one call sends a stop to every robot within 1 s; resuming is a
deliberate action, with a reason: per robot, per floor, or every robot stopped.

Stopping does not wait for fleetcore. The API puts the stop for every robot straight onto the bridge's
outbound stream (VDA 5050 startPause, and stopIrradiation for any robot with its lamp on), so a stop gets
through even when fleetcore is busy, failing over or down: rule 2, fail to stop. This is the one thing the
web process sends robots (rule 5 keeps orders and reservations to fleetcore), and it can only stop them.

It also marks each robot stopped in Redis (fleet:stopped). While a robot is marked, fleetcore resends the
stop every second, gives it no new work and releases it no more path; missions it has keep their robot.

Resuming asks fleetcore (fleet:resume), which unmarks the robot and sends stopPause. With fleetcore down, a
resume waits: robots stay stopped."""
import json

from apps.core import audit, clock
from apps.mission import orders
from apps.robot.live import OUTBOUND, RESUME, STOPPED, read_live, robot_key, sync_client
from apps.robot.models import Robot

from .alerts import _at, raise_alert
from .models import Alert, FleetCommand

FLEET_STOP_ALERT = 'fleet-stop'


def stop_messages(key, live, now):
    """What stops one robot: pause, and its lamp off if it is on."""
    actions = [orders.action('startPause', f'fleet-stop-{int(now * 1000)}', 'HARD')]
    if live.get('lamp_on'):
        actions.append(orders.action('stopIrradiation', f'fleet-stop-lamp-{int(now * 1000)}', 'NONE'))
    return orders.instant(*actions)


def _floor_of(robot):
    return robot.current_map_version.floor_id if robot.current_map_version_id else None


def stop_fleet(user, reason='', floors=None):
    """Stops every registered robot, or with `floors` (a person's scope) those on these floors and those on no
    floor yet: stopping one too many is safe. Returns the FleetCommand."""
    now = clock.now()
    robots = list(Robot.objects.select_related('current_map_version'))
    if floors is not None:
        robots = [r for r in robots if _floor_of(r) is None or _floor_of(r) in floors]
    keys = [robot_key(r.manufacturer, r.serial) for r in robots]
    live = read_live(keys)
    r = sync_client()
    pipe = r.pipeline(transaction=False)
    for key in keys:   # first, before anything slower
        pipe.xadd(OUTBOUND, {'robot': key, 'kind': 'instantActions', 'body': json.dumps(stop_messages(key, live[key], now)),
                             'created': now}, maxlen=10000, approximate=True)
    pipe.execute()
    command = FleetCommand.objects.create(action=FleetCommand.Action.STOP, scope=FleetCommand.Scope.FLEET,
                                          robots=keys, reason=reason, by=user, at=_at(now))
    if keys:
        r.hset(STOPPED, mapping={k: json.dumps({'since': now, 'command': command.pk}) for k in keys})
    audit.record(user, 'fleet_stop', command, after={'robots': len(keys)}, reason=reason)
    raise_alert(FLEET_STOP_ALERT, Alert.Kind.FLEET_STOP, Alert.Severity.CRITICAL,
                ('Fleet stopped' if floors is None else f'{len(keys)} robot(s) stopped')
                + f' by {getattr(user, "email", None) or "the system"}'
                + (f': {reason}' if reason else ''), detail={'command': command.pk}, at=now)
    return command


def stopped():
    """{robot key: {since, command}} for every robot under a fleet stop."""
    return {k: json.loads(v) for k, v in sync_client().hgetall(STOPPED).items()}


def resume(user, reason, robot=None, floor=None, robots=None):
    """Asks fleetcore to resume one robot, every stopped robot on a floor, or those of `robots` (all a person may
    resume, on a floor or not) that are stopped. Returns the FleetCommand, or None if none of them is stopped."""
    under_stop = stopped()
    if robots is not None:
        keys = [robot_key(r.manufacturer, r.serial) for r in robots]
    elif robot is not None:
        keys = [robot_key(robot.manufacturer, robot.serial)]
    else:
        keys = [robot_key(r.manufacturer, r.serial) for r in Robot.objects.select_related('current_map_version')
                if _floor_of(r) == floor.pk]
    keys = [k for k in keys if k in under_stop]
    if not keys:
        return None
    sync_client().sadd(RESUME, *keys)
    scope = FleetCommand.Scope
    command = FleetCommand.objects.create(
        action=FleetCommand.Action.RESUME, scope=scope.FLEET if robots is not None else scope.ROBOT if robot else scope.FLOOR,
        robot=robot, floor=floor, robots=keys, reason=reason, by=user, at=_at(clock.now()))
    audit.record(user, 'fleet_resume', command, after={'robots': keys}, reason=reason)
    return command
