"""S3 acceptance, end to end: a robot shows offline within 3 s of losing its connection.

A robot reports over the real broker (Mosquitto from docker-compose.dev.yml) at 2 Hz, as FMS spec 14.1
asks, through the real vdabridge and fleetcore. Then its link drops: it simply goes quiet, as when Wi-Fi is
lost, so the broker sends no last will and only the watchdog can notice. The robot must show offline in
the API's live state within 3 s of its last message. Meanwhile it must have received fmsHeartbeat.

Topics use their own interface name, so a development bridge on the same broker ignores them."""
import asyncio
import json
import sys
import time
from datetime import datetime, timezone

import aiomqtt
from django.conf import settings
from django.db import connection
from django.test import TransactionTestCase, override_settings, tag

from apps.bridge import bridge
from apps.bridge.vda5050 import vda_time
from apps.fleetcore import service
from apps.robot.live import ONLINE, read_live
from apps.robot.models import RobotEvent
from apps.robot.tests.helpers import RedisMixin, make_robot, payload_of

INTERFACE = 'uagvtest'


def offline_event_written():
    """Asked from a worker thread, which must close its own connection or the test database cannot be dropped."""
    try:
        return RobotEvent.objects.filter(kind='offline').exists()
    finally:
        connection.close()


def state(header):
    body = payload_of('valid', 'state_driving')
    body.update(headerId=header, timestamp=vda_time(datetime.now(timezone.utc)))
    return json.dumps(body)


@tag('serial')   # real processes, MQTT and wall-clock timing: not run in parallel (fleet/testrunner.py)
@override_settings(VDA_INTERFACE=INTERFACE)
class OfflineWithinThreeSecondsTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        self.robot = make_robot()
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    def tearDown(self):
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(None)
        super().tearDown()

    def test_a_robot_that_goes_quiet_shows_offline_within_3_seconds(self):
        result = asyncio.run(asyncio.wait_for(self.run_fleet(), timeout=30))
        last_sent, online_seen, shown_offline, marked_offline, heartbeats = result
        self.assertTrue(online_seen, 'the robot never showed online')
        self.assertGreater(heartbeats, 0, 'the robot received no fmsHeartbeat')
        shown, marked = shown_offline - last_sent, marked_offline - last_sent
        self.assertLessEqual(shown, 3.0, f'the API showed it offline {shown:.2f} s after the last message')
        self.assertLessEqual(marked, 3.0, f'the watchdog marked it offline {marked:.2f} s after the last message')
        events = list(RobotEvent.objects.filter(robot=self.robot).values_list('kind', 'payload'))
        self.assertTrue(any(k == 'offline' and p['reason'] == 'watchdog' for k, p in events),
                        f'no watchdog offline event among {events}')
        print(f'\n  offline {shown:.2f} s (API) and {marked:.2f} s (watchdog) after the robot went quiet; '
              f'{heartbeats} heartbeat(s) received')

    async def run_fleet(self):
        stop = asyncio.Event()
        bridge_ready, core_active = asyncio.Event(), asyncio.Event()
        tasks = [asyncio.create_task(bridge.run(stop, ready=bridge_ready)),
                 asyncio.create_task(service.run(stop, on_active=core_active.set))]
        try:
            await asyncio.wait_for(asyncio.gather(bridge_ready.wait(), core_active.wait()), timeout=10)
            return await self.robot_session()
        finally:
            stop.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def robot_session(self):
        base = f'{INTERFACE}/v2/acme/R1'
        heartbeats = 0
        async with aiomqtt.Client(settings.MQTT_HOST, settings.MQTT_PORT, identifier='test-robot-R1') as robot:
            await robot.subscribe(f'{base}/instantActions')

            async def listen():
                nonlocal heartbeats
                async for message in robot.messages:
                    actions = json.loads(message.payload)['actions']
                    heartbeats += sum(a['actionType'] == 'fmsHeartbeat' for a in actions)
            listener = asyncio.create_task(listen())

            online_seen = False
            last_sent = time.time()
            for header in range(6):  # 3 s of state at 2 Hz
                await robot.publish(f'{base}/state', state(header))
                last_sent = time.time()
                await asyncio.sleep(0.5)
                online_seen = online_seen or await self.live_online()
            # The link drops: nothing more from the robot. Watch the API's view of it, and the watchdog's.
            shown = marked = None
            while (shown is None or marked is None) and time.time() - last_sent < 10:
                if shown is None and not await self.live_online():
                    shown = time.time()
                if marked is None and not self.redis.sismember(ONLINE, 'acme/R1'):
                    marked = time.time()
                await asyncio.sleep(0.02)
            # The watchdog writes its event just after marking; let it land before everything stops.
            for _ in range(50):
                if await asyncio.to_thread(offline_event_written):
                    break
                await asyncio.sleep(0.02)
            listener.cancel()
        return last_sent, online_seen, shown or float('inf'), marked or float('inf'), heartbeats

    async def live_online(self):
        return await asyncio.to_thread(lambda: read_live(['acme/R1'])['acme/R1']['online'])
