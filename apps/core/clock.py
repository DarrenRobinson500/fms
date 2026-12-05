"""The FMS's clock: wall time, or a simulator's time when one is running faster than real time.

fleetcore (heartbeat, watchdog), the bridge (when a message arrived) and live state read time from now().
On site FLEET_CLOCK is 'wall' and now() is time.time(). In development and the simulation environment it
may be 'shared': while a simulator run publishes its clock in Redis (fleet:clock), now() follows that run's
time, so a run at 20 times real time sees heartbeats once a simulated second and a watchdog that counts
simulated seconds. Without a run, 'shared' is wall time too.

This is configuration of the environment, like the database it points at; it is not a branch on whether a
robot is virtual (build spec rule 9): every robot, virtual or physical, is timed by the same clock.

    sim time = sim0 + speed * (wall time - wall0)

Test pause (development and simulation only, never on a site). With FLEET_CLOCK 'shared', a tester may pause
everything (POST /api/sim/pause/): now() stops at the moment of the pause (fleet:pause), a live simulator run
stops stepping its robots, and fleetcore releases no work, runs no watchdog and raises no alerts. On resume
time carries on from where it stopped rather than jumping: a run's published clock has its wall0 moved on by
the time it was paused, and without a run the pause is added to fleet:clock:offset (now() = wall - offset;
a run that starts clears the offset). Processes read the pause with the clock, so each sees a pause within 0.5 s and a resume within 0.05 s.
"""
import json
import time

from django.conf import settings

CLOCK_KEY = 'fleet:clock'
PAUSE_KEY = 'fleet:pause'           # {wall, frozen}: while it is there, now() is frozen
OFFSET_KEY = 'fleet:clock:offset'   # seconds paused with no run going: now() = wall - offset
_CACHE_S = 0.5
_PAUSED_CACHE_S = 0.05   # while paused, read often: at 20x a resume seen 0.5 s late is 10 s with no heartbeat
_cache = {'at': -1.0, 'params': None, 'pause': None, 'offset': 0.0}


def _read(client):
    """(published clock or None, pause or None, offset) straight from Redis."""
    raw, pause, offset = client.mget([CLOCK_KEY, PAUSE_KEY, OFFSET_KEY])
    return (json.loads(raw) if raw else None, json.loads(pause) if pause else None,
            float(offset) if offset else 0.0)


def _state():
    """The cached reading {params, pause, offset}, or None with the wall clock. Read at most twice a second."""
    if settings.FLEET_CLOCK != 'shared':
        return None
    wall = time.time()
    if wall - _cache['at'] > (_PAUSED_CACHE_S if _cache['pause'] else _CACHE_S):
        from apps.robot.live import sync_client
        try:
            _cache['params'], _cache['pause'], _cache['offset'] = _read(sync_client())
        except Exception:  # Redis unreachable: fall back to wall time rather than stop the clock
            _cache['params'], _cache['pause'], _cache['offset'] = None, None, 0.0
        _cache['at'] = wall
    return _cache


def _params():
    """The published clock {wall0, sim0, speed, run}, or None."""
    state = _state()
    return state['params'] if state else None


def _now(params, pause, offset, wall):
    if pause:
        return pause['frozen']
    if params:
        return params['sim0'] + params['speed'] * (wall - params['wall0'])
    return wall - offset


def now():
    state = _state()
    wall = time.time()
    if state is None:
        return wall
    return _now(state['params'], state['pause'], state['offset'], wall)


def paused():
    """True while a tester has paused everything (never with the wall clock)."""
    state = _state()
    return bool(state and state['pause'])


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
    _cache.update(at=-1.0, params=None, pause=None, offset=0.0)


TTL_S = 30   # a run that dies without withdrawing its clock frees it within this


def publish(client, *, sim0, speed_, run, wall0=None):
    """For the simulator: publish its clock (a sync Redis client). Only one run may hold the clock: returns
    False, publishing nothing, if another run's clock is there. The holder calls keep() at least every
    TTL_S / 3 seconds."""
    # start: where the run's time began, kept through pauses and changes of speed (run_elapsed).
    ok = client.set(CLOCK_KEY, json.dumps({'wall0': wall0 if wall0 is not None else time.time(), 'sim0': sim0,
                                           'speed': speed_, 'run': run, 'start': sim0}), nx=True, ex=TTL_S)
    if ok:
        client.delete(OFFSET_KEY)   # the run's time is wall time when it starts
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


# Test pause (see the module's docstring). Only with FLEET_CLOCK 'shared': never on a site.

def pause_available():
    return settings.FLEET_CLOCK == 'shared'


def pause_state(client):
    """The pause {wall, frozen} read now (not cached), or None."""
    raw = client.get(PAUSE_KEY)
    return json.loads(raw) if raw else None


def pause(client):
    """Freezes the FMS's time where it is now. Returns the pause; pausing twice keeps the first."""
    params, current, offset = _read(client)
    if current:
        return current
    wall = time.time()
    state = {'wall': wall, 'frozen': _now(params, None, offset, wall)}
    if not client.set(PAUSE_KEY, json.dumps(state), nx=True):
        return pause_state(client) or state
    forget()
    return state


def resume(client):
    """Lets time go on from where it was frozen. Returns how many wall seconds it was paused (0 if it was not).
    One transaction: the clock is moved on as the pause is lifted, so nobody sees one without the other."""
    from redis.exceptions import WatchError
    with client.pipeline() as pipe:
        while True:
            try:
                pipe.watch(PAUSE_KEY, CLOCK_KEY)
                raw, raw_clock = pipe.get(PAUSE_KEY), pipe.get(CLOCK_KEY)
                if not raw:
                    pipe.unwatch()
                    forget()
                    return 0.0
                state, wall = json.loads(raw), time.time()
                pipe.multi()
                if raw_clock:
                    params = json.loads(raw_clock)
                    # Move the run's clock on by the time it was paused (since the run began, if it began paused).
                    params['wall0'] += wall - max(state['wall'], params['wall0'])
                    pipe.set(CLOCK_KEY, json.dumps(params), xx=True, keepttl=True)
                else:
                    pipe.incrbyfloat(OFFSET_KEY, wall - state['wall'])
                pipe.delete(PAUSE_KEY)
                pipe.execute()
                break
            except WatchError:   # the run kept, published or withdrew its clock meanwhile: read again
                continue
    forget()
    return wall - state['wall']


def run_clock(client):
    """The published clock {wall0, sim0, speed, run}, read now (not cached), or None: for the run holding it,
    which paces itself by it, so it follows a pause (wall0 moved on) and a change of speed (set_speed)."""
    raw = client.get(CLOCK_KEY)
    return json.loads(raw) if raw else None


def run_elapsed(client, run):
    """The simulated seconds since the run began (paused time not counted), read now; None unless the run
    holds the clock."""
    raw, raw_pause = client.mget(CLOCK_KEY, PAUSE_KEY)
    params = json.loads(raw) if raw else None
    if params is None or params['run'] != run:
        return None
    pause = json.loads(raw_pause) if raw_pause else None
    now = pause['frozen'] if pause else params['sim0'] + params['speed'] * (time.time() - params['wall0'])
    return max(0.0, now - params.get('start', params['sim0']))


def set_speed(client, speed_, run):
    """Changes the published clock's speed from now on, without a jump: it is re-anchored where it is (where it
    was frozen, if paused). Only for the run that holds it: returns False, changing nothing, if another does or
    none."""
    from redis.exceptions import WatchError
    with client.pipeline() as pipe:
        while True:
            try:
                pipe.watch(CLOCK_KEY, PAUSE_KEY)
                raw, raw_pause = pipe.get(CLOCK_KEY), pipe.get(PAUSE_KEY)
                params = json.loads(raw) if raw else None
                if params is None or params['run'] != run:
                    pipe.unwatch()
                    return False
                wall = time.time()
                pause = json.loads(raw_pause) if raw_pause else None
                sim = pause['frozen'] if pause else params['sim0'] + params['speed'] * (wall - params['wall0'])
                pipe.multi()
                pipe.set(CLOCK_KEY, json.dumps({**params, 'wall0': wall, 'sim0': sim, 'speed': speed_}),
                         xx=True, keepttl=True)
                pipe.execute()
                break
            except WatchError:   # kept, paused or resumed meanwhile: read again
                continue
    forget()
    return True
