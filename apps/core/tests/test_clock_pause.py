"""The test pause (apps.core.clock): time stops where it is and, on resume, carries on from there without a
jump, with or without a simulator run holding the clock. Never with the wall clock (a site)."""
import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from apps.core import clock
from apps.robot.tests.helpers import RedisMixin


class FakeTime:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def time(self):
        return self.t


@override_settings(FLEET_CLOCK='shared')
class PauseTest(RedisMixin, SimpleTestCase):

    def setUp(self):
        super().setUp()
        self.wall = FakeTime()
        patcher = mock.patch.object(clock, 'time', self.wall)
        patcher.start()
        self.addCleanup(patcher.stop)
        clock.forget()

    def tearDown(self):
        clock.forget()
        super().tearDown()

    def now(self):
        clock.forget()   # read Redis afresh, as a process does once its cached reading is old
        return clock.now()

    def test_without_a_run_time_stops_at_the_pause_and_goes_on_from_there(self):
        start = self.now()
        self.assertEqual(start, self.wall.t)
        self.wall.t += 10
        state = clock.pause(self.redis)
        self.assertEqual(state['frozen'], start + 10)
        self.assertTrue(clock.paused())
        self.wall.t += 300
        self.assertEqual(self.now(), start + 10, 'time must not move while paused')
        self.assertEqual(clock.resume(self.redis), 300)
        self.assertFalse(clock.paused())
        self.assertEqual(self.now(), start + 10, 'no jump on resume')
        self.wall.t += 5
        self.assertEqual(self.now(), start + 15)

    def test_with_a_run_its_clock_is_moved_on_by_the_pause_and_keeps_its_expiry(self):
        wall0 = self.wall.t
        self.assertTrue(clock.publish(self.redis, sim0=wall0, speed_=20, run='run 1', wall0=wall0))
        self.wall.t += 2
        self.assertEqual(self.now(), wall0 + 40)
        clock.pause(self.redis)
        self.wall.t += 60
        self.assertEqual(self.now(), wall0 + 40)
        clock.resume(self.redis)
        self.assertEqual(self.now(), wall0 + 40)
        self.wall.t += 1
        self.assertEqual(self.now(), wall0 + 60)
        self.assertEqual(clock.run_clock(self.redis)['wall0'], wall0 + 60)
        self.assertGreater(self.redis.ttl(clock.CLOCK_KEY), 0, 'the run must still have to keep its clock')
        self.assertIsNone(self.redis.get(clock.OFFSET_KEY))

    def test_a_runs_elapsed_time_counts_its_speeds_and_not_its_pauses(self):
        wall0 = self.wall.t
        clock.publish(self.redis, sim0=wall0, speed_=2, run='run 8', wall0=wall0)
        self.wall.t += 10
        self.assertEqual(clock.run_elapsed(self.redis, 'run 8'), 20)
        clock.set_speed(self.redis, 10, 'run 8')
        self.wall.t += 1
        self.assertEqual(clock.run_elapsed(self.redis, 'run 8'), 30)
        clock.pause(self.redis)
        self.wall.t += 100
        self.assertEqual(clock.run_elapsed(self.redis, 'run 8'), 30)
        clock.resume(self.redis)
        self.wall.t += 1
        self.assertEqual(clock.run_elapsed(self.redis, 'run 8'), 40)
        self.assertIsNone(clock.run_elapsed(self.redis, 'run 9'))

    def test_a_change_of_speed_goes_on_from_where_time_is(self):
        wall0 = self.wall.t
        clock.publish(self.redis, sim0=wall0, speed_=2, run='run 4', wall0=wall0)
        self.wall.t += 10
        self.assertTrue(clock.set_speed(self.redis, 20, 'run 4'))
        self.assertEqual(self.now(), wall0 + 20, 'no jump')
        self.wall.t += 1
        self.assertEqual(self.now(), wall0 + 40)
        self.assertGreater(self.redis.ttl(clock.CLOCK_KEY), 0, 'the run must still have to keep its clock')

    def test_a_change_of_speed_while_paused_starts_from_the_pause(self):
        wall0 = self.wall.t
        clock.publish(self.redis, sim0=wall0, speed_=1, run='run 5', wall0=wall0)
        self.wall.t += 5
        clock.pause(self.redis)
        self.wall.t += 100
        self.assertTrue(clock.set_speed(self.redis, 10, 'run 5'))
        self.assertEqual(self.now(), wall0 + 5)
        clock.resume(self.redis)
        self.wall.t += 2
        self.assertEqual(self.now(), wall0 + 25)

    def test_only_the_run_holding_the_clock_changes_its_speed(self):
        self.assertFalse(clock.set_speed(self.redis, 10, 'run 6'))
        clock.publish(self.redis, sim0=self.wall.t, speed_=1, run='run 6', wall0=self.wall.t)
        self.assertFalse(clock.set_speed(self.redis, 10, 'run 7'))
        self.assertEqual(clock.run_clock(self.redis)['speed'], 1)

    def test_pausing_twice_keeps_the_first_pause_and_resuming_twice_does_nothing(self):
        first = clock.pause(self.redis)
        self.wall.t += 5
        self.assertEqual(clock.pause(self.redis), first)
        self.assertEqual(clock.resume(self.redis), 5)
        self.assertEqual(clock.resume(self.redis), 0)
        self.assertEqual(self.now(), first['frozen'])

    def test_a_run_that_starts_after_a_pause_starts_at_wall_time(self):
        clock.pause(self.redis)
        self.wall.t += 30
        clock.resume(self.redis)
        self.assertEqual(self.now(), self.wall.t - 30)
        clock.publish(self.redis, sim0=self.wall.t, speed_=1, run='run 2', wall0=self.wall.t)
        self.assertIsNone(self.redis.get(clock.OFFSET_KEY))
        self.assertEqual(self.now(), self.wall.t)

    def test_a_resume_after_the_run_has_ended_does_not_bring_its_clock_back(self):
        clock.publish(self.redis, sim0=self.wall.t, speed_=10, run='run 3', wall0=self.wall.t)
        clock.pause(self.redis)
        clock.withdraw(self.redis)
        self.wall.t += 10
        clock.resume(self.redis)
        self.assertIsNone(self.redis.get(clock.CLOCK_KEY))


@override_settings(FLEET_CLOCK='wall')
class NoPauseOnSiteTest(RedisMixin, SimpleTestCase):

    def test_with_the_wall_clock_a_pause_left_in_redis_changes_nothing(self):
        self.redis.set(clock.PAUSE_KEY, json.dumps({'wall': 1.0, 'frozen': 1.0}))
        clock.forget()
        self.assertFalse(clock.pause_available())
        self.assertFalse(clock.paused())
        self.assertGreater(clock.now(), 1_000_000)
