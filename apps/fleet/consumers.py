"""The live map's feed: /ws/fleet/<floor_id>/?token=<sign-in token> (build spec section 6).

Read-only: every command goes through the REST API, where it is authorised and audited. A browser cannot set
headers on a WebSocket, so the sign-in token comes in the query string; the person must have the operator app.

Each connection sends, as JSON messages with a `type`:

- `robots`, twice a second (FMS spec: positions at 2 Hz): every robot on the floor with its pose, battery and
  state, whether it is under a fleet stop, and its mission;
- `traffic`, when it changes: each robot's route ahead (released part and horizon) and what it holds, who
  waits for whom, from fleetcore's mirror;
- `missions`, when any changes: the floor's active missions and those ended in the last 15 minutes;
- `alerts`, when they change: the open alerts of the floor and the fleet-wide ones;
- `fleet`, when it changes: which robots are under a fleet stop.

Each connection reads Redis and Postgres itself: a handful of operator screens, not thousands."""
import asyncio
import json
from datetime import timedelta
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.db.models import Q
from django.utils import timezone

from apps.core import clock

TICK_S = 0.5
SLOW_EVERY = 2          # missions, alerts and robots' records: every second tick
ENDED_WINDOW_MIN = 15
NOT_SIGNED_IN, NO_ACCESS, NO_FLOOR = 4401, 4403, 4404


def _user_for(token):
    from rest_framework.authtoken.models import Token

    from apps.core.permissions import user_apps
    found = Token.objects.select_related('user').filter(key=token or '').first()
    user = found.user if found else None
    if user is None or not user.is_active or user.must_change_password:
        return None, NOT_SIGNED_IN
    if 'operator' not in user_apps(user):
        return None, NO_ACCESS
    return user, None


def _floor_exists(floor_id, user):
    """The floor exists and is in the person's scope (apps.site.scope); outside it, it is not found."""
    from apps.site import scope
    from apps.site.models import Floor
    return Floor.objects.filter(pk=floor_id).exists() and scope.allows(user, floor_id)


def _records(floor_id):
    """The floor's robots, missions and alerts, from Postgres."""
    from apps.fleet.models import Alert
    from apps.fleet.serializers import AlertSerializer
    from apps.mission.models import FINAL, Mission
    from apps.mission.serializers import MissionSerializer
    from apps.robot.live import robot_key
    from apps.robot.models import Robot

    robots = {}
    for r in Robot.objects.select_related('model', 'current_map_version'):
        if r.current_map_version_id and r.current_map_version.floor_id == floor_id:
            robots[robot_key(r.manufacturer, r.serial)] = {
                'id': r.pk, 'name': r.name, 'serial': r.serial, 'status': r.status,
                'length_m': r.model.footprint_length_m, 'width_m': r.model.footprint_width_m}
    since = timezone.now() - timedelta(minutes=ENDED_WINDOW_MIN)
    missions = (Mission.objects.filter(floor_id=floor_id)
                .filter(~Q(status__in=FINAL) | Q(ended_at__gte=since))
                .exclude(status__in=['requested', 'validated', 'rejected'])
                .select_related('source', 'destination', 'robot', 'requested_by').order_by('-requested_at')[:200])
    alerts = (Alert.objects.filter(cleared_at__isnull=True).filter(Q(floor_id=floor_id) | Q(floor__isnull=True))
              .select_related('robot', 'acknowledged_by'))
    return (robots, json.loads(json.dumps(MissionSerializer(missions, many=True).data, default=str)),
            json.loads(json.dumps(AlertSerializer(alerts, many=True).data, default=str)))


def _live(keys):
    from apps.robot.live import read_live
    return read_live(keys)


def _stopped():
    from apps.fleet.stop import stopped
    return stopped()


def _traffic(floor_id, keys):
    from apps.robot.live import TRAFFIC, sync_client
    raw = sync_client().get(TRAFFIC)
    snapshot = json.loads(raw) if raw else {}
    prefix = f'{floor_id}|'
    out = {}
    for key, entry in (snapshot.get('robots') or {}).items():
        if key not in keys:
            continue
        plan = entry.get('plan') or {}
        nodes = plan.get('nodes') or []
        progress, released = plan.get('progress', 0), plan.get('released', 0)
        out[key] = {'held': [r[len(prefix):] for r in entry.get('held', []) if r.startswith(prefix)],
                    'route': nodes[progress:], 'released': max(released - progress, 0),
                    'kind': plan.get('kind'), 'waiting_for': entry.get('waiting_for'),
                    'waiting_s': entry.get('waiting_s'), 'windows': entry.get('windows', [])}
    return out


class FleetConsumer(AsyncJsonWebsocketConsumer):

    async def connect(self):
        self.floor_id = int(self.scope['url_route']['kwargs']['floor_id'])
        token = parse_qs(self.scope.get('query_string', b'').decode()).get('token', [None])[0]
        user, refusal = await database_sync_to_async(_user_for)(token)
        if refusal is None and not await database_sync_to_async(_floor_exists)(self.floor_id, user):
            refusal = NO_FLOOR
        await self.accept()
        if refusal:   # accepted first, so the browser sees why
            await self.close(code=refusal)
            return
        self.user = user
        self.task = asyncio.create_task(self.feed())

    async def disconnect(self, code):
        task = getattr(self, 'task', None)
        if task:
            task.cancel()

    async def feed(self):
        sent = {}
        robots, tick = {}, 0
        try:
            while True:
                if tick % SLOW_EVERY == 0:
                    robots, missions, alerts = await database_sync_to_async(_records)(self.floor_id)
                    await self._if_changed(sent, 'missions', {'missions': missions})
                    await self._if_changed(sent, 'alerts', {'alerts': alerts})
                live = await asyncio.to_thread(_live, list(robots))
                stopped = await asyncio.to_thread(_stopped)
                rows = []
                for key, record in robots.items():
                    state = live.get(key, {})
                    rows.append({**record, 'key': key, 'stopped': key in stopped, **{
                        f: state.get(f) for f in ('online', 'x', 'y', 'theta', 'battery', 'charging', 'driving',
                                                  'paused', 'pause_button', 'operating_mode', 'e_stop', 'errors', 'lamp_on',
                                                  'order_id', 'last_node_id', 'silent_for_s')}})
                await self.send_json({'type': 'robots', 'at': clock.now(), 'robots': rows})
                await self._if_changed(sent, 'fleet', {'stopped': sorted(k for k in stopped if k in robots)})
                traffic = await asyncio.to_thread(_traffic, self.floor_id, set(robots))
                await self._if_changed(sent, 'traffic', {'robots': traffic})
                tick += 1
                await asyncio.sleep(TICK_S)
        except asyncio.CancelledError:
            pass

    async def _if_changed(self, sent, kind, body):
        text = json.dumps(body, sort_keys=True, default=str)
        if sent.get(kind) != text:
            sent[kind] = text
            await self.send_json({'type': kind, **body})
