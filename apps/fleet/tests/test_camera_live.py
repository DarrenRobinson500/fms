"""A camera picture end to end (ICD Draft 6, Camera; DOC-0014): asked for as the API asks, through the real fleetcore,
broker and bridge to simulated robots, and back as an uploaded JPEG. Three robots are asked at once, then one again:
each request gets its own robot's picture, taken where that robot was.

Topics use their own interface name, so a development bridge on the same broker ignores them."""
import asyncio
import sys
import time

from django.db import connection
from django.test import TransactionTestCase, override_settings, tag

from apps.bridge import bridge
from apps.core import clock
from apps.fleet import camera
from apps.fleet.models import RobotImage
from apps.fleetcore import service
from apps.robot.live import read_live
from apps.robot.models import Robot
from apps.robot.tests.helpers import RedisMixin
from apps.sim import runner
from apps.sim.engine import MANUFACTURER
from apps.sim.scenario import load
from apps.sim.setup import map_id, prepare

LIMIT_S = 10.0


def in_thread(function):
    """Run from a worker thread, which must close its own connection or the test database cannot be dropped."""
    def run(*args):
        try:
            return function(*args)
        finally:
            connection.close()
    return run


@in_thread
def ask(serial):
    return camera.ask(None, Robot.objects.get(serial=serial)).pk


@in_thread
def states(ids):
    return dict(RobotImage.objects.filter(pk__in=ids).values_list('pk', 'status'))


@tag('serial')   # real processes, MQTT and wall-clock timing: not run in parallel (fleet/testrunner.py)
@override_settings(VDA_INTERFACE='uagvcamera', FLEET_CLOCK='shared')
class CameraLiveTest(RedisMixin, TransactionTestCase):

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

    def test_pictures_asked_for_arrive_from_the_robots_asked(self):
        scenario, _ = load('twenty_robots')
        version, robots = prepare(scenario)
        serials = list(robots)[:3]
        ids, slowest = asyncio.run(asyncio.wait_for(self.run_fleet(scenario, version, list(robots), serials), timeout=60))
        for pk, serial in zip(ids, serials + serials[:1]):
            image = RobotImage.objects.select_related('robot').get(pk=pk)
            self.assertEqual((image.status, image.robot.serial), ('received', serial), image.why)
            self.assertEqual(camera.read_jpeg(bytes(image.jpeg)), (image.width, image.height))
            self.assertIsNotNone(image.x_m)
        print(f'\n  camera: {len(ids)} pictures asked for and received, the slowest within {slowest:.1f} s')

    async def run_fleet(self, scenario, version, all_serials, serials):
        stop = asyncio.Event()
        bridge_ready, core_active = asyncio.Event(), asyncio.Event()
        tasks = [asyncio.create_task(bridge.run(stop, ready=bridge_ready)),
                 asyncio.create_task(service.run(stop, on_active=core_active.set))]
        run = None
        try:
            await asyncio.wait_for(asyncio.gather(bridge_ready.wait(), core_active.wait()), timeout=10)
            run = asyncio.create_task(runner.live(scenario, speed=1, duration_s=40, map_id=map_id(version),
                                                  run_label='test'))
            keys = [f'{MANUFACTURER}/{s}' for s in all_serials]
            while not all(s['online'] for s in (await asyncio.to_thread(read_live, keys)).values()):
                await asyncio.sleep(0.1)
            ids, slowest = [], 0.0
            for batch in (serials, serials[:1]):
                if run.done():
                    run.result()   # the simulated robots must carry on: say why they did not
                asked = time.monotonic()
                new = [await asyncio.to_thread(ask, s) for s in batch]
                while 'asked' in (await asyncio.to_thread(states, new)).values() and time.monotonic() - asked < LIMIT_S:
                    await asyncio.sleep(0.1)
                slowest = max(slowest, time.monotonic() - asked)
                ids += new
            return ids, slowest
        finally:
            if run is not None:
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)
            stop.set()
            await asyncio.gather(*tasks, return_exceptions=True)
