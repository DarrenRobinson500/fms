"""Simulated robots as guests on a floor the simulator did not make (CONVENTIONS 151): nothing there changes."""
import yaml
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.map.models import MapCurrent, MapVersion
from apps.mission.models import Mission, Status
from apps.robot.models import Robot, RobotModel
from apps.sim import guests
from apps.sim.layouts import floor_from_map
from apps.sim.scenario import FloorSpec, load
from apps.sim.setup import SetupRefused, prepare
from apps.site.models import Site, Station


@override_settings(FLEET_CLOCK='shared')
class GuestsTest(TestCase):
    def setUp(self):
        self.scenario, _ = load('smoke_two_robots')
        self.version, _ = prepare(self.scenario)
        # A copy of the published layout, as a scenario that joins a floor has.
        self.scenario = self.scenario.model_copy(update={
            'floor': FloorSpec.model_validate(yaml.safe_load(floor_from_map(self.version)))})
        # The same floor, as a real site's: not marked the simulator's, and a robot of its own on it.
        Robot.objects.all().delete()
        Site.objects.update(is_simulated=False)
        self.model = RobotModel.objects.create(name='Real tug', footprint_length_m=0.7, footprint_width_m=0.6,
                                               max_speed_mps=0.8, min_run_width_m=0.8)
        self.real = Robot.objects.create(manufacturer='amr', serial='R1', name='R1', model=self.model,
                                         current_map_version=self.version)
        x, y = self.scenario.floor.nodes['D']
        self.live = {'amr/R1': {'x': x, 'y': y}}

    def join(self, scenario=None):
        return guests.join(scenario or self.scenario, lambda keys: {k: self.live.get(k, {}) for k in keys})

    def test_the_floor_is_joined_as_it_is(self):
        stations = list(Station.objects.order_by('pk').values())
        versions = MapVersion.objects.count()
        version, robots = self.join()
        self.assertEqual(version.pk, self.version.pk)
        self.assertEqual(MapVersion.objects.count(), versions)
        self.assertEqual(MapCurrent.objects.get().version_id, self.version.pk)
        self.assertEqual(list(Station.objects.order_by('pk').values()), stations)
        self.assertFalse(Site.objects.get().is_simulated)
        self.assertEqual({r.current_map_version_id for r in robots.values()}, {self.version.pk})

    def test_leaving_takes_only_the_guests_off(self):
        since = timezone.now()
        version, robots = self.join()
        mission = Mission.objects.create(kind='transport', floor=version.floor, status=Status.QUEUED,
                                         destination=Station.objects.first(), requested_via=Mission.Via.SIMULATOR,
                                         requested_at=timezone.now())
        kept = Mission.objects.create(kind='transport', floor=version.floor, status=Status.QUEUED,
                                      destination=Station.objects.first(), requested_via=Mission.Via.API,
                                      requested_at=timezone.now())
        # One a guest still carries would never end; one the floor's own robot carries goes on.
        carried, going_on = (Mission.objects.create(
            kind='transport', floor=version.floor, status=Status.IN_TRANSIT, robot=robot,
            destination=Station.objects.first(), requested_via=Mission.Via.SIMULATOR, requested_at=timezone.now())
            for robot in (robots['SIM01'], self.real))
        self.assertEqual(guests.leave(version.floor, since), (1, [carried.pk]))
        for m in (mission, kept, carried, going_on, self.real):
            m.refresh_from_db()
        self.assertEqual((carried.status, going_on.status), (Status.CANCELLED, Status.IN_TRANSIT))
        self.assertIsNotNone(carried.ended_at)
        self.assertEqual((mission.status, kept.status), (Status.CANCELLED, Status.QUEUED))
        self.assertEqual(self.real.current_map_version_id, self.version.pk)
        self.assertFalse(Robot.objects.filter(manufacturer='fleetsim', current_map_version__isnull=False).exists())

    def test_refused_where_it_would_not_be_safe(self):
        def refused(text, scenario=None):
            with self.assertRaisesMessage(SetupRefused, text):
                self.join(scenario)
            self.assertFalse(Robot.objects.filter(manufacturer='fleetsim').exists())

        moved = {**self.scenario.floor.nodes, 'C': (2.0, 7.0)}
        refused('as published', self.scenario.model_copy(
            update={'floor': self.scenario.floor.model_copy(update={'nodes': moved})}))
        x, y = self.scenario.floor.nodes['A']
        self.live['amr/R1'] = {'x': x + 0.5, 'y': y}
        refused('would start at A')
        self.live = {}
        refused('has not said where it is')
        with override_settings(FLEET_CLOCK='wall'):
            refused('never on a site')
        self.real.model = RobotModel.objects.get(name=self.scenario.robot_models[0].name)
        self.real.save()
        refused('used by real robots')

    def test_the_simulators_own_site_is_not_joined(self):
        Site.objects.update(is_simulated=True)
        with self.assertRaisesMessage(SetupRefused, "simulator's own"):
            self.join()
