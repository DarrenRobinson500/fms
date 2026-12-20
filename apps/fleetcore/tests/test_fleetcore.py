"""fleetcore in S3: the watchdog, the heartbeat, failing to stop, and one active instance (build spec rules
2, 3 and 5)."""
import asyncio
import json
from unittest import mock

from django.conf import settings
from django.test import TransactionTestCase, override_settings

from apps.core.asyncrun import selector_policy
from apps.core.dbworker import DbWorker
from apps.fleetcore.service import AdvisoryLock, Fleetcore
from apps.robot.live import CAMERA, EPOCH, FLEETCORE, OUTBOUND, SLOW, TRAFFIC, LiveStore, async_client, read_live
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

    def test_a_picture_asked_for_is_aged_from_after_the_database_work(self):
        """Else a slow moment in the database has the bridge drop it as stale (19 December 2026)."""
        def slow_step(commands, live, now):
            self.clock.t += 2.7
            return [(c['robot'], 'instantActions', {'actions': []}) for c in commands]

        async def steps(core, store):
            core.camera.step = slow_step
            await store.r.rpush(CAMERA, json.dumps({'image_id': 'a', 'robot': 'acme/R1'}))
            await core.follow_camera()
        self.scenario(steps)
        [(_, sent)] = self.redis.xrange(OUTBOUND)
        self.assertEqual(float(sent['created']), self.clock.t)

    def test_a_slow_turn_is_kept_with_its_steps_and_a_quick_one_is_not(self):
        async def steps(core, store):
            await core.tick()
            timed = set(core.steps)
            await core.turn_done(0.1)
            quick = await store.r.llen(SLOW)
            core.steps = {'heartbeat': 0.4, 'dispatch': 2.6, 'epoch': 0.001}
            await core.turn_done(3.0)
            return timed, quick, core.steps
        timed, quick, left = self.scenario(steps)
        self.assertLessEqual({'registry', 'fleet_stop', 'heartbeat', 'watchdog', 'alerts', 'scans', 'camera'}, timed)
        self.assertEqual((quick, left), (0, {}))
        [kept] = [json.loads(s) for s in self.redis.lrange(SLOW, 0, -1)]
        self.assertEqual((kept['took_s'], list(kept['steps'].items())), (3.0, [('dispatch', 2.6), ('heartbeat', 0.4)]))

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
                # Postgres frees the lock once the closed session has ended on the server, a moment later: the
                # standby tries again, as it does in service (failed about one run in three without this).
                for _ in range(20):
                    acquired = await second.try_acquire()
                    if acquired:
                        break
                    await asyncio.sleep(0.1)
                results += [acquired, await second.still_held()]
                return results
            finally:
                await first.release()
                await second.release()
        self.assertEqual(asyncio.run(go()), [True, False, True, False, True, True])

    @override_settings(FLEET_LOCK_IDLE_TIMEOUT_S=1)
    def test_a_hung_holder_loses_the_lock_and_the_standby_takes_it(self):
        """FMS-NFR-06: an active instance that hangs keeps its connection open but says nothing on it; Postgres
        ends that session after the idle timeout, so the lock is free for the standby."""
        async def go():
            hung, standby = AdvisoryLock(settings.FLEET_ADVISORY_LOCK_KEY), AdvisoryLock(settings.FLEET_ADVISORY_LOCK_KEY)
            try:
                results = [await hung.try_acquire(), await standby.try_acquire()]
                await asyncio.sleep(1.5)   # hung: no word on its connection
                results += [await standby.try_acquire(), await hung.still_held()]
                return results
            finally:
                await hung.release()
                await standby.release()
        self.assertEqual(asyncio.run(go()), [True, False, True, False])

    @override_settings(FLEET_LOCK_IDLE_TIMEOUT_S=1)
    def test_a_holder_that_keeps_checking_keeps_the_lock(self):
        async def go():
            active, standby = AdvisoryLock(settings.FLEET_ADVISORY_LOCK_KEY), AdvisoryLock(settings.FLEET_ADVISORY_LOCK_KEY)
            try:
                await active.try_acquire()
                for _ in range(4):
                    await asyncio.sleep(0.5)
                    assert await active.still_held()
                return await standby.try_acquire()
            finally:
                await active.release()
                await standby.release()
        self.assertFalse(asyncio.run(go()))


class HungInATransactionTest(TransactionTestCase):
    """A fleetcore hung inside a transaction must not keep its row locks: its database thread's sessions end after
    the idle timeout (CONVENTIONS 111)."""

    def test_the_database_thread_runs_with_the_timeout(self):
        from django.db import connection

        def show():
            with connection.cursor() as cursor:
                cursor.execute('SHOW idle_in_transaction_session_timeout')
                return cursor.fetchone()[0]

        async def go():
            db = DbWorker('test-db', session=["SET idle_in_transaction_session_timeout = '7s'"])
            try:
                first = await db.run(show)
                await db.run(lambda: connection.close())   # a new connection gets it too (looked up on the thread)
                return first, await db.run(show)
            finally:
                db.close()
        self.assertEqual(asyncio.run(go()), ('7s', '7s'))


class FencingTest(RedisMixin, TransactionTestCase):
    """An instance that hung and woke after another took over must not act alongside it (CONVENTIONS 110)."""

    def setUp(self):
        super().setUp()
        make_robot()

    def test_each_turn_has_an_epoch_and_an_earlier_one_stands_down(self):
        async def go():
            client = async_client()
            dbs = [DbWorker('test-db-a'), DbWorker('test-db-b')]
            first, second = (Fleetcore(LiveStore(client), db, instance=name) for db, name in zip(dbs, 'ab'))
            try:
                await first.activate()
                was_current = await first.still_current()
                await first.store.send('acme/R1', 'instantActions', {'actions': []}, created=1.0)
                await second.activate()
                await first.store.set_as_holder(TRAFFIC, 'from the old one')
                await second.store.set_as_holder(TRAFFIC, 'from the new one')
                return (first.epoch, second.epoch, was_current, await first.still_current(), await second.still_current())
            finally:
                await client.aclose()
                for db in dbs:
                    db.close()
        first, second, was_current, first_now, second_now = asyncio.run(go())
        self.assertEqual((second, was_current, first_now, second_now), (first + 1, True, False, True))
        self.assertEqual(int(self.redis.get(EPOCH)), second)
        self.assertEqual(self.redis.get(TRAFFIC), 'from the new one')
        self.assertEqual(self.redis.xrange(OUTBOUND)[0][1]['epoch'], str(first))
