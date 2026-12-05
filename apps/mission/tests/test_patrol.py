"""Patrols (FMS-MCH-05) on the moved_shelf floor with no missions: edges unobserved too long get a patrol by an
idle robot, which a real mission pre-empts."""
from django.test import TestCase, override_settings

from apps.map.tests.test_push import shelf_world
from apps.mission.models import Mission, Status
from apps.mission.tests.helpers import ask, at

LIMIT = 1200   # the longest an edge may go unobserved, for these tests; patrols from 900 s


def patrols():
    return Mission.objects.filter(kind=Mission.Kind.PATROL).order_by('pk')


@override_settings(FLEET_MAP_MAX_UNOBSERVED_S=LIMIT)
class PatrolTest(TestCase):

    def test_an_idle_robot_patrols_the_edges_gone_unobserved(self):
        h = shelf_world(robots=[{'serial': 'MS01', 'model': 'Sim tug 20 kWh', 'node': 'P1'},
                                {'serial': 'MS02', 'model': 'Sim tug 20 kWh', 'node': 'P4'}])
        h.run(850)
        self.assertFalse(patrols().exists(), 'nothing due yet')
        h.run(120, until=lambda h: patrols().exists())
        first = patrols().first()
        self.assertEqual((first.requested_via, first.priority), ('fms', 'low'))
        self.assertIn('unobserved', first.note)
        self.assertEqual(patrols().filter(status__in=(Status.ASSIGNED, Status.PATROLLING)).count(), 1,
                         'one robot patrols a floor at a time')
        h.run(1800, until=lambda h: not patrols().filter(status__in=(Status.ASSIGNED, Status.PATROLLING)).exists()
              and patrols().count() >= 2)
        self.assertEqual(patrols().first().status, Status.CLOSED)
        due = h.dispatcher.patrol.due(h.version, h.now)
        self.assertLess(len(due), h.version.edges.count(), 'patrols brought edges back into view')

    def test_a_waiting_mission_ends_a_patrol(self):
        h = shelf_world(robots=[{'serial': 'MS01', 'model': 'Sim tug 20 kWh', 'node': 'P1'}])
        h.run(1000, until=lambda h: patrols().filter(status=Status.PATROLLING).exists())
        patrol = patrols().get()
        trip = ask(h.stations, source='West 1', destination='East 1', now=at(h.now))
        h.missions.append(trip.pk)
        h.run(5)
        patrol.refresh_from_db()
        self.assertEqual(patrol.status, Status.CLOSED)
        self.assertIn('a mission is waiting', patrol.log.last().reason)
        h.run(600, until=lambda h: Mission.objects.get(pk=trip.pk).status == Status.CLOSED)
        self.assertEqual(Mission.objects.get(pk=trip.pk).status, Status.CLOSED)
