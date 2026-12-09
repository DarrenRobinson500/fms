"""S4 acceptance, end to end: 20 virtual robots connect and report, faster than real time.

The twenty_robots scenario runs live at 10 times real time: each robot is its own MQTT client of the real
broker (Mosquitto from docker-compose.dev.yml), talking VDA 5050 to the real vdabridge and fleetcore, with
the shared clock (FLEET_CLOCK=shared) so the FMS's heartbeat and watchdog keep simulated time. All 20 must
show online in the API's live state at once, every robot must still hear fmsHeartbeat at the end (so none
stopped for want of one), and the bridge must have refused nothing.

Topics use their own interface name, so a development bridge on the same broker ignores them."""
import asyncio
import sys

from django.db import connection
from django.test import TransactionTestCase, override_settings, tag

from apps.bridge import bridge
from apps.core import clock
from apps.fleetcore import service
from apps.robot.live import read_live
from apps.robot.models import RobotEvent
from apps.robot.tests.helpers import RedisMixin
from apps.sim import runner
from apps.sim.engine import MANUFACTURER
from apps.sim.scenario import load
from apps.sim.setup import map_id, prepare

SPEED = 10
DURATION_S = 60


def refused():
    try:
        return RobotEvent.objects.filter(kind='invalid_message').count()
    finally:
        connection.close()


@tag('serial')   # real processes, MQTT and wall-clock timing: not run in parallel (fleet/testrunner.py)
@override_settings(VDA_INTERFACE='uagvsim', FLEET_CLOCK='shared')
class TwentyRobotsLiveTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        clock.forget()
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    def tearDown(self):
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(None)
        clock.forget()
        super().tearDown()

    def test_twenty_virtual_robots_connect_and_report_faster_than_real_time(self):
        scenario, _ = load('twenty_robots')
        version, robots = prepare(scenario)
        keys = [f'{MANUFACTURER}/{serial}' for serial in robots]
        stats, most_online = asyncio.run(asyncio.wait_for(self.run_fleet(scenario, version, keys), timeout=60))
        self.assertEqual(stats['robots'], 20)
        self.assertEqual(most_online, 20, 'not all 20 robots showed online at once')
        self.assertEqual(stats['heartbeat_ok'], 20, 'robots stopped hearing the heartbeat')
        self.assertGreaterEqual(stats['speed_achieved'], SPEED * 0.9, stats)
        self.assertEqual(stats['sim_seconds'], DURATION_S)
        self.assertEqual(refused(), 0, 'the bridge refused messages')
        self.assertIsNone(self.redis.get(clock.CLOCK_KEY), 'the run must give the clock back')
        print(f"\n  20 robots online at {stats['speed_achieved']}x real time; {DURATION_S} s simulated in "
              f"{stats['wall_seconds']} s; max lag {stats['max_lag_s']} s")

    async def run_fleet(self, scenario, version, keys):
        stop = asyncio.Event()
        bridge_ready, core_active = asyncio.Event(), asyncio.Event()
        tasks = [asyncio.create_task(bridge.run(stop, ready=bridge_ready)),
                 asyncio.create_task(service.run(stop, on_active=core_active.set))]
        most_online = 0
        try:
            await asyncio.wait_for(asyncio.gather(bridge_ready.wait(), core_active.wait()), timeout=10)
            run = asyncio.create_task(runner.live(scenario, speed=SPEED, duration_s=DURATION_S,
                                                  map_id=map_id(version), run_label='test'))
            while not run.done():
                live = await asyncio.to_thread(self.live_online, keys)
                most_online = max(most_online, live)
                await asyncio.sleep(0.25)
            return await run, most_online
        finally:
            stop.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    def live_online(keys):
        return sum(state['online'] for state in read_live(keys).values())
