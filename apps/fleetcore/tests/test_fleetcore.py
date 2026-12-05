"""fleetcore in S3: the watchdog, the heartbeat, failing to stop, and one active instance (build spec rules
2, 3 and 5)."""
import asyncio
import json
from unittest import mock

from django.conf import settings
from django.test import TransactionTestCase

from apps.core.asyncrun import selector_policy
from apps.core.dbworker import DbWorker
from apps.fleetcore.service import AdvisoryLock, Fleetcore
from apps.robot.live import FLEETCORE, OUTBOUND, LiveStore, async_client, read_live
from apps.robot.models import RobotEvent
from apps.robot.tests.helpers import RedisMixin, make_robot


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class FleetcoreTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        self.robot = make_robot()
        make_robot(name='Tug 2', serial='R2')
        self.clock = Clock()

    def scenario(self, steps):
        """Runs steps(core, store) with a fleetcore on a fake clock."""
        async def go():
            client = async_client()
            db = DbWorker('test-db')
            store = LiveStore(client)
            core = Fleetcore(store, db, clock=self.clock, instance='test')
            await core.refresh_registry(force=True)
            try:
                return await steps(core, store)
            finally:
                await client.aclose()
                db.close()
        return asyncio.run(go())

    def test_a_silent_robot_is_marked_offline_once_the_limit_passes(self):
        limit = settings.FLEET_OFFLINE_AFTER_S

        async def steps(core, store):
            await store.report('acme/R1', {'battery': 80}, at=self.clock.t)
            self.clock.t += limit - 0.1
            before = await core.watchdog()
            self.clock.t += 0.2
            after = await core.watchdog()
            again = await core.watchdog()
            return before, after, again
        self.assertEqual(self.scenario(steps), ([], ['acme/R1'], []))
        self.assertFalse(read_live(['acme/R1'])['acme/R1']['online'])
        [event] = RobotEvent.objects.filter(robot=self.robot, kind='offline')
        self.assertEqual(event.payload['reason'], 'watchdog')
        self.assertAlmostEqual(event.payload['silent_for_s'], limit + 0.1, places=1)

    def test_the_limit_is_never_more_than_the_three_seconds_of_rule_3(self):
        self.assertLessEqual(settings.FLEET_OFFLINE_AFTER_S, 3.0)

    def test_a_robot_that_speaks_as_the_watchdog_looks_stays_online(self):
        async def steps(core, store):
            await store.report('acme/R1', {}, at=self.clock.t)
            cutoff = self.clock.t + 0.5
            silent = await store.silent_since(cutoff)        # the watchdog sees it silent...
            await store.report('acme/R1', {}, at=cutoff + 0.1)  # ...the robot speaks...
            changed = await store.offline_if_silent('acme/R1', cutoff)  # ...so it is not marked
            return silent, changed
        self.assertEqual(self.scenario(steps), (['acme/R1'], False))

    def test_a_robot_back_after_going_offline_is_online_again(self):
        async def steps(core, store):
            await store.report('acme/R1', {}, at=self.clock.t)
            self.clock.t += 5
            await core.watchdog()
            came_online, _ = await store.report('acme/R1', {}, at=self.clock.t)
            return came_online
        self.assertTrue(self.scenario(steps))

    def test_the_heartbeat_goes_to_every_robot_once_a_second(self):
        async def steps(core, store):
            sent = [await core.heartbeat()]
            self.clock.t += 0.5
            sent.append(await core.heartbeat())
            self.clock.t += 0.5
            sent.append(await core.heartbeat())
            return sent
        self.assertEqual(self.scenario(steps), [2, 0, 2])
        entries = self.redis.xrange(OUTBOUND)
        self.assertEqual(len(entries), 4)
        _, fields = entries[0]
        action = json.loads(fields['body'])['actions'][0]
        self.assertEqual((fields['kind'], action['actionType'], action['blockingType']), ('instantActions', 'fmsHeartbeat', 'NONE'))

    def test_an_error_halts_the_release_of_work_but_not_the_heartbeat(self):
        async def steps(core, store):
            async def broken():
                raise RuntimeError('allocator failed')
            core.release_work = broken
            await core.tick()
            self.clock.t += 1
            await core.tick()
            return core.halted
        self.assertEqual(self.scenario(steps), 'RuntimeError: allocator failed')
        self.assertEqual(self.redis.hget(FLEETCORE, 'halted'), 'RuntimeError: allocator failed')
        self.assertEqual(self.redis.xlen(OUTBOUND), 4)  # both ticks still sent the heartbeat to both robots

    def test_while_paused_for_testing_nothing_happens_but_the_mark_that_it_is_alive(self):
        async def steps(core, store):
            async def release():
                raise AssertionError('no work may be released while paused')
            core.release_work = release
            await store.report('acme/R1', {}, at=self.clock.t)
            self.clock.t += 10   # long silent, but time is frozen: the watchdog must not run
            with mock.patch('apps.fleetcore.service.clock.paused', return_value=True):
                await core.tick()
        self.scenario(steps)
        self.assertEqual(self.redis.xlen(OUTBOUND), 0, 'no heartbeat while paused')
        self.assertTrue(read_live(['acme/R1'])['acme/R1']['online'])
        self.assertEqual(self.redis.hget(FLEETCORE, 'instance'), 'test')


class OneActiveInstanceTest(TransactionTestCase):
    """Rule 5: only the instance holding the advisory lock acts; a standby takes over when it is free."""

    def setUp(self):
        # psycopg's async connections need the selector loop on Windows; do not rely on an earlier test.
        self.policy = asyncio.get_event_loop_policy()
        selector_policy()

    def tearDown(self):
        asyncio.set_event_loop_policy(self.policy)

    def test_only_one_instance_holds_the_lock(self):
        async def go():
            first, second = AdvisoryLock(settings.FLEET_ADVISORY_LOCK_KEY), AdvisoryLock(settings.FLEET_ADVISORY_LOCK_KEY)
            try:
                results = [await first.try_acquire(), await second.try_acquire(), await first.still_held(),
                           await second.still_held()]
                await first.release()  # the active instance stops or its connection drops
                results += [await second.try_acquire(), await second.still_held()]
                return results
            finally:
                await first.release()
                await second.release()
        self.assertEqual(asyncio.run(go()), [True, False, True, False, True, True])
