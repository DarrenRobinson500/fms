"""Live robot state in Redis (build spec section 5): what each robot last reported, and whether it is
online. It changes several times a second and can be rebuilt from the robots, so it is not in Postgres;
robot_event keeps snapshots.

A robot is known here by its key, "<manufacturer>/<serial>", as on its VDA 5050 topic.

    fleet:robot:<key>     JSON: the last reported pose, battery, mode, errors... and when it arrived
    fleet:seen            sorted set: key -> when the last valid message arrived (epoch seconds)
    fleet:online          set of keys now online
    fleet:unknown         hash: key -> JSON, robots talking that are not registered
    fleet:outbound        stream: messages fleetcore wants sent (the bridge sends them)
    fleet:fleetcore       hash: which fleetcore instance is active, and its last tick

Only the bridge marks robots online (a valid message arrived). The bridge (the robot said it is going) and
the fleetcore watchdog (nothing for FLEET_OFFLINE_AFTER_S) mark them offline. Both changes are atomic, so a
message arriving as the watchdog fires cannot leave a talking robot offline."""
import json
import time

import redis
import redis.asyncio as aioredis
from django.conf import settings

PREFIX = 'fleet:'
SEEN = PREFIX + 'seen'
ONLINE = PREFIX + 'online'
UNKNOWN = PREFIX + 'unknown'
OUTBOUND = PREFIX + 'outbound'
FLEETCORE = PREFIX + 'fleetcore'
SLOW = PREFIX + 'fleetcore:slow'                # fleetcore's newest slow turns, newest first (list of JSON, for diagnosis)
BRIDGE = PREFIX + 'bridge'                      # vdabridge's liveness: {at, broker: connected|lost}
WORKERS = PREFIX + 'workers'                    # Celery workers' liveness: {hostname: at}
EPOCH = PREFIX + 'epoch'                        # one more each time a fleetcore takes the lock (fencing)
TRAFFIC = PREFIX + 'traffic'                    # fleetcore's reservations, mirrored (apps.traffic.manager)
TRAFFIC_RELEASE = PREFIX + 'traffic:release'    # robots an operator asked to release (set of keys)
STOPPED = PREFIX + 'stopped'                    # robots under a fleet stop: key -> JSON {since, command}
POSITIONS = PREFIX + 'positions'                # positions operators set on the live map (set of JSON), for fleetcore
RESUME = PREFIX + 'resume'                      # stopped robots an operator asked to resume (set of keys)
MAP_CHANGES = PREFIX + 'mapchanges'             # change candidates from robots, for fleetcore (stream)
MAP_CHANGES_MAXLEN = 20000
SCANS = PREFIX + 'scans'                        # scan commands people gave (start, resume, stop), for fleetcore (list)
CAMERA = PREFIX + 'camera'                      # camera pictures people asked for (ICD Draft 6, Camera), for fleetcore (list)
SCAN_MAP_KEEP_S = 3600


def robot_key(manufacturer, serial):
    return f'{manufacturer}/{serial}'


def scan_map_key(key):
    """fleet:scanmap:<robot key>: the latest scanMap the robot sent (apps.map.scans)."""
    return f'{PREFIX}scanmap:{key}'


def read_scan_map(key):
    raw = sync_client().get(scan_map_key(key))
    return json.loads(raw) if raw else None


def state_key(key):
    return f'{PREFIX}robot:{key}'


# Offline only if still silent: the robot may have spoken since the watchdog looked.
_OFFLINE_IF_SILENT = """
local seen = redis.call('ZSCORE', KEYS[1], ARGV[1])
if seen and tonumber(seen) <= tonumber(ARGV[2]) then
    return redis.call('SREM', KEYS[2], ARGV[1])
end
return 0
"""


def async_client():
    return aioredis.from_url(settings.REDIS_URL, decode_responses=True)


def sync_client():
    return redis.from_url(settings.REDIS_URL, decode_responses=True)


_SET_IF_EPOCH = """
if tonumber(redis.call('GET', KEYS[1]) or '0') ~= tonumber(ARGV[1]) then return 0 end
redis.call('SET', KEYS[2], ARGV[2])
return 1
"""


class LiveStore:
    """For the bridge and fleetcore (asyncio)."""

    def __init__(self, client):
        self.r = client
        self._offline_if_silent = client.register_script(_OFFLINE_IF_SILENT)
        self._set_if_epoch = client.register_script(_SET_IF_EPOCH)
        self.epoch = None   # fleetcore's, once it holds the lock: stamped on what it sends

    async def report(self, key, fields, at=None):
        """A valid message arrived from the robot: merge what it said and mark it seen and online.
        Returns (came_online, previous state dict)."""
        at = at or time.time()
        previous = await self.get(key) or {}
        state = {**previous, **fields, 'received_at': at}
        async with self.r.pipeline(transaction=True) as pipe:
            pipe.set(state_key(key), json.dumps(state))
            pipe.zadd(SEEN, {key: at})
            pipe.sadd(ONLINE, key)
            _, _, added = await pipe.execute()
        return bool(added), previous

    async def went_offline(self, key):
        """The robot said it is going (VDA connection OFFLINE or CONNECTIONBROKEN). True if it was online."""
        return bool(await self.r.srem(ONLINE, key))

    async def silent_since(self, cutoff):
        """Online robots whose last message is at or before cutoff (epoch seconds)."""
        keys = await self.r.zrangebyscore(SEEN, '-inf', cutoff)
        if not keys:
            return []
        online = await self.r.smismember(ONLINE, keys)
        return [k for k, on in zip(keys, online) if on]

    async def offline_if_silent(self, key, cutoff):
        """Marks the robot offline only if it has still said nothing since cutoff. True if it changed."""
        return bool(await self._offline_if_silent(keys=[SEEN, ONLINE], args=[key, cutoff]))

    async def get(self, key):
        raw = await self.r.get(state_key(key))
        return json.loads(raw) if raw else None

    async def online(self):
        return set(await self.r.smembers(ONLINE))

    async def unknown_robot(self, key, topic, reason=''):
        await self.r.hset(UNKNOWN, key, json.dumps({'last_seen': time.time(), 'topic': topic, 'reason': reason}))

    async def map_changes(self, key, candidates, at):
        """Queues a robot's change candidates for fleetcore (apps.map.changes), with when they arrived."""
        await self.r.xadd(MAP_CHANGES, {'robot': key, 'at': at, 'candidates': json.dumps(candidates)},
                          maxlen=MAP_CHANGES_MAXLEN, approximate=True)

    async def scan_map(self, key, data):
        """The latest map so far from a robot scanning a floor (ICD scanMap), for the scan's live view. Kept an hour."""
        await self.r.set(scan_map_key(key), json.dumps(data), ex=SCAN_MAP_KEEP_S)

    async def send(self, key, kind, body, created):
        """Queues an outbound message for the bridge (only fleetcore calls this: build spec rule 5). created
        is the FMS clock's time (apps.core.clock), the clock the bridge judges the message's age by."""
        fields = {'robot': key, 'kind': kind, 'body': json.dumps(body), 'created': created}
        if self.epoch is not None:
            fields['epoch'] = self.epoch   # the bridge drops it once another fleetcore has taken over
        await self.r.xadd(OUTBOUND, fields, maxlen=10000, approximate=True)

    async def set_as_holder(self, key, value):
        """Sets key only while this fleetcore's epoch is still the current one. True if it did."""
        return bool(await self._set_if_epoch(keys=[EPOCH, key], args=[self.epoch, value]))


LIVE_STALE_S = 5.0   # live state older than this (by the robot's own timestamp) is not acted on


def reported_at(state):
    """The robot's own timestamp on its newest message, as clock seconds (None if it has none)."""
    from datetime import datetime
    text = (state or {}).get('robot_time')
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def read_live(keys):
    """For the API (synchronous): {key: state dict with 'online' and 'silent_for_s'} for the given keys.
    A robot counts as online only if the watchdog has not marked it offline and it has spoken within the
    offline limit, so a stopped fleetcore cannot leave a silent robot showing online."""
    keys = list(keys)
    if not keys:
        return {}
    from apps.core import clock
    r = sync_client()
    now = clock.now()
    with r.pipeline() as pipe:
        pipe.mget([state_key(k) for k in keys])
        pipe.smismember(ONLINE, keys)
        raw, online = pipe.execute()
    out = {}
    for key, blob, on in zip(keys, raw, online):
        state = json.loads(blob) if blob else {}
        silent = now - state['received_at'] if 'received_at' in state else None
        state['online'] = bool(on) and silent is not None and silent <= settings.FLEET_OFFLINE_AFTER_S
        state['silent_for_s'] = round(silent, 1) if silent is not None else None
        out[key] = state
    return out


def read_unknown():
    r = sync_client()
    return {k: json.loads(v) for k, v in r.hgetall(UNKNOWN).items()}


def read_bridge():
    """vdabridge's last word: when, and whether it had the broker then."""
    data = sync_client().hgetall(BRIDGE)
    if 'at' in data:
        data['age_s'] = round(time.time() - float(data['at']), 2)
    return data


def read_workers():
    """{hostname: seconds since it last said it was alive}."""
    now = time.time()
    return {host: round(now - float(at), 2) for host, at in sync_client().hgetall(WORKERS).items()}


def read_fleetcore():
    r = sync_client()
    data = r.hgetall(FLEETCORE)
    if 'tick_at' in data:
        data['tick_age_s'] = round(time.time() - float(data['tick_at']), 2)
    return data
