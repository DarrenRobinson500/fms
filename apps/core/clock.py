"""The FMS's clock: wall time, or a simulator's time when one is running faster than real time.

fleetcore (heartbeat, watchdog), the bridge (when a message arrived) and live state read time from now().
On site FLEET_CLOCK is 'wall' and now() is time.time(). In development and the simulation environment it
may be 'shared': while a simulator run publishes its clock in Redis (fleet:clock), now() follows that run's
time, so a run at 20 times real time sees heartbeats once a simulated second and a watchdog that counts
simulated seconds. Without a run, 'shared' is wall time too.

This is configuration of the environment, like the database it points at; it is not a branch on whether a
robot is virtual (build spec rule 9): every robot, virtual or physical, is timed by the same clock.

    sim time = sim0 + speed * (wall time - wall0)
"""
import json
import time

from django.conf import settings

CLOCK_KEY = 'fleet:clock'
_CACHE_S = 0.5
_cache = {'at': -1.0, 'params': None}


def _params():
    """The published clock {wall0, sim0, speed, run}, or None. Read from Redis at most twice a second."""
    if settings.FLEET_CLOCK != 'shared':
        return None
    wall = time.time()
    if wall - _cache['at'] > _CACHE_S:
        from apps.robot.live import sync_client
        try:
            raw = sync_client().get(CLOCK_KEY)
            _cache['params'] = json.loads(raw) if raw else None
        except Exception:  # Redis unreachable: fall back to wall time rather than stop the clock
            _cache['params'] = None
        _cache['at'] = wall
    return _cache['params']


def now():
    params = _params()
    wall = time.time()
    if not params:
        return wall
    return params['sim0'] + params['speed'] * (wall - params['wall0'])


def utcnow():
    """now() as an aware UTC datetime: for records stamped in the FMS's time (missions and their log)."""
    from datetime import datetime, timezone
    return datetime.fromtimestamp(now(), timezone.utc)


def speed():
    """How many clock seconds pass per wall second (1 unless a faster run is published)."""
    params = _params()
    return params['speed'] if params else 1.0


def forget():
    """Drop the cached reading (tests, and a run that has just published or removed its clock)."""
    _cache['at'] = -1.0
    _cache['params'] = None


TTL_S = 30   # a run that dies without withdrawing its clock frees it within this


def publish(client, *, sim0, speed_, run, wall0=None):
    """For the simulator: publish its clock (a sync Redis client). Only one run may hold the clock: returns
    False, publishing nothing, if another run's clock is there. The holder calls keep() at least every
    TTL_S / 3 seconds."""
    ok = client.set(CLOCK_KEY, json.dumps({'wall0': wall0 if wall0 is not None else time.time(), 'sim0': sim0,
                                           'speed': speed_, 'run': run}), nx=True, ex=TTL_S)
    forget()
    return bool(ok)


def holder(client):
    """The run holding the clock, or None."""
    raw = client.get(CLOCK_KEY)
    return json.loads(raw)['run'] if raw else None


def keep(client):
    client.expire(CLOCK_KEY, TTL_S)


def withdraw(client):
    client.delete(CLOCK_KEY)
    forget()
