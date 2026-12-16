"""vdabridge: VDA 5050 over MQTT to and from the FMS (build spec section 3, steps 2 and 4).

Inbound, for each message from a robot:
  1. decode and validate it (messages.decode). An invalid message is dropped and written to robot_event
     as invalid_message (at most one row per robot every 10 s, counting the ones in between); it never
     reaches live state or fleetcore.
  2. a robot that is not registered is dropped too, and listed in Redis for the Robots page to show.
  3. live state in Redis is updated, and the robot marked online (an online event if it was not).
  4. robot_event gets a state snapshot on every change that matters, and every 10 s besides; new errors
     the robot reports get an error event. A connection message saying the robot is going marks it
     offline at once.

Outbound, messages fleetcore queued on the Redis stream are checked against their schema, given a header
and published. One older than 2 s is dropped rather than sent late: a stale order or heartbeat is worse
than none."""
import asyncio
import json
import logging
import math
import time
from datetime import datetime, timezone

from django.conf import settings
from pydantic import ValidationError

from apps.core import clock as fleet_clock
from apps.core import fleetlog
from apps.robot import events
from apps.robot.live import EPOCH, OUTBOUND, LiveStore, robot_key
from apps.robot.models import RobotEvent

from .messages import InvalidMessage, decode, encode
from .vda5050 import (INFO_LAMP, INFO_SCAN, INFO_UV_SENSOR, INFO_WIFI, SCAN_PHASES, ConnectionState, State,
                      Visualization, vda_time)

REASON_MAX = 200   # of a failed action's resultDescription

logger = logging.getLogger(__name__)

INVALID_EVENT_EVERY_S = 10.0
OUTBOUND_MAX_AGE_S = 2.0
REGISTRY_REFRESH_S = 10.0
ALIVE_EVERY_S = 2.0          # wall seconds: how often the bridge tells the overview page it is up

def _number(text):
    """A number the robot sent as a string (information entries hold strings), or None."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _pose(position, velocity):
    fields = {}
    if position is not None:
        fields.update(x=position.x, y=position.y, theta=position.theta, map_id=position.mapId,
                      position_initialized=position.positionInitialized,
                      localization_score=position.localizationScore)
    if velocity is not None:
        fields.update(vx=velocity.vx, vy=velocity.vy, omega=velocity.omega)
    return fields


def live_fields(message):
    """What live state keeps from a message."""
    fields = {'robot_time': vda_time(message.timestamp)}
    if isinstance(message, State):
        fields.update(
            operating_mode=message.operatingMode.value, driving=message.driving, paused=message.paused,
            battery=message.batteryState.batteryCharge, charging=message.batteryState.charging,
            e_stop=message.safetyState.eStop.value, field_violation=message.safetyState.fieldViolation,
            # references only when there are any (pathBlocked's edgeId: the dispatcher's 60 s reroute).
            errors=[{'type': e.errorType, 'level': e.errorLevel.value, 'description': e.errorDescription,
                     **({'references': {r.referenceKey: r.referenceValue for r in e.errorReferences}}
                        if e.errorReferences else {})}
                    for e in message.errors],
            order_id=message.orderId, order_update_id=message.orderUpdateId, last_node_id=message.lastNodeId,
            last_node_seq=message.lastNodeSequenceId,
            # What the dispatcher follows an order by (S5): nodes still to reach, and each action's status.
            nodes_left=len(message.nodeStates),
            actions={a.actionId: a.actionStatus.value for a in message.actionStates
                     if a.actionType != 'fmsHeartbeat'},
            # Why an action failed, in the robot's words, for staff: shown as it is, never matched on.
            action_reasons={a.actionId: a.resultDescription.strip()[:REASON_MAX] for a in message.actionStates
                            if a.actionStatus.value == 'FAILED' and (a.resultDescription or '').strip()},
            # What the robot carries, by compartment (ICD Draft 3): a load left on after a failed drop keeps its
            # compartment from new picks (apps.mission.dispatcher).
            loads=[{'id': load.loadId, 'position': load.loadPosition} for load in message.loads],
            connection='ONLINE')
        fields['pause_button'] = False
        for info in message.information:
            refs = {r.referenceKey: r.referenceValue for r in info.infoReferences}
            if info.infoType == 'pause':   # ICD Draft 3: which pause holds the robot
                fields['pause_button'] = refs.get('button') == 'true'
            elif info.infoType == INFO_LAMP:
                fields['lamp_on'] = refs.get('lamp') == 'ON'
            elif info.infoType == INFO_UV_SENSOR:
                try:
                    fields['uv_irradiance_w_m2'] = float(refs.get('irradiance_w_m2', ''))
                except ValueError:
                    pass
            elif info.infoType == INFO_WIFI:
                fields['wifi_rssi_dbm'] = _number(refs.get('rssi_dbm'))
            elif info.infoType == INFO_SCAN and refs.get('scanId'):   # ICD Draft 4, Scanning a floor
                fields['scan'] = {'scan_id': refs['scanId'][:64],
                                  'phase': refs.get('phase') if refs.get('phase') in SCAN_PHASES else None,
                                  **{k: _number(refs.get(k)) for k in ('area_m2', 'distance_m', 'frontiers')}}
        if not any(info.infoType == INFO_SCAN for info in message.information):
            fields['scan'] = None
        fields.update(_pose(message.agvPosition, message.velocity))
    elif isinstance(message, Visualization):
        fields.update(_pose(message.agvPosition, message.velocity))
    return fields


class Bridge:
    """The inbound and outbound logic, apart from the MQTT connection (so tests can drive it)."""

    def __init__(self, store: LiveStore, db, clock=fleet_clock.now):
        self.store = store
        self.db = db
        self.clock = clock
        self.robots = {}
        self._registry_at = 0.0
        self._last_snapshot = {}
        self._invalid = {}        # key -> (last event time, refused since)
        self._unknown_logged = {}

    async def refresh_registry(self, force=False):
        now = self.clock()
        if force or not 0 <= now - self._registry_at < REGISTRY_REFRESH_S:
            self.robots = await self.db.run(events.registry)
            self._registry_at = now

    async def _robot(self, key):
        robot = self.robots.get(key)
        if robot is None and not 0 <= self.clock() - self._registry_at < 1.0:  # just registered? look again, not too often
            await self.refresh_registry(force=True)
            robot = self.robots.get(key)
        return robot

    async def _event(self, robot, kind, payload):
        await self.db.run(events.record, robot['id'], kind, payload, datetime.fromtimestamp(self.clock(), timezone.utc))

    # Inbound.

    async def handle(self, topic, payload):
        """One MQTT message. Returns 'ok', 'invalid' or 'unknown'."""
        await self.refresh_registry()
        try:
            t, message = decode(topic, payload)
        except InvalidMessage as exc:
            await self._refused(exc)
            return 'invalid'
        key = robot_key(t.manufacturer, t.serial)
        robot = await self._robot(key)
        if robot is None:
            await self.store.unknown_robot(key, topic)
            if self.clock() - self._unknown_logged.get(key, 0) > 60:
                self._unknown_logged[key] = self.clock()
                fleetlog.log(logger, logging.WARNING, 'message from an unregistered robot dropped', robot=key, topic=topic)
            return 'unknown'

        if t.kind == 'connection' and message.connectionState != ConnectionState.ONLINE:
            if await self.store.went_offline(key):
                await self._event(robot, RobotEvent.Kind.OFFLINE, {'reason': message.connectionState.value})
                fleetlog.log(logger, logging.WARNING, 'went offline', robot=key, reason=message.connectionState.value)
            return 'ok'

        if t.kind == 'mapChanges':
            await self.store.map_changes(key, [c.model_dump(mode='json') for c in message.candidates], self.clock())
            return 'ok'

        if t.kind == 'scanMap':   # the map so far, for the scan's live view (apps.map.scans)
            await self.store.scan_map(key, {**message.model_dump(mode='json', include={'scanId', 'grid', 'agvPosition'}),
                                            'received_at': self.clock()})
            return 'ok'

        if t.kind == 'factsheet':
            await self._event(robot, RobotEvent.Kind.FACTSHEET, message.model_dump(mode='json'))
            fields = {}
        else:
            fields = live_fields(message)
        came_online, previous = await self.store.report(key, fields, at=self.clock())
        if came_online:
            await self._event(robot, RobotEvent.Kind.ONLINE, {'by': t.kind})
            fleetlog.log(logger, logging.INFO, 'came online', robot=key)
        if isinstance(message, State):
            await self._after_state(robot, key, previous, {**previous, **fields})
        return 'ok'

    async def _after_state(self, robot, key, previous, current):
        now = self.clock()
        for kind, payload in events.after_state(previous, current, self._last_snapshot.get(key, 0), now,
                                                settings.FLEET_SNAPSHOT_EVERY_S):
            if kind == RobotEvent.Kind.STATE:
                self._last_snapshot[key] = now
            else:
                for e in payload['errors']:
                    fleetlog.log(logger, logging.WARNING, 'robot reported an error', robot=key, error=e['type'],
                                 level=e['level'])
            await self._event(robot, kind, payload)

    async def _refused(self, exc):
        key = robot_key(exc.manufacturer, exc.serial) if exc.manufacturer and exc.serial else None
        robot = await self._robot(key) if key else None
        fleetlog.log(logger, logging.WARNING, 'invalid message dropped', robot=key, topic=exc.topic, reason=exc.reason)
        if robot is None:
            return
        last, since = self._invalid.get(key, (0.0, 0))
        if 0 <= self.clock() - last < INVALID_EVENT_EVERY_S:
            self._invalid[key] = (last, since + 1)
            return
        self._invalid[key] = (self.clock(), 0)
        await self._event(robot, RobotEvent.Kind.INVALID_MESSAGE,
                          {'topic': exc.topic, 'reason': exc.reason, 'refused_since_last_event': since})

    # Outbound.

    async def outbound_message(self, fields, epoch=None):
        """(topic, payload) to publish for one stream entry, or None if it must not be sent. epoch: the current
        fleetcore's; a message from an earlier holder of the lock is dropped (fencing, CONVENTIONS 110)."""
        key, kind = fields['robot'], fields['kind']
        if epoch is not None and 'epoch' in fields and int(fields['epoch']) < epoch:
            fleetlog.log(logger, logging.WARNING, 'message from a fleetcore no longer active dropped', robot=key,
                         kind=kind, epoch=fields['epoch'], current=epoch)
            return None
        age = self.clock() - float(fields['created'])
        if age > OUTBOUND_MAX_AGE_S:
            fleetlog.log(logger, logging.WARNING, 'stale outbound message dropped', robot=key, kind=kind, age_s=round(age, 2))
            return None
        manufacturer, serial = key.split('/', 1)
        header = await self.store.r.incr(f'fleet:header:{key}:{kind}')
        body = {**json.loads(fields['body']), 'headerId': header,
                'timestamp': vda_time(datetime.fromtimestamp(self.clock(), timezone.utc))}
        try:
            return encode(kind, manufacturer, serial, body)
        except ValidationError as exc:
            fleetlog.log(logger, logging.ERROR, 'outbound message failed its schema and was not sent', robot=key,
                         kind=kind, error=str(exc).splitlines()[0])
            return None

    async def outbound(self, publish, stop):
        """Sends what fleetcore queues, until stop is set. Starts from now: nothing queued while the bridge
        was down is sent."""
        last_id = '$'
        while not stop.is_set():
            batches = await self.store.r.xread({OUTBOUND: last_id}, block=200, count=100)
            if not batches:
                continue
            epoch = int(await self.store.r.get(EPOCH) or 0)
            for _, entries in batches:
                for entry_id, fields in entries:
                    last_id = entry_id
                    message = await self.outbound_message(fields, epoch)
                    if message:
                        await publish(*message)


async def run(stop=None, ready=None):
    """The vdabridge process: connects to Mosquitto (reconnecting if it drops) and Redis, and runs until
    stop is set."""
    import aiomqtt

    from apps.core.dbworker import DbWorker
    from apps.robot.live import async_client

    from .messages import subscriptions

    from apps.robot.live import BRIDGE

    stop = stop or asyncio.Event()
    redis_client = async_client()

    async def mark(broker):
        try:
            await redis_client.hset(BRIDGE, mapping={'at': time.time(), 'broker': broker})
        except Exception:   # liveness is for people to read; never let it stop the bridge
            logger.exception('could not mark the bridge alive')

    db = DbWorker('vdabridge-db')
    bridge = Bridge(LiveStore(redis_client), db)
    tls = None
    if settings.MQTT_TLS_CA:
        tls = aiomqtt.TLSParameters(ca_certs=settings.MQTT_TLS_CA, certfile=settings.MQTT_TLS_CERT or None,
                                    keyfile=settings.MQTT_TLS_KEY or None)
    try:
        while not stop.is_set():
            try:
                # One client ID per interface: a test's bridge must not knock a development bridge off the broker.
                async with aiomqtt.Client(settings.MQTT_HOST, settings.MQTT_PORT,
                                          identifier=f'fms-vdabridge-{settings.VDA_INTERFACE}',
                                          username=settings.MQTT_USERNAME or None,
                                          password=settings.MQTT_PASSWORD or None, tls_params=tls) as client:
                    for topic in subscriptions():
                        await client.subscribe(topic, qos=0)
                    fleetlog.log(logger, logging.INFO, 'connected to the broker', host=settings.MQTT_HOST,
                                 port=settings.MQTT_PORT)
                    if ready:
                        ready.set()

                    async def publish(topic, payload):
                        await client.publish(topic, payload, qos=0)

                    async def alive():   # for the overview page: the bridge is up and has the broker
                        while not stop.is_set():
                            await mark('connected')
                            await asyncio.sleep(ALIVE_EVERY_S)

                    async def inbound():
                        async for message in client.messages:
                            try:
                                await bridge.handle(message.topic.value, message.payload)
                            except Exception:  # one message must not stop the bridge for every robot
                                logger.exception('failed to handle a message on %s', message.topic.value)

                    tasks = [asyncio.create_task(inbound()), asyncio.create_task(bridge.outbound(publish, stop)),
                             asyncio.create_task(alive()), asyncio.create_task(stop.wait())]
                    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:
                        task.cancel()
                    for task in done:
                        if task.exception():
                            raise task.exception()
            except aiomqtt.MqttError as exc:
                fleetlog.log(logger, logging.ERROR, 'lost the broker; reconnecting', error=exc)
                await mark('lost')
                await asyncio.sleep(1)
    finally:
        await redis_client.aclose()
        db.close()
