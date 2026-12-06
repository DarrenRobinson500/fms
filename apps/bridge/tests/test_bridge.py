"""What the bridge does with each message: live state, events, and refusing what is invalid."""
import json

from django.test import TransactionTestCase

from apps.bridge.bridge import Bridge
from apps.core.dbworker import DbWorker
from apps.robot.live import LiveStore, async_client, read_live, read_unknown
from apps.robot.models import RobotEvent
from apps.robot.tests.helpers import RedisMixin, make_robot, payload_of, sample


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def state_with(**changes):
    body = payload_of('valid', 'state_driving')
    body.update(changes)
    return 'uagv/v2/acme/R1/state', json.dumps(body).encode()


class BridgeTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        self.robot = make_robot()
        self.clock = Clock()

    async def asyncSetUp(self):
        self.client = async_client()
        self.db = DbWorker('test-db')
        self.bridge = Bridge(LiveStore(self.client), self.db, clock=self.clock)

    async def asyncTearDown(self):
        await self.client.aclose()
        self.db.close()

    async def run_bridge(self, *messages):
        await self.asyncSetUp()
        try:
            return [await self.bridge.handle(topic, payload) for topic, payload in messages]
        finally:
            await self.asyncTearDown()

    def events(self, kind=None):
        qs = RobotEvent.objects.filter(robot=self.robot).order_by('id')
        return list(qs.filter(kind=kind) if kind else qs)

    async def _step(self, *messages):
        return [await self.bridge.handle(topic, payload) for topic, payload in messages]

    def test_a_valid_state_updates_live_state_and_brings_the_robot_online(self):
        import asyncio
        self.assertEqual(asyncio.run(self.run_bridge(sample('valid', 'state_driving'))), ['ok'])
        live = read_live(['acme/R1'])['acme/R1']
        self.assertEqual((live['battery'], live['x'], live['driving'], live['map_id']), (64.0, 3.21, True, 'floor-2-v1'))
        self.assertEqual([e.kind for e in self.events()], ['online', 'state'])

    def test_snapshots_on_every_change_and_every_ten_seconds(self):
        import asyncio

        async def scenario():
            await self.asyncSetUp()
            try:
                await self._step(state_with())                         # online + first snapshot
                self.clock.t += 0.5
                await self._step(state_with())                         # nothing changed: no snapshot
                self.clock.t += 0.5
                await self._step(state_with(driving=False))            # a change: snapshot
                self.clock.t += 10
                await self._step(state_with(driving=False))            # ten seconds on: snapshot
            finally:
                await self.asyncTearDown()
        asyncio.run(scenario())
        states = self.events('state')
        self.assertEqual(len(states), 3)
        self.assertEqual([s.payload['changed'] for s in states], [[], ['driving'], []])

    def test_a_new_error_is_an_event_of_its_own(self):
        import asyncio
        asyncio.run(self.run_bridge(sample('valid', 'state_driving'), sample('valid', 'state_fatal_error')))
        [error] = self.events('error')
        self.assertEqual(error.payload['errors'][0]['type'], 'bumperContact')

    def test_an_invalid_message_is_logged_and_dropped_and_never_reaches_live_state(self):
        import asyncio

        async def scenario():
            await self.asyncSetUp()
            try:
                outcomes = await self._step(sample('invalid', 'state_battery_over_100'))
                self.clock.t += 1
                outcomes += await self._step(sample('invalid', 'state_missing_battery'))  # within 10 s: counted only
                self.clock.t += 10
                outcomes += await self._step(sample('invalid', 'state_bad_estop'))
                return outcomes
            finally:
                await self.asyncTearDown()
        self.assertEqual(asyncio.run(scenario()), ['invalid'] * 3)
        rows = self.events('invalid_message')
        self.assertEqual(len(rows), 2)
        self.assertIn('batteryCharge', rows[0].payload['reason'])
        self.assertEqual(rows[1].payload['refused_since_last_event'], 1)
        self.assertEqual(read_live(['acme/R1'])['acme/R1']['online'], False)
        self.assertNotIn('battery', read_live(['acme/R1'])['acme/R1'])

    def test_an_unregistered_robot_is_dropped_and_listed(self):
        import asyncio
        topic, raw = sample('valid', 'state_minimal')
        topic = topic.replace('/R1/', '/R9/')
        raw = raw.replace(b'"R1"', b'"R9"')
        self.assertEqual(asyncio.run(self.run_bridge((topic, raw))), ['unknown'])
        self.assertIn('acme/R9', read_unknown())
        self.assertEqual(read_live(['acme/R9'])['acme/R9']['online'], False)

    def test_a_broken_connection_takes_the_robot_offline_at_once(self):
        import asyncio
        asyncio.run(self.run_bridge(sample('valid', 'state_driving'), sample('valid', 'connection_broken')))
        self.assertEqual(read_live(['acme/R1'])['acme/R1']['online'], False)
        self.assertEqual(self.events('offline')[0].payload, {'reason': 'CONNECTIONBROKEN'})

    def test_a_factsheet_is_kept_as_an_event(self):
        import asyncio
        asyncio.run(self.run_bridge(sample('valid', 'factsheet')))
        self.assertEqual(self.events('factsheet')[0].payload['typeSpecification']['seriesName'], 'Tug 300')

    def test_outbound_messages_get_a_header_and_stale_ones_are_dropped(self):
        import asyncio
        body = json.dumps({'actions': [{'actionType': 'fmsHeartbeat', 'actionId': 'hb', 'blockingType': 'NONE'}]})

        async def scenario():
            await self.asyncSetUp()
            try:
                fresh = {'robot': 'acme/R1', 'kind': 'instantActions', 'body': body, 'created': self.clock.t}
                first = await self.bridge.outbound_message(fresh)
                second = await self.bridge.outbound_message(fresh)
                stale = await self.bridge.outbound_message({**fresh, 'created': self.clock.t - 2.5})
                broken = await self.bridge.outbound_message({**fresh, 'body': json.dumps({'actions': []})})
                fenced = [await self.bridge.outbound_message({**fresh, 'epoch': '3'}, epoch=e) for e in (3, 4)]
                return first, second, stale, broken, fenced
            finally:
                await self.asyncTearDown()
        first, second, stale, broken, fenced = asyncio.run(scenario())
        self.assertIsNotNone(fenced[0], 'from the current fleetcore: sent')
        self.assertIsNone(fenced[1], 'from a fleetcore since replaced: dropped')
        self.assertEqual(first[0], 'uagv/v2/acme/R1/instantActions')
        self.assertEqual([json.loads(m[1])['headerId'] for m in (first, second)], [1, 2])
        self.assertIsNone(stale)
        self.assertIsNone(broken)


class MapChangesTest(RedisMixin, TransactionTestCase):
    """Change candidates (custom topic mapChanges) are queued for fleetcore, not put into live state."""
    asyncSetUp, asyncTearDown, run_bridge = BridgeTest.asyncSetUp, BridgeTest.asyncTearDown, BridgeTest.run_bridge

    def setUp(self):
        super().setUp()
        self.robot = make_robot()
        self.clock = Clock()

    def message(self, **candidate):
        body = {'headerId': 1, 'timestamp': '2027-01-15T08:00:00.000Z', 'version': '2.0.0', 'manufacturer': 'acme',
                'serialNumber': 'R1', 'candidates': [{
                    'candidateId': 'c1', 'observedAt': '2027-01-15T08:00:00.000Z', 'mapId': 'floor-2-v1',
                    'geometry': {'type': 'Point', 'coordinates': [4.0, 10.25]}, 'extentM': 0.5, 'kind': 'obstacle',
                    'confidence': 0.8, **candidate}]}
        return 'uagv/v2/acme/R1/mapChanges', json.dumps(body).encode()

    def test_candidates_are_queued_for_fleetcore(self):
        import asyncio

        from apps.map.changes import ReportReader
        reader = ReportReader()
        reader.last_id = '0-0'
        self.assertEqual(asyncio.run(self.run_bridge(self.message(), self.message(kind='hazard'))), ['ok', 'ok'])
        reports = reader.read()
        self.assertEqual([(key, c['kind'], c['extentM']) for key, c in reports],
                         [('acme/R1', 'obstacle', 0.5), ('acme/R1', 'hazard', 0.5)])
        self.assertEqual(reader.read(), [], 'each read once')
        self.assertEqual(read_live(['acme/R1']).get('acme/R1', {}).get('battery'), None)

    def test_a_candidate_that_is_not_a_point_is_refused(self):
        import asyncio
        results = asyncio.run(self.run_bridge(self.message(geometry={'type': 'Point', 'coordinates': ['x', 1]}),
                                              self.message(kind='ghost')))
        self.assertEqual(results, ['invalid', 'invalid'])
