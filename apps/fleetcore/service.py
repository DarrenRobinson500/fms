"""fleetcore: the control service (build spec section 3). In S3 it holds the advisory lock, sends the heartbeat
and runs the watchdog; S5 adds dispatch (apps.mission.dispatcher), and traffic (S6) joins it.

- One writer (rule 5). Only the instance holding Postgres advisory lock FLEET_ADVISORY_LOCK_KEY acts. A
  standby keeps trying for the lock and does nothing else. The lock lives on one database connection; if
  that connection fails, the lock is gone, so the instance stops acting at once and goes back to trying.
- Heartbeat (rule 3). fmsHeartbeat, an instant action, to every registered robot at least once a second.
  Robots treat a 3 s gap as stop and lamp off (ICD), so a dead fleetcore stops the fleet.
- Watchdog (rule 3, FMS-TRF-07). Ten times a (clock) second: a robot online but silent for FLEET_OFFLINE_AFTER_S is
  marked offline, with a robot_event. Its reservations are held (traffic, S6).
- Dispatch (S5). Once a clock second the dispatcher follows missions and allocates queued ones to free
  robots, giving each its route as a plan to traffic.
- Traffic (S6). Five times a clock second traffic reserves the way ahead of each robot and releases its order
  a piece at a time (apps.traffic.manager). Its reservations are mirrored to Redis (fleet:traffic) for the
  screens, and taken over from there by the next active instance; operators' requests to release an offline
  robot's reservations arrive through Redis too (fleet:traffic:release).
- Fleet stop (S7, FMS-SAF-08). The API sends the stop itself and marks robots stopped (apps.fleet.stop). Every
  second fleetcore sends the stop again to each robot still marked, and the dispatcher and traffic leave
  those robots alone. Resumes asked for through Redis (fleet:resume) unmark the robot and send stopPause.
  This happens even when halted: a resume is an operator's deliberate act.
- Alerts (S7). A robot going offline, one with a fatal error or an e-stop, and fleetcore halting raise
  alerts, cleared when the condition ends (apps.fleet.alerts).
- Scans (ICD Draft 4, Maps: Scanning a floor). Once a second the scans people started, resumed or stopped
  (fleet:scans) are sent, sent again until the robot answers, and followed from its state (apps.map.scans). A robot
  scanning gets no work, and no offline alert: the person with it supervises it, through Wi-Fi dead spots. This
  happens even when halted, as resumes do.
- Test pause (development only, apps.core.clock): while a tester has paused everything, fleetcore does nothing
  but mark that it is alive: no heartbeat (time is frozen, so none is due), watchdog, dispatch, traffic, fleet
  stop resends or alerts.
- Fail to stop (rule 2). An unhandled error in a tick halts dispatch (no new orders) and is shown on
  /health/; heartbeat and watchdog go on, so robots finish what they were released and stop."""
import asyncio
import json
import logging
import os
import socket
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg
from django.conf import settings
from django.db import connection as django_connection

from apps.core import clock, fleetlog
from apps.robot import events
from apps.robot.live import CAMERA, EPOCH, FLEETCORE, POSITIONS, RESUME, SCANS, SLOW, STOPPED, TRAFFIC, TRAFFIC_RELEASE, LiveStore
from apps.robot.models import RobotEvent

logger = logging.getLogger(__name__)

TICK_S = 0.1
STOP_READ_EVERY_S = 0.05   # real seconds: well inside a tick at normal speed, so every tick reads it
REGISTRY_REFRESH_S = 10.0
LOCK_CHECK_S = 1.0
SCANS_EVERY_S = 1.0
SLOW_TURN_S = 1.0          # real seconds: a turn of the loop this long is logged with its steps (robots hold after 3 s)
SLOW_KEEP = 100


def _conninfo():
    params = django_connection.get_connection_params()
    info = {k: v for k, v in params.items() if k in ('dbname', 'user', 'password', 'host', 'port') and v}
    # Notice a database server gone silent within seconds (on site: the active server failing).
    info.update(settings.DB_LIVENESS_OPTIONS)
    return psycopg.conninfo.make_conninfo(**info)


class AdvisoryLock:
    """Session-level pg_try_advisory_lock on a connection of its own."""

    def __init__(self, key):
        self.key = key
        self.conn = None

    async def try_acquire(self):
        # Twice: a standby's own idle connection may have been ended by the server meanwhile.
        for _ in range(2):
            try:
                if self.conn is None or self.conn.closed:
                    self.conn = await psycopg.AsyncConnection.connect(_conninfo(), autocommit=True)
                    # A hung holder says nothing; Postgres then ends its session and the lock goes with it.
                    await self.conn.execute(f"SET idle_session_timeout = '{int(settings.FLEET_LOCK_IDLE_TIMEOUT_S)}s'")
                row = await (await self.conn.execute('SELECT pg_try_advisory_lock(%s)', [self.key])).fetchone()
                return bool(row[0])
            except psycopg.Error:
                await self.release()
        return False

    async def still_held(self):
        try:
            sql = "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = %s AND pid = pg_backend_pid() AND granted"
            row = await (await self.conn.execute(sql, [self.key])).fetchone()
            return row[0] > 0
        except (psycopg.Error, AttributeError):
            return False

    async def release(self):
        if self.conn is not None and not self.conn.closed:
            try:
                await self.conn.close()
            except psycopg.Error:
                pass
        self.conn = None


class Fleetcore:

    def __init__(self, store: LiveStore, db, clock=clock.now, instance=None):
        self.store = store
        self.db = db
        self.clock = clock
        self.instance = instance or f'{socket.gethostname()}:{os.getpid()}'
        self.robots = {}
        self._registry_at = 0.0
        self._heartbeat_at = 0.0
        self._dispatch_at = 0.0
        self._traffic_at = 0.0
        self.traffic = self.dispatcher = None
        self.epoch = None         # this instance's turn holding the lock (fencing, CONVENTIONS 110)
        self.halted = None
        self.stopped = set()      # robot keys under a fleet stop
        self._alerts_at = float('-inf')
        self._stop_read_at = float('-inf')
        from apps.map.scans import ScanFollower
        self.scans = ScanFollower()
        self._scans_at = float('-inf')
        from apps.fleet.camera import CameraFollower
        self.camera = CameraFollower()
        self._camera_at = float('-inf')
        self.steps = {}           # this turn of the loop: step -> real seconds it took

    @contextmanager
    def timed(self, step):
        started = time.monotonic()
        try:
            yield
        finally:
            self.steps[step] = self.steps.get(step, 0.0) + time.monotonic() - started

    async def turn_done(self, took):
        """Logs a slow turn of the loop with its slowest steps first, and keeps the newest in Redis (fleet:fleetcore:slow).
        Then starts the next turn's steps afresh."""
        steps, self.steps = self.steps, {}
        if took < SLOW_TURN_S:
            return
        slowest = {k: round(v, 2) for k, v in sorted(steps.items(), key=lambda s: -s[1]) if v >= 0.05}
        fleetlog.log(logger, logging.WARNING, 'slow turn', took_s=round(took, 2),
                     steps=', '.join(f'{k} {v}' for k, v in slowest.items()))
        await self.store.r.lpush(SLOW, json.dumps({'at': time.time(), 'took_s': round(took, 2), 'steps': slowest}))
        await self.store.r.ltrim(SLOW, 0, SLOW_KEEP - 1)

    async def activate(self):
        """On taking the lock: dispatch and traffic start afresh, from the reservations the last active
        instance mirrored (rule 5: they were its, and are now this one's)."""
        from apps.mission.dispatcher import Dispatcher
        from apps.traffic.manager import Traffic
        self.epoch = self.store.epoch = int(await self.store.r.incr(EPOCH))
        self.traffic = Traffic()
        self.dispatcher = Dispatcher(self.traffic)
        raw = await self.store.r.get(TRAFFIC)
        if raw:
            await self.db.run(self.traffic.restore, json.loads(raw))

    async def still_current(self):
        """True while no other instance has taken the lock since this one did (one read a tick)."""
        return int(await self.store.r.get(EPOCH) or 0) == self.epoch

    async def refresh_registry(self, force=False):
        if force or not 0 <= self.clock() - self._registry_at < REGISTRY_REFRESH_S:
            self.robots = await self.db.run(events.registry)
            self._registry_at = self.clock()

    async def watchdog(self):
        """Marks silent robots offline. Returns the keys it marked."""
        cutoff = self.clock() - settings.FLEET_OFFLINE_AFTER_S
        marked = []
        for key in await self.store.silent_since(cutoff):
            if await self.store.offline_if_silent(key, cutoff):
                marked.append(key)
                state = await self.store.get(key) or {}
                silent = round(self.clock() - state.get('received_at', cutoff), 2)
                robot = self.robots.get(key)
                if robot:
                    await self.db.run(events.record, robot['id'], RobotEvent.Kind.OFFLINE,
                                      {'reason': 'watchdog', 'silent_for_s': silent},
                                      datetime.fromtimestamp(self.clock(), timezone.utc))
                fleetlog.log(logger, logging.WARNING, 'went offline', robot=key, reason='watchdog', silent_for_s=silent)
                if key not in self.scans.scanning:   # a robot scanning goes quiet in dead spots on purpose
                    await self.db.run(_offline_alert, key, self.clock())
        return marked

    async def heartbeat(self):
        """fmsHeartbeat to every registered robot, once a second."""
        now = self.clock()
        # A clock that went back (a simulator run ending) makes it due at once rather than silent for minutes.
        if 0 <= now - self._heartbeat_at < settings.FLEET_HEARTBEAT_EVERY_S:
            return 0
        self._heartbeat_at = now
        for key in self.robots:
            await self.store.send(key, 'instantActions', {'actions': [{
                'actionType': 'fmsHeartbeat', 'actionId': f'hb-{int(now * 1000)}', 'blockingType': 'NONE'}]}, created=now)
        # Each robot under a fleet stop is told again, in case it missed it or came back since.
        from apps.fleet.stop import stop_messages
        for key in self.stopped:
            await self.store.send(key, 'instantActions', stop_messages(key, await self.store.get(key) or {}, now),
                                  created=now)
        return len(self.robots)

    async def fleet_stop(self):
        """Who is under a fleet stop, and the resumes operators have asked for (FMS-SAF-08). Read every tick at
        normal speed, and at most ten times a real second when a simulator runs faster. The stop itself has
        already gone to the robots (apps.fleet.stop): this keeps them stopped and gives them no new work."""
        now = self.clock()
        if 0 <= time.monotonic() - self._stop_read_at < STOP_READ_EVERY_S:
            return
        self._stop_read_at = time.monotonic()
        async with self.store.r.pipeline(transaction=False) as pipe:
            pipe.spop(RESUME, 1000)
            pipe.hkeys(STOPPED)
            pipe.spop(POSITIONS, 100)
            resumes, stopped, positions = await pipe.execute()
        resumes = resumes or []
        from apps.fleet.position import init_position_message
        for raw in positions or []:   # set on the live map by an operator (apps.fleet.position)
            pose = json.loads(raw)
            live = await self.store.get(pose['robot']) or {}
            await self.store.send(pose['robot'], 'instantActions', init_position_message(pose, now, live), created=now)
            if self.dispatcher is not None:
                self.dispatcher.positioned.add(pose['robot'])   # its work is sent again from where it is
            fleetlog.log(logger, logging.WARNING, 'position set by an operator', robot=pose['robot'],
                         x=pose['x'], y=pose['y'], theta=pose['theta'])
        for key in resumes:
            if await self.store.r.hdel(STOPPED, key):
                await self.store.send(key, 'instantActions', {'actions': [{
                    'actionType': 'stopPause', 'actionId': f'resume-{int(now * 1000)}', 'blockingType': 'NONE',
                    'actionParameters': []}]}, created=now)
                fleetlog.log(logger, logging.WARNING, 'resumed after a fleet stop', robot=key)
        stopped = set(stopped) - set(resumes)
        self.stopped = stopped
        if self.dispatcher is not None:
            self.dispatcher.stopped = self.traffic.stopped = stopped

    async def alerts(self):
        """Once a real second: alerts about robots, raised and cleared as their state changes. Alerts are for
        people, so a simulator running faster does not make them more frequent (nor slow the run down)."""
        now = self.clock()
        if 0 <= time.monotonic() - self._alerts_at < 1.0:
            return
        self._alerts_at = time.monotonic()
        online = await self.store.online()
        states = {key: await self.store.get(key) or {} for key in self.robots}
        await self.db.run(_robot_alerts, online, states, self.halted, bool(self.stopped), now)

    async def tick(self):
        with self.timed('registry'):
            await self.refresh_registry()
        if clock.paused():   # test pause (apps.core.clock): time stands still and nothing happens
            await self.store.r.hset(FLEETCORE, mapping={'instance': self.instance, 'tick_at': time.time()})
            return
        for step in (self.fleet_stop, self.heartbeat, self.watchdog, self.alerts):
            with self.timed(step.__name__):
                await step()
        try:
            with self.timed('scans'):
                await self.follow_scans()
            with self.timed('camera'):
                await self.follow_camera()
        except Exception:   # a scan must not stop the heartbeat, the watchdog or dispatch
            logger.exception('following scans failed')
        try:
            await self.release_work()
        except Exception as exc:  # rule 2: stop releasing, keep the heartbeat and watchdog going
            if not self.halted:
                self.halted = f'{type(exc).__name__}: {exc}'
                logger.exception('halted: no new work will be released')
                await self.store.r.hset(FLEETCORE, 'halted', self.halted)
        await self.store.r.hset(FLEETCORE, mapping={'instance': self.instance, 'tick_at': time.time()})  # wall: for /health/

    async def follow_scans(self):
        """Once a clock second: scans people asked for are sent, and open scans followed (apps.map.scans)."""
        now = self.clock()
        if 0 <= now - self._scans_at < SCANS_EVERY_S:
            return
        self._scans_at = now
        raw = await self.store.r.lpop(SCANS, 100) or []
        commands = [json.loads(c) for c in raw]
        live = {key: await self.store.get(key) or {} for key in set(self.robots) | {c['robot'] for c in commands}}
        online = await self.store.online()
        for key, state in live.items():
            state['online'] = key in online
        messages = await self.db.run(self.scans.step, commands, live, now)
        for key, kind, body in messages:
            await self.store.send(key, kind, body, created=now)
        if self.dispatcher is not None:
            self.dispatcher.scanning = set(self.scans.scanning)

    async def follow_camera(self):
        """Once a clock second: camera pictures people asked for are sent, and followed until they arrive or the
        robot refuses them; a robot newly blocked is asked for one where its site wants it (apps.fleet.camera)."""
        now = self.clock()
        if 0 <= now - self._camera_at < SCANS_EVERY_S:
            return
        self._camera_at = now
        raw = await self.store.r.lpop(CAMERA, 100) or []
        commands = [json.loads(c) for c in raw]
        live = {key: await self.store.get(key) or {} for key in set(self.robots) | {c['robot'] for c in commands}}
        online = await self.store.online()
        for key, state in live.items():
            state['online'] = key in online
        messages = await self.db.run(self.camera.step, commands, live, now)
        # Aged from here, not from before the database work: the bridge drops a message 2 s old, and a picture asked
        # for a little late is still wanted (an order is not, so orders keep the stricter time).
        created = self.clock()
        for key, kind, body in messages:
            await self.store.send(key, kind, body, created=created)

    async def release_work(self):
        """Dispatch (S5) and traffic (S6) release orders here, unless halted."""
        from apps.mission.dispatcher import DISPATCH_EVERY_S
        from apps.traffic.manager import TRAFFIC_EVERY_S
        if self.halted or self.traffic is None:
            return
        now = self.clock()
        messages = []
        if not 0 <= now - self._dispatch_at < DISPATCH_EVERY_S:
            self._dispatch_at = now
            with self.timed('dispatch'):
                messages += await self.db.run(self.dispatcher.step, now)
        if not 0 <= now - self._traffic_at < TRAFFIC_EVERY_S:
            self._traffic_at = now
            with self.timed('traffic'):
                for key in await self.store.r.spop(TRAFFIC_RELEASE, 100) or []:
                    await self.db.run(self.traffic.release, key, now)
                messages += await self.db.run(self.traffic.step, now)
                if self.traffic.changed:
                    self.traffic.changed = False
                    snapshot = await self.db.run(self.traffic.snapshot, now)
                    await self.store.set_as_holder(TRAFFIC, json.dumps(snapshot))
        with self.timed('send'):
            for key, kind, body in messages:
                await self.store.send(key, kind, body, created=now)



def _offline_alert(key, now):
    from apps.fleet.alerts import raise_alert
    from apps.fleet.models import Alert
    robot = _robot(key)
    if robot is not None:
        raise_alert(f'offline:{key}', Alert.Kind.OFFLINE, Alert.Severity.WARNING,
                    f'{robot.name} is offline: its reservations are held until it is back (FMS-TRF-07)',
                    robot=robot, at=now)


def _robot(key):
    from apps.robot.models import Robot
    manufacturer, _, serial = key.partition('/')
    return Robot.objects.select_related('current_map_version__floor').filter(
        manufacturer=manufacturer, serial=serial).first()


def _robot_alerts(online, states, halted, any_stopped, now):
    """Clears offline alerts for robots back online; raises and clears fault alerts (a fatal error, an e-stop);
    raises one while fleetcore is halted; clears the fleet stop's once no robot is stopped."""
    from apps.fleet.alerts import clear_alert, clear_alerts, clear_except, raise_alert
    from apps.fleet.models import Alert
    from apps.fleet.stop import FLEET_STOP_ALERT
    clear_alerts([f'offline:{key}' for key in online], now)
    if not any_stopped:
        clear_alert(FLEET_STOP_ALERT, now)
    faulty = set()
    for key, state in states.items():
        if key not in online:
            continue
        fatal = [e for e in state.get('errors') or [] if e.get('level') == 'FATAL']
        e_stop = state.get('e_stop') not in (None, 'NONE')
        if fatal or e_stop:
            faulty.add(f'fault:{key}')
            robot = _robot(key)
            if robot is not None:
                what = f'e-stop ({state["e_stop"]})' if e_stop else ', '.join(
                    e.get('description') or e.get('type', 'error') for e in fatal)
                raise_alert(f'fault:{key}', Alert.Kind.FAULT, Alert.Severity.WARNING, f'{robot.name}: {what}',
                            robot=robot, at=now)
    clear_except('fault:', faulty, now)
    if halted:
        raise_alert('fleetcore-halted', Alert.Kind.FLEETCORE, Alert.Severity.CRITICAL,
                    f'Fleet control has halted: no new work is being released ({halted})', at=now)
    else:
        clear_alert('fleetcore-halted', now)

async def run(stop=None, on_active=None):
    from apps.core.dbworker import DbWorker
    from apps.robot.live import async_client

    stop = stop or asyncio.Event()
    redis_client = async_client()
    # A fleetcore that hangs inside a transaction would keep its row locks, and the standby that took the lock
    # would wait behind them: Postgres ends such a session after the same timeout as the lock's (CONVENTIONS 111).
    db = DbWorker('fleetcore-db', session=[
        f"SET idle_in_transaction_session_timeout = '{int(settings.FLEET_LOCK_IDLE_TIMEOUT_S)}s'"])
    core = Fleetcore(LiveStore(redis_client), db)
    lock = AdvisoryLock(settings.FLEET_ADVISORY_LOCK_KEY)
    waiting_logged = 0.0
    try:
        while not stop.is_set():
            if not await lock.try_acquire():
                if time.time() - waiting_logged > 10:
                    fleetlog.log(logger, logging.INFO, 'standby: another fleetcore holds the lock', instance=core.instance)
                    waiting_logged = time.time()
                await asyncio.wait([asyncio.create_task(stop.wait())], timeout=1.0)
                continue
            fleetlog.log(logger, logging.INFO, 'active: holding the fleetcore lock', instance=core.instance)
            await redis_client.hset(FLEETCORE, mapping={'instance': core.instance, 'active_since': time.time(),
                                                        'tick_at': time.time()})
            await redis_client.hdel(FLEETCORE, 'halted')
            await core.refresh_registry(force=True)
            await core.activate()
            if on_active:
                on_active()
            checked = time.time()
            turn = time.monotonic()
            while not stop.is_set():
                started = time.monotonic()
                await core.turn_done(started - turn)   # the turn before, its sleep included
                turn = started
                if time.time() - checked >= LOCK_CHECK_S:
                    checked = time.time()
                    with core.timed('lock'):
                        held = await lock.still_held()
                    if not held:
                        fleetlog.log(logger, logging.ERROR, 'lost the fleetcore lock; standing by', instance=core.instance)
                        await lock.release()
                        break
                with core.timed('epoch'):
                    current = await core.still_current()
                if not current:
                    # Another instance took over while this one was not looking (hung, then woke): act no more.
                    fleetlog.log(logger, logging.ERROR, 'another fleetcore has taken over; standing by',
                                 instance=core.instance)
                    await lock.release()
                    break
                await core.tick()
                # Ten ticks a clock second: faster in wall time when a simulator runs faster (apps.core.clock).
                period = max(0.01, TICK_S / clock.speed())
                with core.timed('sleep'):
                    await asyncio.sleep(max(0.0, period - (time.monotonic() - started)))
    finally:
        await lock.release()
        await redis_client.aclose()
        db.close()
