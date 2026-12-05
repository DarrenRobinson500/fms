"""The event log: one timeline from the FMS's own records, newest first, with only what is worth reading."""
from django.test import TestCase

from apps.core import audit
from apps.core.tests.helpers import make_user
from apps.map.models import MapChange
from apps.mission.models import Mission, Status, StatusLog
from apps.robot.models import RobotEvent
from apps.telemetry import eventlog
from apps.traffic.models import Deadlock, TrafficLock

from .helpers import World, at


class EventLogTest(TestCase):

    def setUp(self):
        w = self.w = World()
        self.robot = w.robot('T1')
        other = w.robot('T2', w.other_version)
        self.mission = Mission.objects.create(kind=Mission.Kind.TRANSPORT, floor=w.floor, requested_at=at(9),
                                              robot=self.robot)
        StatusLog.objects.create(mission=self.mission, from_status='', to_status=Status.REQUESTED, at=at(9))
        StatusLog.objects.create(mission=self.mission, from_status=Status.IN_TRANSIT, to_status=Status.DELIVERED,
                                 at=at(9, 5), robot=self.robot)
        w.event(self.robot, at(9, 1), RobotEvent.Kind.ONLINE, by='state')
        w.state(self.robot, at(9, 2), w.version, changed=['last_node_id'])                     # raw telemetry
        w.state(self.robot, at(9, 3), w.version, charging=True, changed=['charging'])          # worth reading
        w.event(self.robot, at(9, 4), RobotEvent.Kind.ERROR,
                errors=[{'type': 'bumperContact', 'level': 'FATAL'}])
        w.event(other, at(9, 4), RobotEvent.Kind.OFFLINE, reason='watchdog')
        TrafficLock.objects.create(map_version=w.version, resource='corridor c0', robot=self.robot,
                                   requested_at=at(9, 6), granted_at=at(9, 6, 30), released_at=at(9, 7), waited_s=30)
        Deadlock.objects.create(map_version=w.version, detected_at=at(9, 8), resolved_at=at(9, 8, 4),
                                robots=['T1', 'T9'], victim=self.robot, action=Deadlock.Action.BACK_OFF)
        MapChange.objects.create(floor=w.floor, version=w.version, kind=MapChange.Kind.HAZARD, x_m=2, y_m=3,
                                 first_seen=at(9, 9), last_seen=at(9, 9))
        person, _ = make_user()
        audit.record(person, 'cancel', self.mission, reason='test')

    def test_one_timeline_newest_first_without_raw_telemetry(self):
        entries, cursor = eventlog.read(floors=[self.w.floor.pk])
        kinds = [(e['source'], e['kind']) for e in entries]
        self.assertEqual(kinds, [
            ('map', 'change_raised'), ('traffic', 'deadlock_resolved'), ('traffic', 'deadlock'),
            ('traffic', 'lock_released'), ('traffic', 'lock_granted'), ('mission', 'delivered'),
            ('robot', 'error'), ('robot', 'state'), ('robot', 'online'), ('mission', 'requested'),
            ('map', 'published')])
        self.assertIsNone(cursor)
        self.assertEqual(entries[7]['summary'], 'Tug T1: charging')
        self.assertEqual(entries[4]['summary'], 'Tug T1 took corridor c0 after 30 s')

    def test_the_audit_log_is_for_those_who_work_everywhere(self):
        everywhere, _ = eventlog.read()
        self.assertIn('audit', {e['source'] for e in everywhere})
        self.assertIn(('robot', 'offline'), {(e['source'], e['kind']) for e in everywhere})
        mine, _ = eventlog.read(floors=[self.w.floor.pk])
        self.assertNotIn('audit', {e['source'] for e in mine})

    def test_by_robot_and_by_mission(self):
        by_mission, _ = eventlog.read(mission=self.mission.pk)
        self.assertEqual([e['kind'] for e in by_mission], ['delivered', 'requested'])
        by_robot, _ = eventlog.read(robot=self.robot.pk, sources=['robot', 'traffic'])
        self.assertEqual({e['robot'] for e in by_robot} - {None}, {'Tug T1'})   # a deadlock found names no one
        self.assertIn('deadlock', {e['kind'] for e in by_robot})

    def test_pages(self):
        first, cursor = eventlog.read(floors=[self.w.floor.pk], limit=4)
        self.assertEqual(len(first), 4)
        rest, end = eventlog.read(floors=[self.w.floor.pk], before=cursor, limit=100)
        self.assertEqual(len(first) + len(rest), 11)
        self.assertIsNone(end)
        self.assertTrue(all(e['at'] < cursor for e in rest))
