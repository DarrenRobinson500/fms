"""Each KPI worked out from records made by hand, with answers known in advance."""
from datetime import date, timedelta

from django.test import TestCase
from django.utils import timezone

from apps.core import audit
from apps.core.tests.helpers import make_user
from apps.fleet.models import FleetCommand
from apps.map.models import MapChange, MapCurrent
from apps.mission.models import Mission, Status, StatusLog
from apps.robot.models import Robot, RobotEvent
from apps.telemetry.kpis import KPIS, compute, day_window, percentile, store
from apps.telemetry.models import KpiDaily
from apps.traffic.models import Deadlock, TrafficLock

from .helpers import DAY, SYDNEY, World, at

FATAL = [{'type': 'bumperContact', 'level': 'FATAL', 'description': ''}]


def values(floor, day=DAY, now=None):
    return {k: v for k, (v, _) in compute(floor, day, now or timezone.now() + timedelta(days=30)).items()}


def mission(floor, requested, kind=Mission.Kind.TRANSPORT, robot=None, **fields):
    return Mission.objects.create(kind=kind, floor=floor, requested_at=requested, robot=robot, **fields)


def log(m, status, when):
    return StatusLog.objects.create(mission=m, to_status=status, at=when)


class DayTest(TestCase):

    def test_a_day_is_the_sites_calendar_day(self):
        w = World()
        start, end = day_window(w.floor, DAY)
        self.assertEqual((start.astimezone(SYDNEY).hour, (end - start).total_seconds()), (0, 86400))
        self.assertEqual(start.astimezone(SYDNEY).date(), DAY)

    def test_the_day_the_clocks_go_back_has_25_hours(self):
        w = World()
        start, end = day_window(w.floor, date(2026, 4, 5))
        self.assertEqual((end - start).total_seconds(), 25 * 3600)

    def test_percentiles_are_values_that_occurred(self):
        self.assertEqual(percentile([5, 1, 3, 2, 4], 50), 3)
        self.assertEqual(percentile(list(range(1, 101)), 95), 95)
        self.assertIsNone(percentile([], 50))

    def test_every_kpi_is_defined_and_worked_out(self):
        w = World()
        got = compute(w.floor, DAY, now=day_window(w.floor, DAY)[1] + timedelta(hours=1))
        self.assertEqual(set(got) - {'map_staleness_max', 'map_staleness_median'}, set(KPIS) - {
            'map_staleness_max', 'map_staleness_median'})


class TransportTest(TestCase):

    def setUp(self):
        self.w = World()
        robot = self.w.robot('T1')
        f = self.w.floor
        # Delivered in 60, 120 and 300 s; one by its deadline, one late, one with none.
        for requested, took, deadline in ((at(9), 60, at(9, 5)), (at(10), 120, at(10, 1)), (at(11), 300, None)):
            m = mission(f, requested, robot=robot, assigned_at=requested, latest_delivery=deadline,
                        status=Status.CLOSED, ended_at=requested + timedelta(seconds=took + 5))
            log(m, Status.DELIVERED, requested + timedelta(seconds=took))
        failed = mission(f, at(12), robot=robot, assigned_at=at(12), status=Status.FAILED, ended_at=at(12, 10))
        log(failed, Status.FAILED, at(12, 10))
        # Not counted: cancelled before any robot had it; delivered the evening before; on another floor.
        mission(f, at(13), status=Status.CANCELLED, ended_at=at(13, 1))
        before = mission(f, at(23, 50, day=DAY - timedelta(days=1)), robot=robot)
        log(before, Status.DELIVERED, at(23, 59, day=DAY - timedelta(days=1)))
        elsewhere = mission(self.w.other, at(9), robot=robot)
        log(elsewhere, Status.DELIVERED, at(9, 2))

    def test_deliveries_and_their_times(self):
        v = values(self.w.floor)
        self.assertEqual(v['transport_delivered'], 3)
        self.assertEqual(v['transport_on_time_pct'], 50.0)
        self.assertEqual((v['transport_delivery_median_s'], v['transport_delivery_p95_s']), (120, 300))
        self.assertEqual(v['transport_failed_pct'], 25.0)

    def test_on_time_is_unmeasured_when_no_delivery_had_a_deadline(self):
        Mission.objects.update(latest_delivery=None)
        self.assertIsNone(values(self.w.floor)['transport_on_time_pct'])


class UvTest(TestCase):

    def test_rooms_completed_and_time_per_room(self):
        w = World()
        for start, took in ((at(9), 600), (at(10), 900)):
            m = mission(w.floor, start, kind=Mission.Kind.UV_SURFACE, irradiated_s=took - 60)
            log(m, Status.AT_AREA, start)
            log(m, Status.COMPLETED, start + timedelta(seconds=took))
        v = values(w.floor)
        self.assertEqual((v['uv_completed'], v['uv_time_per_room_s'], v['uv_irradiation_min']), (2, 750, 23.0))


class FleetTest(TestCase):

    def setUp(self):
        self.w = World()
        w, r = self.w, self.w.robot('T1')
        self.robot = r
        w.event(r, at(8), RobotEvent.Kind.ONLINE, by='state')
        w.state(r, at(8), w.version)
        w.state(r, at(8, 10), w.version, x=30, y=40, changed=['last_node_id'])        # 50 m
        w.state(r, at(9), w.version, x=30, y=40, errors=FATAL, changed=['errors'])     # faulted...
        w.state(r, at(9, 0, 30), w.version, x=30, y=40, changed=['errors'])            # ...for 30 s
        w.state(r, at(10), w.version, x=30, y=40, charging=True, changed=['charging'])
        w.state(r, at(10, 30), w.version, x=30, y=40, changed=['charging'])            # 30 min charging
        w.event(r, at(12), RobotEvent.Kind.OFFLINE, reason='watchdog')                  # in service 08:00 to 12:00
        mission(w.floor, at(8, 15), robot=r, assigned_at=at(8, 15), ended_at=at(8, 45), status=Status.CLOSED)
        mission(w.floor, at(10), kind=Mission.Kind.CHARGE, robot=r, assigned_at=at(10), ended_at=at(10, 30))
        # Another robot, on the other floor all day: not this floor's.
        o = w.robot('T2', w.other_version)
        w.event(o, at(8), RobotEvent.Kind.ONLINE, by='state')
        w.state(o, at(8), w.other_version)
        w.state(o, at(9), w.other_version, x=100)

    def test_time_in_service_availability_and_charging(self):
        v = values(self.w.floor)
        self.assertEqual(v['fleet_robot_hours'], 4.0)
        self.assertEqual(v['fleet_availability_pct'], round(100 * (4 * 3600 - 30) / (4 * 3600), 2))
        self.assertEqual(v['fleet_charging_pct'], 12.5)

    def test_distance_faults_and_recovery(self):
        v = values(self.w.floor)
        self.assertEqual(v['fleet_distance_km'], 0.05)
        self.assertEqual((v['fleet_faults'], v['fleet_recover_mean_s']), (1, 30))
        self.assertEqual(v['fleet_faults_per_100km'], 2000.0)

    def test_utilisation_is_mission_time_over_available_time_charging_aside(self):
        v = values(self.w.floor)
        self.assertEqual(v['fleet_utilisation_pct'], round(100 * 1800 / (4 * 3600 - 30), 2))

    def test_deliveries_per_robot_hour_use_time_in_service(self):
        m = mission(self.w.floor, at(9), robot=self.robot)
        log(m, Status.DELIVERED, at(9, 5))
        self.assertEqual(values(self.w.floor)['transport_per_robot_hour'], 0.25)

    def test_maintenance_is_not_available(self):
        self.w.event(self.robot, at(11), RobotEvent.Kind.STATUS, status=Robot.Status.MAINTENANCE)
        v = values(self.w.floor)
        self.assertEqual(v['fleet_availability_pct'], round(100 * (3 * 3600 - 30) / (4 * 3600), 2))

    def test_a_robot_online_at_midnight_and_still_reporting_is_in_service_all_day(self):
        w = self.w
        r = w.robot('T3')
        w.event(r, at(22, day=DAY - timedelta(days=1)), RobotEvent.Kind.ONLINE, by='state')
        w.state(r, at(23, day=DAY - timedelta(days=1)), w.version)
        w.state(r, at(12), w.version, x=10)
        w.state(r, at(23, 59, 55), w.version, x=10)
        robots = compute(w.floor, DAY)['fleet_robot_hours'][1]['robots']
        self.assertEqual(robots[str(r.pk)]['service_h'], 24.0)
        self.assertEqual(robots[str(r.pk)]['distance_km'], 0.01)

    def test_a_robot_gone_quiet_without_going_offline_ends_its_day_at_its_last_report(self):
        w = self.w
        r = w.robot('T4')
        w.event(r, at(14), RobotEvent.Kind.ONLINE, by='state')
        w.state(r, at(14), w.version)
        w.state(r, at(15), w.version)
        robots = compute(w.floor, DAY)['fleet_robot_hours'][1]['robots']
        self.assertEqual(robots[str(r.pk)]['service_h'], 1.0)


class InterventionsTest(TestCase):

    def test_what_people_did_to_this_floors_missions_robots_and_fleet(self):
        w = World()
        today = timezone.now().astimezone(SYDNEY).date()
        person, _ = make_user()
        m = mission(w.floor, timezone.now())
        elsewhere = mission(w.other, timezone.now())
        audit.record(person, 'cancel', m, reason='not needed')
        audit.record(person, 'cancel', elsewhere)
        audit.record(person, 'create', m)                 # asking is not intervening
        audit.record(None, 'cancel', m)                   # the FMS itself, not a person
        stop = FleetCommand.objects.create(action='stop', scope='fleet', floor=None, at=timezone.now())
        audit.record(person, 'fleet_stop', stop)
        got = compute(w.floor, today)['operator_interventions']
        self.assertEqual(got, (2, {'fleetcommand fleet_stop': 1, 'mission cancel': 1}))


class MapAndTrafficTest(TestCase):

    def setUp(self):
        self.w = World()
        w = self.w
        robot = w.robot('T1')
        common = {'floor': w.floor, 'version': w.version, 'x_m': 1, 'y_m': 1, 'last_seen': at(10)}
        MapChange.objects.create(kind=MapChange.Kind.HAZARD, klass=MapChange.Class.HAZARD, first_seen=at(10), **common)
        MapChange.objects.create(kind=MapChange.Kind.OBSTACLE, klass=MapChange.Class.STATIC, first_seen=at(9),
                                 status=MapChange.Status.APPROVED, decided_at=at(11), **common)
        MapChange.objects.create(kind=MapChange.Kind.OBSTACLE, klass=MapChange.Class.STATIC, first_seen=at(9),
                                 status=MapChange.Status.PROPOSED, **common)
        for resource, waited in (('corridor c0', 10), ('corridor c0', 20), ('door d1', 3)):
            TrafficLock.objects.create(map_version=w.version, resource=resource, robot=robot, requested_at=at(10),
                                       granted_at=at(10, 1), released_at=at(10, 2), waited_s=waited)
        Deadlock.objects.create(map_version=w.version, detected_at=at(10), resolved_at=at(10, 0, 5), robots=['T1', 'T2'],
                                victim=robot, action=Deadlock.Action.BACK_OFF)

    def test_map_changes_and_traffic(self):
        v = values(self.w.floor)
        self.assertEqual((v['map_hazards_raised'], v['map_changes_approved']), (1, 1))
        self.assertEqual((v['traffic_lock_wait_s'], v['traffic_lock_wait_mean_s'], v['traffic_deadlocks_resolved']),
                         (33, 11, 1))
        hot = compute(self.w.floor, DAY)['traffic_lock_wait_s'][1]['hot_spots']
        self.assertEqual(hot[0], {'resource': 'corridor c0', 'waited_s': 30})

    def test_waiting_proposals_are_counted_only_as_the_day_ends(self):
        end = day_window(self.w.floor, DAY)[1]
        self.assertNotIn('map_proposals_open', values(self.w.floor))
        self.assertEqual(values(self.w.floor, now=end + timedelta(minutes=15))['map_proposals_open'], 1)

    def test_staleness_needs_a_current_map(self):
        end = day_window(self.w.floor, DAY)[1]
        self.assertNotIn('map_staleness_max', values(self.w.floor, now=end + timedelta(minutes=15)))
        MapCurrent.objects.create(floor=self.w.floor, version=self.w.version, since=at(1))
        got = values(self.w.floor, now=end + timedelta(minutes=15))
        self.assertNotIn('map_staleness_max', got)   # a map with no edges has no staleness


class StoreTest(TestCase):

    def test_a_day_is_replaced_and_a_snapshot_kept_when_an_old_day_is_recomputed(self):
        w = World()
        end = day_window(w.floor, DAY)[1]
        store(w.floor, DAY, now=end + timedelta(minutes=15))
        self.assertEqual(KpiDaily.objects.get(floor=w.floor, date=DAY, name='map_proposals_open').value, 0)
        MapChange.objects.create(floor=w.floor, version=w.version, kind=MapChange.Kind.OBSTACLE, x_m=1, y_m=1,
                                 first_seen=at(10), last_seen=at(10), status=MapChange.Status.PROPOSED)
        rows = store(w.floor, DAY, now=end + timedelta(days=5))
        self.assertEqual(len(rows), len({r.name for r in rows}))
        self.assertEqual(KpiDaily.objects.get(floor=w.floor, date=DAY, name='map_proposals_open').value, 0)
        self.assertEqual(KpiDaily.objects.get(floor=w.floor, date=DAY, name='map_hazards_raised').value, 0)
