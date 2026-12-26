"""Dispatch, with the simulator in the loop (harness.py): missions go from intake through allocation and
orders to the robots and back through their state, as in fleetcore, but in one process and in step.

S5 acceptance: 100 transport missions on 10 virtual robots all complete."""
import collections

from django.test import TestCase, tag

from apps.fleet.models import Alert
from apps.map.models import MapChange, MapCurrent
from apps.mission import routing
from apps.mission.dispatcher import BLOCKED_REROUTE_S, QUEUE_LIMIT, REFUSALS_BEFORE_ALERT
from apps.mission.models import Mission, StatusLog
from apps.robot.models import Robot
from apps.site.models import Floor

from .harness import FleetHarness
from .helpers import ask, at, scenario, world

TRANSPORT_LIFECYCLE = ['requested', 'validated', 'queued', 'assigned', 'to_source', 'at_source', 'loaded',
                       'in_transit', 'at_destination', 'delivered', 'closed']


def all_ended(h):
    states = h.mission_states()
    return not h.workload and states and all(s in ('closed', 'rejected', 'failed', 'cancelled') for s in states.values())


class HundredMissionsTest(TestCase):

    @tag('slow')   # a long simulated run: left to the daily run (scripts/full_tests.sh)
    def test_one_hundred_transport_missions_on_ten_robots_all_complete(self):
        sc = scenario(missions=None)
        self.assertEqual(len(sc.robot_list()), 10)
        self.assertEqual(len(sc.mission_list()), 100)
        h = FleetHarness(sc)
        finished = h.run(3600, until=all_ended)
        states = collections.Counter(h.mission_states().values())
        self.assertTrue(finished, f'not finished after an hour: {states}')
        self.assertEqual(states, {'closed': 100})
        # Every mission went through the whole lifecycle, in order, and its tasks are all done.
        for mission in Mission.objects.filter(pk__in=h.missions).prefetch_related('log', 'tasks'):
            self.assertEqual([r.to_status for r in mission.log.all()], TRANSPORT_LIFECYCLE, mission.pk)
            self.assertEqual({t.status for t in mission.tasks.all()}, {'done'})
        # The work was shared out, and every robot is free at the end.
        used = collections.Counter(Mission.objects.filter(pk__in=h.missions).values_list('robot__serial', flat=True))
        self.assertGreaterEqual(len(used), 9, used)   # one may be kept free for emergencies (FMS-SCH-05)
        self.assertGreater(len(h.sent), 100)
        print(f'\n  100 missions on 10 robots in {h.sim.elapsed:.0f} simulated seconds; '
              f'missions per robot {sorted(used.values())}')

    def test_the_same_seed_gives_the_same_dispatch(self):
        def run():
            h = FleetHarness(scenario(robots=3, missions=[
                {'every_s': 4, 'until': 24, 'stations': ['Pharmacy', 'Kitchen', 'Ward 1', 'Ward 3']}]))
            h.run(400, until=all_ended)
            assignments = list(Mission.objects.filter(pk__in=h.missions).order_by('pk')
                               .values_list('robot__serial', 'status'))
            Mission.objects.filter(pk__in=h.missions).update(status='closed')
            return assignments, round(h.sim.elapsed), h.trace.hexdigest()
        self.assertEqual(run(), run())


class FaultTest(TestCase):

    def harness(self, robots=2, **kwargs):
        return FleetHarness(scenario(robots=robots, **kwargs))

    def problem(self, h, serial):
        """Why the dispatcher would give the robot no work now ('' if it would)."""
        current = {c.floor_id: c.version for c in MapCurrent.objects.select_related('version__floor__site')}
        return h.dispatcher._view(Robot.objects.get(serial=serial), h.live_view(), current, h.now).problem

    def assigned(self, h, mission):
        mission.refresh_from_db()
        return mission.robot.serial if mission.robot else None

    def test_a_robot_that_fails_before_loading_loses_the_mission_to_another(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(3)
        first = self.assigned(h, mission)
        self.assertIsNotNone(first)
        h.sim.robots[first].inject('bumper', h.now, 60)
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')
        self.assertNotEqual(mission.robot.serial, first)
        requeued = StatusLog.objects.get(mission=mission, to_status='queued', from_status__in=['assigned', 'to_source'])
        self.assertIn('fatal error: bumperContact', requeued.reason)

    def test_a_loaded_mission_stays_with_its_robot_through_a_fault(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'in_transit')
        robot = self.assigned(h, mission)
        h.sim.robots[robot].inject('bumper', h.now, 8)
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot.serial), ('closed', robot))
        self.assertFalse(StatusLog.objects.filter(mission=mission, to_status='queued').exclude(from_status='validated').exists())

    def take_over(self, h, mission, mode, when='to_source'):
        """Runs until the mission reaches when, then a person takes its robot over (the simulated robot drops its
        order as the ICD has it). Returns the robot's serial."""
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == when)
        serial = self.assigned(h, mission)
        h.sim.robots[serial].take_over(mode)
        return serial

    def test_manual_before_loading_keeps_the_mission_and_sends_it_again_when_back(self):
        # Darren, 14 December 2026 (ICD, Manual and service modes): someone moving a robot aside should not
        # lose the delivery.
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        serial = self.take_over(h, mission, 'MANUAL')
        h.run(5)
        dropped = Mission.objects.get(pk=mission.pk).order_id
        later = ask(h.stations, now=at(h.now))
        h.missions.append(later.pk)
        h.run(20)
        self.assertEqual(self.assigned(h, mission), serial, 'kept by its robot')
        self.assertNotEqual(self.assigned(h, later), serial, 'no new work while a person has it')
        self.assertEqual(self.problem(h, serial), 'in manual mode')
        self.assertEqual(Mission.objects.get(pk=mission.pk).status, 'to_source')
        h.sim.robots[serial].take_over('AUTOMATIC')
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot.serial), ('closed', serial))
        self.assertNotEqual(mission.order_id, dropped, 'sent again as a new order')
        self.assertFalse(StatusLog.objects.filter(mission=mission, to_status__in=['queued', 'failed'])
                         .exclude(from_status='validated').exists())
        self.assertFalse(Alert.objects.filter(key__startswith='manual:').exists(), 'back well within 10 minutes')

    def test_manual_on_the_way_to_park_is_parked_afresh_when_back(self):
        # GZ01, put in MANUAL on its way to park, was sent nothing after AUTOMATIC (WIP-0001 step 7).
        h = self.harness(robots=1)
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(400, until=all_ended)
        serial = next(iter(h.sim.robots))
        robot = h.sim.robots[serial]

        def parking(h):
            plan = next(iter(h.dispatcher.traffic.plans.values()), None)
            return plan is not None and plan.kind == 'park' and robot.order_active()
        h.run(60, until=parking)
        self.assertTrue(parking(h), 'on its way to park')
        first = next(iter(h.dispatcher.traffic.plans.values())).order_id
        robot.take_over('MANUAL')
        h.run(10)
        robot.take_over('AUTOMATIC')
        h.run(120, until=lambda h: robot.order_id not in (first, '') and not robot.order_active())
        self.assertNotEqual(robot.order_id, first, 'sent a new park order')
        self.assertFalse(robot.order_active(), 'and parked')
        self.assertTrue(robot.order_id.startswith('park-'))

    def test_manual_with_the_load_aboard_goes_straight_on_to_the_drop(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        serial = self.take_over(h, mission, 'MANUAL', when='in_transit')
        h.run(10)
        self.assertEqual(Mission.objects.get(pk=mission.pk).status, 'in_transit', 'its dropped drop is no failure')
        h.sim.robots[serial].take_over('AUTOMATIC')
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot.serial), ('closed', serial))
        self.assertEqual(StatusLog.objects.filter(mission=mission, to_status='loaded').count(), 1, 'picked once')

    def test_navigation_down_with_the_load_aboard_keeps_the_mission_and_goes_on_to_the_drop(self):
        # GZ01's Nav2 died on 24 December 2026; the robot drops its order (ICD, navigationDown; Darren, 26 December).
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'in_transit')
        serial = self.assigned(h, mission)
        dropped = Mission.objects.get(pk=mission.pk).order_id
        h.sim.robots[serial].inject('navigation_down', h.now, duration=30)
        h.run(10)
        self.assertEqual(self.problem(h, serial), 'fatal error: navigationDown')
        self.assertEqual(Mission.objects.get(pk=mission.pk).status, 'in_transit', 'its dropped drop is no failure')
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot.serial), ('closed', serial))
        self.assertNotEqual(mission.order_id, dropped, 'sent again as a new order')
        self.assertEqual(StatusLog.objects.filter(mission=mission, to_status='loaded').count(), 1, 'picked once')
        self.assertFalse(Alert.objects.filter(key__startswith='aboard:').exists())

    def test_navigation_down_before_loading_gives_the_mission_to_another_robot(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'to_source')
        serial = self.assigned(h, mission)
        h.sim.robots[serial].inject('navigation_down', h.now, duration=600)
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')
        self.assertNotEqual(mission.robot.serial, serial)

    def test_navigation_down_on_the_way_to_park_is_parked_afresh_when_back(self):
        h = self.harness(robots=1)
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(400, until=all_ended)
        robot = next(iter(h.sim.robots.values()))

        def parking(h):
            plan = next(iter(h.dispatcher.traffic.plans.values()), None)
            return plan is not None and plan.kind == 'park' and robot.order_active()
        h.run(60, until=parking)
        self.assertTrue(parking(h), 'on its way to park')
        first = next(iter(h.dispatcher.traffic.plans.values())).order_id
        robot.inject('navigation_down', h.now, duration=10)
        h.run(120, until=lambda h: robot.order_id not in (first, '') and not robot.order_active())
        self.assertNotEqual(robot.order_id, first, 'sent a new park order')
        self.assertTrue(robot.order_id.startswith('park-'))

    def test_manual_for_over_ten_minutes_raises_an_alert_that_clears_when_it_is_back(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        serial = self.take_over(h, mission, 'MANUAL')
        h.run(590)
        self.assertFalse(Alert.objects.filter(key__startswith='manual:').exists())
        h.run(20)
        alert = Alert.objects.get(key__startswith='manual:')
        self.assertEqual((alert.severity, alert.cleared_at, alert.mission_id), ('warning', None, mission.pk))
        self.assertIn('manual mode for over 10 minutes', alert.message)
        h.sim.robots[serial].take_over('AUTOMATIC')
        h.run(400, until=all_ended)
        alert.refresh_from_db()
        self.assertIsNotNone(alert.cleared_at)
        self.assertEqual(Mission.objects.get(pk=mission.pk).status, 'closed')

    def test_service_fails_the_mission_and_says_the_load_is_still_aboard(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        serial = self.take_over(h, mission, 'SERVICE', when='in_transit')
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed')
        self.assertIn('taken into service mode', mission.log.last().reason)
        aboard = Alert.objects.get(key__startswith=f'aboard:', mission=mission)
        self.assertEqual(aboard.severity, 'critical')
        self.assertTrue(Alert.objects.filter(key=f'mission:{mission.pk}').exists(), 'staff alerted')
        later = ask(h.stations, now=at(h.now))
        h.missions.append(later.pk)
        h.run(20)
        self.assertNotEqual(self.assigned(h, later), serial, 'no work in service mode')

    def test_service_before_loading_fails_the_mission_too(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        self.take_over(h, mission, 'SERVICE')
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed')
        self.assertFalse(Alert.objects.filter(key__startswith='aboard:').exists(), 'nothing aboard')

    def test_a_robot_reporting_stuck_for_two_minutes_raises_an_alert_cleared_when_it_moves_on(self):
        # GZ01 stood 12 minutes on mission 2938 with stuck and no alert (WIP-0001 step 7).
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'in_transit')
        serial = self.assigned(h, mission)
        robot = h.sim.robots[serial]
        plain = robot.state
        stuck = {'now': True}

        def state(now):
            body = plain(now)
            if stuck['now']:
                body['errors'] = body['errors'] + [{'errorType': 'stuck', 'errorLevel': 'WARNING', 'errorReferences': [],
                                                    'errorDescription': 'No progress for 30 s towards G01'}]
            return body
        robot.state = state
        moving = robot.step
        robot.step = lambda *args, **kwargs: None   # held where it is, as GZ01 was
        h.run(110)
        self.assertFalse(Alert.objects.filter(key__startswith='robot-stuck:').exists(), 'not before 2 minutes')
        h.run(20)
        alert = Alert.objects.get(key__startswith='robot-stuck:')
        self.assertEqual((alert.kind, alert.severity, alert.mission_id), ('fault', 'warning', mission.pk))
        self.assertIn(f'with mission {mission.pk} for over 2 minutes: No progress for 30 s towards G01', alert.message)
        stuck['now'] = False
        robot.step = moving
        h.run(5)
        alert.refresh_from_db()
        self.assertIsNotNone(alert.cleared_at)
        h.run(400, until=all_ended)
        self.assertEqual(Mission.objects.get(pk=mission.pk).status, 'closed')

    def test_a_robot_paused_at_its_button_keeps_its_mission_and_gets_no_new_work(self):
        # ICD Draft 3, Pause button: someone beside the robot paused it, so its work waits with it.
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(3)
        first = self.assigned(h, mission)
        robot = h.sim.robots[first]
        plain = robot.state
        pause = {'button': True}

        def state(now):
            body = plain(now)
            if pause['button']:
                body['information'] = body['information'] + [{'infoType': 'pause', 'infoLevel': 'INFO', 'infoReferences': [
                    {'referenceKey': 'fms', 'referenceValue': 'false'}, {'referenceKey': 'button', 'referenceValue': 'true'}]}]
            return body
        robot.state = state
        h.run(3)
        self.assertEqual(self.assigned(h, mission), first, 'not taken away from it')
        self.assertEqual(h.dispatcher._view(Robot.objects.get(serial=first), h.live_view(), {
            c.floor_id: c.version for c in MapCurrent.objects.select_related('version__floor__site')}, h.now).held,
            'paused at the robot')
        pause['button'] = False
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot.serial), ('closed', first))

    def test_maintenance_under_way_fails_the_mission(self):
        h = self.harness()
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'in_transit')
        Robot.objects.filter(missions=mission).update(status=Robot.Status.MAINTENANCE)
        h.run(3)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed')
        self.assertIn('taken out of service', mission.log.last().reason)

    def test_cancelling_a_mission_under_way_stops_its_robot(self):
        h = self.harness(robots=1)
        mission = ask(h.stations, source='Stores', destination='Ward 2', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(20)
        robot = h.sim.robots[self.assigned(h, mission)]
        self.assertTrue(robot.order_active())
        Mission.objects.filter(pk=mission.pk).update(cancel_requested=True)   # as the API does
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'cancelled')
        self.assertFalse(robot.order_active())
        self.assertEqual(robot.v, 0)
        cancels = [b for _, _, kind, b in h.sent if kind == 'instantActions'
                   and b['actions'][0]['actionType'] == 'cancelOrder']
        self.assertEqual(len(cancels), 1)

    def test_an_idle_robot_goes_to_park(self):
        h = self.harness(robots=1)
        mission = ask(h.stations, source='Pharmacy', destination='Ward 1', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(400, until=all_ended)
        robot = h.sim.robots[Mission.objects.get(pk=mission.pk).robot.serial]
        self.assertEqual(robot.last_node_id, 'BS4', 'it delivered to Ward 1')
        h.run(120)
        self.assertIn(robot.last_node_id, {f'TS{i}' for i in range(9)} | {'BS8'}, 'it parked')


class EmergencyReserveTest(TestCase):
    """FMS-SCH-05 keeps a robot free for emergencies in fleets of 8 or more. Robots switched off are not in
    service: found when the one Gazebo robot (WIP-0001 step 6) was kept back because the dev database holds
    dozens of active simulator robots that were offline."""

    def test_offline_robots_do_not_make_the_only_working_robot_a_reserve(self):
        h = FleetHarness(scenario(robots=1))
        only = next(iter(h.robots.values()))
        for i in range(8):
            Robot.objects.create(manufacturer='offline', serial=f'OFF{i}', name=f'Off {i}', model=only.model,
                                 is_virtual=True, current_map_version=h.version)
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot_id), ('closed', only.pk))


class QueueCapTest(TestCase):
    """The allocator sees at most QUEUE_LIMIT queued missions a floor. They were once the 200 oldest across all
    floors, so 200 missions no free robot could do (another floor's, or too heavy) starved every other mission:
    found 18 December in a copy of the dev database, free robots idle beside their own floor's work."""

    def backlog(self, h, n, **fields):
        """n queued missions older than anything asked later, with fields changed."""
        first = ask(h.stations, now=at(h.now - 3600))
        clones = []
        for i in range(n):
            m = Mission.objects.get(pk=first.pk)
            m.pk = None
            for name, value in fields.items():
                setattr(m, name, value)
            clones.append(m)
        Mission.objects.bulk_create(clones)
        Mission.objects.filter(pk=first.pk).update(**fields)

    def test_missions_no_free_robot_can_do_do_not_hide_one_it_can(self):
        h = FleetHarness(scenario(robots=1))
        self.backlog(h, QUEUE_LIMIT + 50, mass_kg=100000)
        mission = ask(h.stations, now=at(h.now))
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.robot_id, next(iter(h.robots.values())).pk)

    def test_another_floors_backlog_does_not_hide_this_floors_work(self):
        h = FleetHarness(scenario(robots=1))
        other = Floor.objects.create(site=h.version.floor.site, name='Other', level=h.version.floor.level + 1)
        self.backlog(h, QUEUE_LIMIT + 50, floor=other)
        mission = ask(h.stations, now=at(h.now))
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.robot_id, next(iter(h.robots.values())).pk)

    def test_an_emergency_behind_a_full_queue_is_seen(self):
        h = FleetHarness(scenario(robots=1))
        self.backlog(h, QUEUE_LIMIT + 50)
        mission = ask(h.stations, now=at(h.now), priority='emergency')
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.robot_id, next(iter(h.robots.values())).pk)


class StaleStateTest(TestCase):
    """The dispatcher acts only on live state it can trust (rule 2): found when a live run at 20x outpaced
    the bridge, and every new order was taken for refused and sent again."""

    def queued_count(self, mission):
        return StatusLog.objects.filter(mission=mission, to_status='queued').count()

    def test_a_robot_with_stale_live_state_is_not_given_work(self):
        h = FleetHarness(scenario(robots=1))
        h.run(2)
        h.bridge_behind = True
        h.run(6)   # past LIVE_STALE_S
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(30)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot), ('queued', None))
        h.bridge_behind = False
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')
        self.assertEqual(self.queued_count(mission), 1)

    def test_an_order_is_not_taken_for_refused_while_the_bridge_is_behind(self):
        h = FleetHarness(scenario(robots=1))
        h.run(2)
        mission = ask(h.stations, source='Stores', destination='Ward 2', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(1, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'assigned')
        h.bridge_behind = True   # the order is out; the robot's taking it is not seen
        h.run(40)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'assigned')
        orders_sent = [b for _, _, kind, b in h.sent if kind == 'order']
        self.assertEqual(len(orders_sent), 1, 'no second order to a robot already running the first')
        h.bridge_behind = False
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')
        self.assertEqual(self.queued_count(mission), 1)

    def test_an_order_the_robot_does_not_take_goes_back_to_the_queue(self):
        h = FleetHarness(scenario(robots=1))
        h.run(2)
        h.sim.robots['TUG01'].receive = lambda kind, body, now: None   # deaf to orders, still reporting
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(25)
        requeued = StatusLog.objects.filter(mission=mission, to_status='queued', from_status='assigned')
        self.assertTrue(requeued.exists())
        self.assertIn('did not take the order', requeued.first().reason)

    def test_a_robot_that_keeps_refusing_raises_an_alert_and_gets_no_more_work_until_it_is_acknowledged(self):
        # Found in WIP-0001 step 6: GZ01 lacked the drop action and was sent the same mission 22 times in 7 minutes.
        h = FleetHarness(scenario(robots=1))
        h.run(2)
        robot = h.sim.robots['TUG01']
        hears = robot.receive
        robot.receive = lambda kind, body, now: None   # deaf to orders, still reporting
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(120)
        orders_sent = [b for _, _, kind, b in h.sent if kind == 'order']
        self.assertEqual(len(orders_sent), REFUSALS_BEFORE_ALERT, 'no orders after the alert')
        alert = Alert.objects.get(kind=Alert.Kind.REFUSING, cleared_at__isnull=True)
        self.assertEqual(alert.robot.serial, 'TUG01')
        self.assertIn('no new work until this alert is acknowledged', alert.message)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot), ('queued', None))
        # Someone fixes the robot and acknowledges the alert: it gets the mission again and delivers it.
        robot.receive = hears
        Alert.objects.filter(pk=alert.pk).update(cleared_at=at(h.now))   # as acknowledging does
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')
        self.assertEqual(h.dispatcher.refusals, {}, 'its count starts again')

    def in_transit(self):
        h = FleetHarness(scenario(robots=1))
        h.run(2)
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        self.assertTrue(h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'in_transit'))
        h.run(3)
        return h, mission, h.sim.robots['TUG01']

    def test_a_refused_order_with_the_load_aboard_stays_with_its_robot(self):
        """Found in WIP-0001 step 7 (mission 2946): it went back to the queue as if nothing had been picked."""
        h, mission, robot = self.in_transit()
        deaf = []
        robot._order = lambda body, now: deaf.append(body['orderId'])   # refuses every order from here on
        h.dispatcher.positioned.add('fleetsim/TUG01')   # its order is cancelled and its work sent again
        h.run(40)
        mission.refresh_from_db()
        self.assertEqual((mission.status, mission.robot.serial), ('in_transit', 'TUG01'))
        self.assertFalse(mission.log.filter(to_status='queued', from_status='in_transit').exists())
        h.run(120)
        self.assertTrue(Alert.objects.filter(kind=Alert.Kind.REFUSING, cleared_at__isnull=True).exists())
        sent = len(set(deaf))
        self.assertLess(sent, REFUSALS_BEFORE_ALERT + 1)
        h.run(60)
        self.assertEqual(len(set(deaf)), sent, 'no more orders until the alert is acknowledged')
        del robot._order
        Alert.objects.filter(kind=Alert.Kind.REFUSING).update(cleared_at=at(h.now))
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')
        self.assertEqual(len(robot.truth['drops']), 1)

    def test_setting_a_position_cancels_the_order_and_sends_the_work_again(self):
        h, mission, robot = self.in_transit()
        before = Mission.objects.get(pk=mission.pk).order_id
        h.dispatcher.positioned.add('fleetsim/TUG01')
        self.assertTrue(h.run(30, until=lambda h: Mission.objects.get(pk=mission.pk).order_id != before))
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'in_transit', 'its load is aboard')
        self.assertTrue(any(a['actionType'] == 'cancelOrder' for _, _, k, b in h.sent if k == 'instantActions'
                            for a in b['actions']))
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')

    def test_an_order_stamped_ahead_of_the_clock_still_goes_back_to_the_queue(self):
        # A faster simulator run sent the order; its clock has gone and the FMS clock is back an hour.
        h = FleetHarness(scenario(robots=1))
        h.run(2)
        h.sim.robots['TUG01'].receive = lambda kind, body, now: None
        mission = ask(h.stations, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(5, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'assigned')
        self.assertEqual(Mission.objects.filter(pk=mission.pk, order_sent_at__isnull=False).update(
            order_sent_at=at(h.now + 3600)), 1)
        h.run(40)
        requeued = StatusLog.objects.filter(mission=mission, to_status='queued', from_status='assigned')
        self.assertTrue(requeued.exists())


class UvTest(TestCase):

    def test_a_uv_mission_irradiates_at_its_station(self):
        h = FleetHarness(scenario(robots=1, uv=True))
        mission = ask(h.stations, kind='uv_surface', source=None, destination='Ward 2', duration_s=60, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(600, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed', list(mission.log.values_list('to_status', 'reason')))
        self.assertEqual(mission.robot.serial, 'UV01', 'only the UV robot can')
        self.assertGreaterEqual(mission.irradiated_s, 58)
        self.assertEqual(list(mission.log.values_list('to_status', flat=True)),
                         ['requested', 'validated', 'queued', 'assigned', 'to_area', 'at_area', 'irradiating',
                          'completed', 'closed'])
        lamp = [b for _, _, k, b in h.sent if k == 'instantActions'
                and b['actions'][0]['actionType'] == 'startIrradiation']
        self.assertEqual(len(lamp), 1)

    def test_a_person_interrupts_the_irradiation(self):
        h = FleetHarness(scenario(robots=1, uv=True))
        mission = ask(h.stations, kind='uv_surface', source=None, destination='Ward 2', duration_s=120, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(600, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'irradiating')
        h.run(20)
        h.sim.robots['UV01'].inject('person', h.now, 5)
        h.run(10)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed')
        self.assertIn('interrupted after', mission.log.last().reason)
        self.assertFalse(h.sim.robots['UV01'].lamp_on)
        self.assertIn('a person is detected near the robot', mission.log.last().reason, "the robot's own words, for staff")

    def test_no_clean_that_would_end_at_the_robots_lamp_reserve(self):
        h = FleetHarness(scenario(robots=1, uv=True))
        robot = h.sim.robots['UV01']
        mission = ask(h.stations, kind='uv_surface', source=None, destination='Ward 2', duration_s=600, now=at(h.now))
        h.missions.append(mission.pk)
        robot.inject('battery', h.now, params={'pct': 28})   # 600 s of lamp takes about 7 %: it would end near 21 %
        h.run(20)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'queued', 'above the must-charge level, but the robot would cut it short')
        robot.inject('battery', h.now, params={'pct': 60})
        h.run(20)
        mission.refresh_from_db()
        self.assertNotEqual(mission.status, 'queued')

    def irradiating(self, duration_s):
        h = FleetHarness(scenario(robots=1, uv=True))
        mission = ask(h.stations, kind='uv_surface', source=None, destination='Ward 2', duration_s=duration_s,
                      now=at(h.now))
        h.missions.append(mission.pk)
        h.run(600, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'irradiating')
        h.run(10)
        return h, mission

    def test_a_lamp_not_on_within_10_s_fails_the_mission(self):
        h = FleetHarness(scenario(robots=1, uv=True))
        robot = h.sim.robots['UV01']
        robot._start_lamp = lambda aid, params, now: robot._action_state(aid, 'startIrradiation', 'RUNNING')   # but dark
        mission = ask(h.stations, kind='uv_surface', source=None, destination='Ward 2', duration_s=60, now=at(h.now))
        h.missions.append(mission.pk)
        h.run(600, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'irradiating')
        h.run(8)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'irradiating', 'it has 10 s')
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed')
        self.assertIn('did not turn its lamp on', mission.log.last().reason)
        self.assertEqual(mission.irradiated_s, 0)

    def test_a_fault_with_the_lamp_off_is_not_lamp_time(self):
        """Found with GZ02's e-stop (mission 2954): the FMS followed nothing while the robot was faulted, then
        counted the whole fault as lamp time, so a long enough one closed the mission as irradiated."""
        h, mission = self.irradiating(60)
        h.sim.robots['UV01'].inject('lamp_failure', h.now, 90)
        h.run(5)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed', 'at once, not when the fault clears')
        self.assertIn('interrupted after', mission.log.last().reason)
        self.assertLess(mission.irradiated_s, 14)

    def test_a_lost_link_is_not_lamp_time(self):
        h, mission = self.irradiating(60)
        h.sim.robots['UV01'].inject('comms_loss', h.now, 90)
        h.run(100)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed')
        self.assertLess(mission.irradiated_s, 17)


class RestartedRobotTest(TestCase):
    """A robot that restarts mid-order reports no last node. The FMS places it by position, as far off a node as
    an order's first node may be (1.0 m): found when GZ01 restarted 0.84 m short of a station and was left
    'not on the route graph' (WIP-0001 step 6)."""

    def view_at(self, offset):
        import time
        from datetime import datetime, timezone
        from apps.mission.dispatcher import Dispatcher
        from apps.robot.live import robot_key
        _, version, robots, _ = world(robots=1)
        robot = Robot.objects.select_related('model', 'current_map_version').get(pk=next(iter(robots.values())).pk)
        node = version.nodes.order_by('key').first()
        now = time.time()
        state = {'online': True, 'position_initialized': True, 'operating_mode': 'AUTOMATIC', 'errors': [],
                 'map_id': version.vda_map_id, 'last_node_id': '', 'x': node.x_m + offset, 'y': node.y_m,
                 'robot_time': datetime.fromtimestamp(now, timezone.utc).isoformat().replace('+00:00', 'Z')}
        key = robot_key(robot.manufacturer, robot.serial)
        return node.key, Dispatcher()._view(robot, {key: state}, {version.floor_id: version}, now)

    def test_a_robot_0_8_m_from_a_node_is_placed_there(self):
        key, view = self.view_at(0.8)
        self.assertEqual((view.problem, view.node), ('', key))

    def test_a_robot_further_than_an_order_could_start_is_not(self):
        _, view = self.view_at(1.6)
        self.assertEqual(view.problem, 'not on the route graph')


class FailedPickTest(TestCase):
    """A pick that fails (nobody loaded it, or the robot cannot do it) ends the mission, and the FMS cancels the
    robot's order so it does not drive on to the destination with nothing aboard: found when GZ01 reported pick
    unknownAction and carried on towards West 1 (WIP-0001 step 6)."""

    def test_the_order_is_cancelled_and_the_robot_goes_no_further(self):
        h = FleetHarness(scenario(robots=1))
        robot = next(iter(h.sim.robots.values()))
        report = robot._action_state

        def nobody_loads_it(action_id, kind, status):
            report(action_id, kind, 'FAILED' if kind == 'pick' and status == 'FINISHED' else status)
        robot._action_state = nobody_loads_it
        cancelled, cancel = [], h.traffic.cancel

        def spy(key, now, order_id=None):
            cancelled.append(order_id)
            return cancel(key, now, order_id)
        h.traffic.cancel = spy
        mission = ask(h.stations, source='Pharmacy', destination='Ward 1', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(400, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'failed')
        self.assertIn(mission.order_id, cancelled, 'the FMS cancelled its order')
        h.run(300)
        self.assertNotEqual(robot.last_node_id, 'BS4', 'it did not go on to Ward 1')
        self.assertNotIn(mission.order_id, {p.order_id for p in h.traffic.plans.values()}, 'traffic let it go')


class BlockedRerouteTest(TestCase):
    """A robot blocked on an edge for BLOCKED_REROUTE_S is sent another way if there is one, without waiting the
    ten minutes it takes the obstacle to be judged semi-static (Darren, 12 December 2026, WIP-0001 step 7: found
    when GZ01 stood in front of a box in Gazebo)."""

    def test_a_robot_blocked_for_a_minute_goes_round_and_delivers(self):
        h = FleetHarness(scenario(robots=1))
        mission = ask(h.stations, source='Stores', destination='Ward 2', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'in_transit')
        robot = next(iter(h.robots.values()))
        key = next(iter(h.dispatcher.traffic.plans))
        plan = h.dispatcher.traffic.plans[key]
        r = routing.routes(h.version, robot.model)
        end = plan.nodes[-1]
        # An edge ahead, past the next node, with a way round it to the destination.
        for i in range(plan.progress + 1, len(plan.nodes) - 2):
            a, b = plan.nodes[i], plan.nodes[i + 1]
            around = routing.routes(h.version, robot.model, frozenset({(*sorted((a, b)), 0.0)}))
            if around.path(a, end) is not None:
                break
        else:
            self.fail(f'no edge with a way round on {plan.nodes}')
        (ax, ay), (bx, by) = r.positions[a], r.positions[b]
        h.sim.world.obstacles['box'] = ((ax + bx) / 2, (ay + by) / 2, 0.3, None)
        started = h.now
        h.run(500, until=all_ended)
        mission.refresh_from_db()
        self.assertEqual(mission.status, 'closed')
        self.assertLess(h.now - started, 400, 'went round well before the ten minutes')
        self.assertIn(tuple(sorted((a, b))), h.dispatcher.avoid.get(robot.pk, {}))
        self.assertFalse(MapChange.objects.filter(klass='semi_static').exists(), 'not yet judged semi-static')
        self.assertGreaterEqual(h.now - started, BLOCKED_REROUTE_S)
        self.assertFalse(Alert.objects.filter(key__startswith='robot-blocked:').exists(), 'it went round: no alert')

    def test_with_no_way_round_an_alert_after_two_minutes_cleared_once_the_way_is_clear(self):
        # GZ01 stood in front of a person and nobody was told (Darren, 24 December 2026).
        h = FleetHarness(scenario(robots=1))
        mission = ask(h.stations, source='Stores', destination='Ward 2', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(300, until=lambda h: Mission.objects.get(pk=mission.pk).status == 'in_transit')
        plan = next(iter(h.dispatcher.traffic.plans.values()))
        robot = next(iter(h.robots.values()))
        r = routing.routes(h.version, robot.model)
        (ax, ay), (bx, by) = (r.positions[n] for n in plan.nodes[-2:])   # the last stretch: the only way in
        self.assertIsNone(routing.routes(h.version, robot.model, frozenset({(*sorted(plan.nodes[-2:]), 0.0)}))
                          .path(plan.nodes[-2], plan.nodes[-1]), 'the test needs a stretch with no way round')
        h.sim.world.obstacles['person'] = ((ax + bx) / 2, (ay + by) / 2, 0.3, None)
        sim = next(iter(h.sim.robots.values()))

        def blocked(h):
            return any(e['errorType'] == 'pathBlocked' for e in sim.state(h.now)['errors'])
        h.run(300, until=blocked)
        self.assertTrue(blocked(h))
        h.run(110)
        self.assertFalse(Alert.objects.filter(key__startswith='robot-blocked:').exists(), 'not before 2 minutes')
        h.run(20)
        alert = Alert.objects.get(key__startswith='robot-blocked:')
        self.assertEqual((alert.kind, alert.severity, alert.mission_id, alert.cleared_at), ('fault', 'warning', mission.pk, None))
        self.assertIn(f'has been blocked with mission {mission.pk} for over 2 minutes: ', alert.message)
        del h.sim.world.obstacles['person']
        h.run(400, until=all_ended)
        alert.refresh_from_db()
        self.assertIsNotNone(alert.cleared_at)
        self.assertEqual(Mission.objects.get(pk=mission.pk).status, 'closed')

    def test_an_alert_left_open_by_the_fleetcore_before_is_cleared_once_the_robot_is_not_blocked(self):
        h = FleetHarness(scenario(robots=1))
        robot = next(iter(h.robots.values()))
        key = f'robot-blocked:{robot.manufacturer}/{robot.serial}'
        alert = Alert.objects.create(key=key, kind='fault', severity='warning', message='blocked', robot=robot, raised_at=at(h.now))
        h.run(5)
        alert.refresh_from_db()
        self.assertIsNotNone(alert.cleared_at)


class CorridorTest(TestCase):
    """Every edge of an order carries a corridor (ICD, Corridors): the edge's width, measured from the line the
    robot is sent along, which on a wide path is kept left of the middle (WIP-0001 step 7)."""

    def test_order_edges_carry_their_corridor_and_it_reaches_the_robot(self):
        import json
        from apps.bridge.messages import encode
        h = FleetHarness(scenario(robots=1))
        mission = ask(h.stations, source='Stores', destination='Ward 2', now=at(h.now))
        h.missions.append(mission.pk)
        h.run(5, until=lambda h: any(kind == 'order' for _, _, kind, _ in h.sent))
        body = next(b for _, _, kind, b in h.sent if kind == 'order')
        tmap = next(iter(h.dispatcher.traffic.robots.values())).tmap
        self.assertTrue(body['edges'])
        for edge in body['edges']:
            c, width = edge['corridor'], tmap.edges[(edge['startNodeId'], edge['endNodeId'])]['width']
            self.assertAlmostEqual(c['leftWidth'] + c['rightWidth'], width, places=2)
            self.assertLessEqual(c['leftWidth'], c['rightWidth'])
            self.assertEqual(c['corridorRefPoint'], 'KINEMATICCENTER')
        _, payload = encode('order', 'fleetsim', 'TUG01', {**body, 'headerId': 1, 'timestamp': at(h.now)})
        self.assertEqual(json.loads(payload)['edges'][0]['corridor'], body['edges'][0]['corridor'])


class StoppedOnAnEdgeTest(TestCase):
    """ICD, Stopped between nodes: a robot left on an edge with no order that cannot drive back to its last node
    reports pathBlocked with the edge, and is sent orders starting at the far end (WIP-0001 step 7)."""

    def view(self, avoid=False):
        import time
        from datetime import datetime, timezone
        from apps.mission.dispatcher import Dispatcher
        from apps.robot.live import robot_key
        _, version, robots, _ = world(robots=1)
        robot = Robot.objects.select_related('model', 'current_map_version').get(pk=next(iter(robots.values())).pk)
        edge = version.edges.select_related('from_node', 'to_node').order_by('pk').first()
        a, b = edge.from_node, edge.to_node
        now = time.time()
        state = {'online': True, 'position_initialized': True, 'operating_mode': 'AUTOMATIC', 'map_id': version.vda_map_id,
                 'last_node_id': a.key, 'x': (a.x_m + b.x_m) / 2, 'y': (a.y_m + b.y_m) / 2, 'nodes_left': 0,
                 'driving': False, 'errors': [{'type': 'pathBlocked', 'level': 'WARNING', 'description': 'way back blocked',
                                               'references': {'edgeId': f'{a.key}-{b.key}'}}],
                 'robot_time': datetime.fromtimestamp(now, timezone.utc).isoformat().replace('+00:00', 'Z')}
        dispatcher = Dispatcher()
        if avoid:
            dispatcher.avoid[robot.pk] = {tuple(sorted((a.key, b.key))): now + 600}
        key = robot_key(robot.manufacturer, robot.serial)
        return a.key, b.key, dispatcher._view(robot, {key: state}, {version.floor_id: version}, now)

    def test_its_orders_start_at_the_far_end(self):
        _, far, view = self.view()
        self.assertEqual((view.problem, view.node), ('', far))

    def test_not_past_what_it_was_sent_round(self):
        last, _, view = self.view(avoid=True)
        self.assertEqual(view.node, last)
