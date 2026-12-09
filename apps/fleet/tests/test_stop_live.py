"""S7 acceptance, end to end: a fleet stop reaches every robot within 1 s (build spec rule 7, FMS-SAF-08).

The twenty_robots scenario runs live in real time: 20 virtual robots, each its own MQTT client of the real
broker (Mosquitto from docker-compose.dev.yml), driving their laps through the real vdabridge and fleetcore.
Once they are all online and moving, the fleet is stopped the way the API stops it (apps.fleet.stop), and
the clock runs until every robot reports itself paused: each robot's time is from the stop being asked for to
the FMS holding the robot's own report that it has paused, so it includes the way back. Then they must all
stay stopped, and fleetcore must keep them so.

Topics use their own interface name, so a development bridge on the same broker ignores them."""
import asyncio
import sys
import time

from django.db import connection
from django.test import TransactionTestCase, override_settings, tag

from apps.bridge import bridge
from apps.core import clock
from apps.fleet import stop as fleet_stop
from apps.fleetcore import service
from apps.robot.live import read_live
from apps.robot.tests.helpers import RedisMixin
from apps.sim import runner
from apps.sim.engine import MANUFACTURER
from apps.sim.scenario import load
from apps.sim.setup import map_id, prepare

DURATION_S = 25
LIMIT_S = 1.0


def stop_the_fleet():
    try:
        return fleet_stop.stop_fleet(None, 'acceptance test')
    finally:
        connection.close()


@tag('serial')   # real processes, MQTT and wall-clock timing: not run in parallel (fleet/testrunner.py)
@override_settings(VDA_INTERFACE='uagvstop', FLEET_CLOCK='shared')
class FleetStopLiveTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        clock.forget()
        self.policy = asyncio.get_event_loop_policy()   # put back after: later tests may rely on it
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    def tearDown(self):
        asyncio.set_event_loop_policy(self.policy)
        clock.forget()
        super().tearDown()

    def test_a_fleet_stop_reaches_every_robot_within_a_second(self):
        scenario, _ = load('twenty_robots')
        version, robots = prepare(scenario)
        keys = [f'{MANUFACTURER}/{serial}' for serial in robots]
        times, moving_at_stop, still_paused = asyncio.run(
            asyncio.wait_for(self.run_fleet(scenario, version, keys), timeout=60))
        self.assertGreaterEqual(moving_at_stop, 10, 'the test needs robots on the move when the stop comes')
        self.assertEqual(len(times), 20, f'only {len(times)} of 20 robots reported paused')
        slowest = max(times.values())
        self.assertLessEqual(slowest, LIMIT_S, f'the slowest robot took {slowest:.2f} s')
        self.assertEqual(still_paused, 20, 'robots did not stay stopped')
        print(f'\n  fleet stop: all 20 robots paused within {slowest:.2f} s '
              f'(median {sorted(times.values())[10]:.2f} s); {moving_at_stop} were moving')

    async def run_fleet(self, scenario, version, keys):
        stop = asyncio.Event()
        bridge_ready, core_active = asyncio.Event(), asyncio.Event()
        tasks = [asyncio.create_task(bridge.run(stop, ready=bridge_ready)),
                 asyncio.create_task(service.run(stop, on_active=core_active.set))]
        try:
            await asyncio.wait_for(asyncio.gather(bridge_ready.wait(), core_active.wait()), timeout=10)
            run = asyncio.create_task(runner.live(scenario, speed=1, duration_s=DURATION_S,
                                                  map_id=map_id(version), run_label='test'))
            while True:   # all online and moving
                live = await asyncio.to_thread(read_live, keys)
                if all(s['online'] for s in live.values()) and sum(bool(s.get('driving')) for s in live.values()) >= 10:
                    break
                await asyncio.sleep(0.1)
            moving = sum(bool(s.get('driving')) for s in live.values())
            asked = time.monotonic()
            await asyncio.to_thread(stop_the_fleet)
            times = {}
            while len(times) < len(keys) and time.monotonic() - asked < 5:
                for key, state in (await asyncio.to_thread(read_live, keys)).items():
                    if state.get('paused') and key not in times:
                        times[key] = time.monotonic() - asked
                await asyncio.sleep(0.02)
            await asyncio.sleep(3)   # and they stay stopped, fleetcore telling them again each second
            still = sum(bool(s.get('paused')) and not s.get('driving')
                        for s in (await asyncio.to_thread(read_live, keys)).values())
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
            return times, moving, still
        finally:
            stop.set()
            await asyncio.gather(*tasks, return_exceptions=True)
