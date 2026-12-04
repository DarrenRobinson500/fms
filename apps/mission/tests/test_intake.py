"""Mission intake (FMS-TRN-01): a valid request is queued with its tasks; every rejection reason is tested."""
from datetime import timedelta

from django.test import TestCase

from apps.core.models import AuditLog
from apps.mission.models import Mission, StatusLog, StatusLogChange
from apps.robot.models import Robot
from apps.site.models import Floor, Station

from .helpers import ask, world


class IntakeTest(TestCase):

    def setUp(self):
        self.sc, self.version, self.robots, self.stations = world()

    def reject(self, code, **request):
        mission = ask(self.stations, **request)
        self.assertEqual((mission.status, mission.rejection_code), ('rejected', code), mission.rejection)
        self.assertTrue(mission.rejection)
        self.assertEqual(list(mission.log.values_list('to_status', flat=True)), ['requested', 'rejected'])
        return mission

    def test_a_valid_request_is_queued_with_its_tasks(self):
        mission = ask(self.stations, priority='high', mass_kg=20)
        self.assertEqual(mission.status, 'queued')
        self.assertEqual(mission.floor, self.version.floor)
        self.assertEqual(mission.map_version, self.version)
        self.assertEqual(list(mission.log.values_list('to_status', flat=True)), ['requested', 'validated', 'queued'])
        self.assertEqual([(t.kind, t.status) for t in mission.tasks.all()],
                         [('navigate', 'pending'), ('load', 'pending'), ('navigate', 'pending'), ('unload', 'pending')])
        self.assertTrue(AuditLog.objects.filter(object_type='mission.mission', object_id=str(mission.pk)).exists())

    def test_kind_not_supported(self):
        self.reject('kind_not_supported', kind='uv_air')

    def test_station_unknown(self):
        self.reject('station_unknown', source=None)

    def test_station_inactive(self):
        Station.objects.filter(name='Pharmacy').update(is_active=False)
        self.stations['Pharmacy'].refresh_from_db()
        self.reject('station_inactive')

    def test_station_kind(self):
        self.reject('station_kind', destination='Park 1')

    def test_same_station(self):
        self.reject('same_station', destination='Pharmacy')

    def test_different_floors(self):
        upstairs = Floor.objects.create(site=self.version.floor.site, name='Level 1', level=1)
        ward = Station.objects.create(floor=upstairs, name='Ward 9', kind='dropoff', x_m=1, y_m=1)
        self.reject('different_floors', destination=ward)

    def test_not_on_map(self):
        annex = Station.objects.create(floor=self.version.floor, name='Annex', kind='dropoff', x_m=20, y_m=10)
        self.reject('not_on_map', destination=annex)

    def test_no_capable_robot(self):
        self.reject('no_capable_robot', mass_kg=150)              # the tugs carry 100 kg
        self.reject('no_capable_robot', handling='secure')        # none has a locked compartment
        self.reject('no_capable_robot', kind='uv_surface')        # no UV robot here
        Robot.objects.update(status=Robot.Status.MAINTENANCE)
        self.reject('no_capable_robot')                           # none in service

    def test_window_invalid(self):
        now = ask(self.stations).requested_at
        self.reject('window_invalid', earliest_pickup=now + timedelta(minutes=10), latest_delivery=now + timedelta(minutes=5))
        self.reject('window_invalid', latest_delivery=now - timedelta(minutes=1))

    def test_window_infeasible(self):
        now = ask(self.stations).requested_at
        self.reject('window_infeasible', latest_delivery=now + timedelta(seconds=20), window_hard=True)
        soft = ask(self.stations, latest_delivery=now + timedelta(seconds=20), window_hard=False)
        self.assertEqual(soft.status, 'queued', 'a soft window is accepted and scored for lateness')
        fine = ask(self.stations, latest_delivery=now + timedelta(hours=2), window_hard=True)
        self.assertEqual(fine.status, 'queued')

    def test_the_status_log_is_append_only(self):
        row = ask(self.stations).log.first()
        with self.assertRaises(StatusLogChange):
            row.save()
        with self.assertRaises(StatusLogChange):
            StatusLog.objects.all().delete()
        from django.db import connection, transaction
        with self.assertRaises(Exception), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('UPDATE mission_status_log SET reason = %s', ['changed'])


class RouteRejectionTest(TestCase):

    def test_unreachable(self):
        def narrow(floor):   # the lay-by to Theatres is 0.5 m wide: too narrow for a tug (0.9 m)
            floor['edges'] = [e.replace('1.2', '0.5') if 'BS7' in e else e for e in floor['edges']] \
                if isinstance(floor['edges'][0], str) else [
                [a, b, 0.5 if 'BS7' in (a, b) else w, *rest] for a, b, w, *rest in floor['edges']]
        _, _, _, stations = world(edit_floor=narrow)
        mission = ask(stations, destination='Theatres')
        self.assertEqual(mission.rejection_code, 'unreachable', mission.rejection)

    def test_uv_prohibited(self):
        def prohibit(floor):   # a UV-prohibited zone round Ward 1 (node BS4, at 18, 3.6)
            floor['zones'] = [{'name': 'Neonatal', 'kind': 'uv_prohibited',
                               'polygon': [[16, 3], [20, 3], [20, 4.5], [16, 4.5]]}]
        _, _, _, stations = world(uv=True, edit_floor=prohibit)
        mission = ask(stations, kind='uv_surface', source=None, destination='Ward 1', duration_s=60)
        self.assertEqual(mission.rejection_code, 'uv_prohibited', mission.rejection)
        allowed = ask(stations, kind='uv_surface', source=None, destination='Ward 2', duration_s=60)
        self.assertEqual(allowed.status, 'queued', allowed.rejection)
        self.assertEqual([t.kind for t in allowed.tasks.all()], ['navigate', 'irradiate'])
