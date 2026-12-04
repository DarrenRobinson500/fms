"""fleetcore: the control service (build spec section 3). In S3 it holds the advisory lock, sends the heartbeat
and runs the watchdog; S5 adds dispatch (apps.mission.dispatcher), and traffic (S6) joins it.

- One writer (rule 5). Only the instance holding Postgres advisory lock FLEET_ADVISORY_LOCK_KEY acts. A
  standby keeps trying for the lock and does nothing else. The lock lives on one database connection; if
  that connection fails, the lock is gone, so the instance stops acting at once and goes back to trying.
- Heartbeat (rule 3). fmsHeartbeat, an instant action, to every registered robot at least once a second.
  Robots treat a 3 s gap as stop and lamp off (ICD), so a dead fleetcore stops the fleet.
- Watchdog (rule 3, FMS-TRF-07). Ten times a (clock) second: a robot online but silent for FLEET_OFFLINE_AFTER_S is
  marked offline, with a robot_event. Its reservations are held (traffic, S6).
- Dispatch (S5). Once a clock second the dispatcher follows missions, allocates queued ones to free robots
  and queues their orders for the bridge.
- Fail to stop (rule 2). An unhandled error in a tick halts dispatch (no new orders) and is shown on
  /health/; heartbeat and watchdog go on, so robots finish what they were released and stop."""
import asyncio
import logging
import os
import socket
import time
from datetime import datetime, timezone

import psycopg
from django.conf import settings
from django.db import connection as django_connection

from apps.core import clock, fleetlog
from apps.robot import events
from apps.robot.live import FLEETCORE, LiveStore
from apps.robot.models import RobotEvent

logger = logging.getLogger(__name__)

TICK_S = 0.1
REGISTRY_REFRESH_S = 10.0
LOCK_CHECK_S = 1.0


def _conninfo():
    params = django_connection.get_connection_params()
    return psycopg.conninfo.make_conninfo(**{k: v for k, v in params.items()
                                             if k in ('dbname', 'user', 'password', 'host', 'port') and v})


class AdvisoryLock:
    """Session-level pg_try_advisory_lock on a connection of its own."""

    def __init__(self, key):
        self.key = key
        self.conn = None

    async def try_acquire(self):
        try:
            if self.conn is None or self.conn.closed:
                self.conn = await psycopg.AsyncConnection.connect(_conninfo(), autocommit=True)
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
        from apps.mission.dispatcher import Dispatcher
        self.dispatcher = Dispatcher()
        self.halted = None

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
        return len(self.robots)

    async def tick(self):
        await self.refresh_registry()
        await self.heartbeat()
        await self.watchdog()
        try:
            await self.release_work()
        except Exception as exc:  # rule 2: stop releasing, keep the heartbeat and watchdog going
            if not self.halted:
                self.halted = f'{type(exc).__name__}: {exc}'
                logger.exception('halted: no new work will be released')
                await self.store.r.hset(FLEETCORE, 'halted', self.halted)
        await self.store.r.hset(FLEETCORE, mapping={'instance': self.instance, 'tick_at': time.time()})  # wall: for /health/

    async def release_work(self):
        """Dispatch (S5), and traffic (S6), release orders here, unless halted."""
        from apps.mission.dispatcher import DISPATCH_EVERY_S
        if self.halted:
            return
        now = self.clock()
        if 0 <= now - self._dispatch_at < DISPATCH_EVERY_S:
            return
        self._dispatch_at = now
        for key, kind, body in await self.db.run(self.dispatcher.step, now):
            await self.store.send(key, kind, body, created=now)


async def run(stop=None, on_active=None):
    from apps.core.dbworker import DbWorker
    from apps.robot.live import async_client

    stop = stop or asyncio.Event()
    redis_client = async_client()
    db = DbWorker('fleetcore-db')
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
            if on_active:
                on_active()
            checked = time.time()
            while not stop.is_set():
                started = time.monotonic()
                if time.time() - checked >= LOCK_CHECK_S:
                    checked = time.time()
                    if not await lock.still_held():
                        fleetlog.log(logger, logging.ERROR, 'lost the fleetcore lock; standing by', instance=core.instance)
                        await lock.release()
                        break
                await core.tick()
                # Ten ticks a clock second: faster in wall time when a simulator runs faster (apps.core.clock).
                period = max(0.01, TICK_S / clock.speed())
                await asyncio.sleep(max(0.0, period - (time.monotonic() - started)))
    finally:
        await lock.release()
        await redis_client.aclose()
        db.close()
