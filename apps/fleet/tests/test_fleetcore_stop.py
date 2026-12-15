"""fleetcore's part in a fleet stop and in alerts: it tells each stopped robot again every second, a resume
unmarks the robot and sends stopPause, and robots' troubles raise and clear alerts."""
import asyncio
import json

from django.test import TransactionTestCase

from apps.core.dbworker import DbWorker
from apps.fleet.models import Alert
from apps.fleetcore.service import Fleetcore
from apps.fleetcore.tests.test_fleetcore import Clock
from apps.robot.live import OUTBOUND, RESUME, STOPPED, LiveStore, async_client
from apps.robot.tests.helpers import RedisMixin, make_robot


class FleetcoreStopTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        self.robot = make_robot()
        make_robot(name='Tug 2', serial='R2')
        self.clock = Clock()

    def run_core(self, steps):
        async def go():
            client = async_client()
            db = DbWorker('test-db')
            core = Fleetcore(LiveStore(client), db, clock=self.clock, instance='test')
            await core.refresh_registry(force=True)
            try:
                return await steps(core, core.store)
            finally:
                await client.aclose()
                db.close()
        return asyncio.run(go())

    def sent(self, kind_of_action):
        return [f['robot'] for _, f in self.redis.xrange(OUTBOUND)
                if any(a['actionType'] == kind_of_action for a in json.loads(f['body'])['actions'])]

    def test_a_stopped_robot_is_told_again_every_second(self):
        self.redis.hset(STOPPED, 'acme/R1', json.dumps({'since': self.clock.t, 'command': 1}))

        async def steps(core, store):
            for _ in range(3):
                await core.fleet_stop()
                await core.heartbeat()
                self.clock.t += 1
            return core.stopped
        self.assertEqual(self.run_core(steps), {'acme/R1'})
        self.assertEqual(self.sent('startPause'), ['acme/R1'] * 3)

    def test_a_resume_unmarks_the_robot_and_sends_stop_pause(self):
        self.redis.hset(STOPPED, mapping={'acme/R1': '{}', 'acme/R2': '{}'})
        self.redis.sadd(RESUME, 'acme/R1')

        async def steps(core, store):
            await core.fleet_stop()
            return core.stopped
        self.assertEqual(self.run_core(steps), {'acme/R2'})
        self.assertEqual(set(self.redis.hkeys(STOPPED)), {'acme/R2'})
        self.assertEqual(self.sent('stopPause'), ['acme/R1'])
        self.assertFalse(self.redis.smembers(RESUME))

    def test_a_robot_offline_then_back_and_a_fault_raise_and_clear_alerts(self):
        fatal = {'errors': [{'type': 'motor', 'level': 'FATAL', 'description': 'drive motor fault'}]}

        async def silent(core, store):
            await store.report('acme/R1', {}, at=self.clock.t)
            await store.report('acme/R2', fatal, at=self.clock.t)
            self.clock.t += 5
            await core.watchdog()                       # both silent: offline

        async def back(core, store):
            await store.report('acme/R1', {}, at=self.clock.t)
            await store.report('acme/R2', fatal, at=self.clock.t)
            await core.alerts()
        self.run_core(silent)
        self.assertEqual(set(Alert.objects.filter(kind='offline', cleared_at__isnull=True).values_list('key', flat=True)),
                         {'offline:acme/R1', 'offline:acme/R2'})
        self.run_core(back)
        self.assertFalse(Alert.objects.filter(kind='offline', cleared_at__isnull=True).exists())
        fault = Alert.objects.get(kind='fault')
        self.assertEqual((fault.message, fault.cleared_at), ('Tug 2: drive motor fault', None))

    def test_the_fleet_stop_alert_clears_once_no_robot_is_stopped(self):
        from apps.fleet.alerts import raise_alert
        from apps.fleet.stop import FLEET_STOP_ALERT
        raise_alert(FLEET_STOP_ALERT, 'fleet_stop', 'critical', 'Fleet stopped')
        self.redis.hset(STOPPED, 'acme/R1', '{}')

        async def steps(core, store):
            await core.fleet_stop()
            await core.alerts()
        self.run_core(steps)
        self.assertTrue(Alert.objects.filter(kind='fleet_stop', cleared_at__isnull=True).exists())
        self.redis.sadd(RESUME, 'acme/R1')
        self.run_core(steps)
        self.assertFalse(Alert.objects.filter(kind='fleet_stop', cleared_at__isnull=True).exists())


class FleetcorePositionTest(FleetcoreStopTest):

    def test_a_position_an_operator_set_goes_as_init_position(self):
        from apps.robot.live import POSITIONS
        self.redis.sadd(POSITIONS, json.dumps({'robot': 'acme/R1', 'x': 4.3, 'y': 2.4, 'theta': 1.57,
                                               'mapId': 'floor1-v3', 'lastNodeId': 'N1', 'at': self.clock.t}))

        async def steps(core, store):
            await core.fleet_stop()
        self.run_core(steps)
        [(_, fields)] = [(i, f) for i, f in self.redis.xrange(OUTBOUND)]
        [action] = json.loads(fields['body'])['actions']
        self.assertEqual((fields['robot'], action['actionType']), ('acme/R1', 'initPosition'))
        self.assertEqual({p['key']: p['value'] for p in action['actionParameters']},
                         {'x': 4.3, 'y': 2.4, 'theta': 1.57, 'mapId': 'floor1-v3', 'lastNodeId': 'N1'})
        self.assertFalse(self.redis.smembers(POSITIONS), 'sent once')

    def test_an_order_under_way_is_cancelled_first(self):
        from apps.fleet.position import init_position_message
        pose = {'x': 4.3, 'y': 2.4, 'theta': 1.57, 'mapId': 'floor1-v3', 'lastNodeId': 'N1'}
        sent = init_position_message(pose, 1.0, {'order_id': 'm7-1', 'nodes_left': 2})['actions']
        self.assertEqual([(a['actionType'], a['actionId']) for a in sent],
                         [('cancelOrder', 'm7-1-cancel'), ('initPosition', 'init-1000')])
        done = init_position_message(pose, 1.0, {'order_id': 'm7-1', 'nodes_left': 0})['actions']
        self.assertEqual([a['actionType'] for a in done], ['initPosition'])
