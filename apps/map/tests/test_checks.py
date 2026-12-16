"""Graph checks (S2 acceptance: an unreachable station is flagged; connectivity and edge width against each
robot model, FMS-MAP-06)."""
from rest_framework.test import APITestCase

from apps.map import checks, services
from apps.robot.models import RobotModel
from apps.site.models import Station

from .helpers import graph_document, make_floor, pgm, ros_yaml, square
from .test_versions import TempMediaMixin


class ChecksTest(TempMediaMixin, APITestCase):

    def setUp(self):
        self.floor, self.stations = make_floor()

    def draft(self, document):
        version = services.create_from_grid(None, self.floor, ros_yaml(), pgm())
        services.import_graph(None, version, document)
        return version

    def codes(self, version, level=None):
        return [f['code'] for f in checks.run(version) if level is None or f['level'] == level]

    def finding(self, version, code):
        return next(f for f in checks.run(version) if f['code'] == code)

    def test_a_good_graph_has_no_errors_or_warnings(self):
        RobotModel.objects.create(name='Tug', footprint_length_m=1, footprint_width_m=0.6, max_speed_mps=1,
                                  min_run_width_m=0.9)
        self.assertEqual(self.codes(self.draft(graph_document())), [])

    def test_a_station_one_robot_model_cannot_reach_is_flagged_for_that_model_only(self):
        RobotModel.objects.create(name='Wide tug', footprint_length_m=1.2, footprint_width_m=0.8, max_speed_mps=1,
                                  min_run_width_m=1.0)
        RobotModel.objects.create(name='Small UV', footprint_length_m=0.6, footprint_width_m=0.5, max_speed_mps=1,
                                  min_run_width_m=0.6)
        version = self.draft(graph_document(narrow_to_ward=True))
        unreachable = [f for f in checks.run(version) if f['code'] == 'station_unreachable']
        self.assertEqual(len(unreachable), 1)
        self.assertEqual(unreachable[0]['level'], 'warning')
        self.assertEqual(unreachable[0]['refs'], {'robot_model': 'Wide tug', 'stations': ['Ward 3']})
        narrow = self.finding(version, 'edges_too_narrow')
        self.assertEqual((narrow['level'], narrow['refs']['edges']), ('info', ['D-B']))

    def test_a_one_way_dead_end_is_unreachable_and_not_connected(self):
        doc = graph_document()
        doc['edges'][2]['one_way'] = True  # D -> B only: robots reach the ward but cannot leave it
        RobotModel.objects.create(name='Tug', footprint_length_m=1, footprint_width_m=0.6, max_speed_mps=1,
                                  min_run_width_m=0.9)
        version = self.draft(doc)
        self.assertIn('not_connected', self.codes(version, 'warning'))
        self.assertEqual(self.finding(version, 'station_unreachable')['refs']['stations'], ['Ward 3'])

    def test_a_station_away_from_its_node_is_flagged(self):
        Station.objects.filter(name='Ward 3').update(x_m=8.4)
        version = self.draft(graph_document())
        self.assertNotIn('station_off_node', self.codes(version))
        Station.objects.filter(name='Ward 3').update(x_m=9.2)
        self.assertEqual(self.finding(version, 'station_off_node')['message'], 'Station Ward 3 is 1.2 m from its node B.')

    def test_a_station_without_a_node_is_flagged(self):
        Station.objects.create(floor=self.floor, name='Lab', kind='dropoff', x_m=3, y_m=5)
        Station.objects.create(floor=self.floor, name='Old dock', kind='dropoff', x_m=3, y_m=5, is_active=False)
        self.assertEqual(self.finding(self.draft(graph_document()), 'station_not_on_graph')['refs']['stations'], ['Lab'])

    def test_walls_and_the_grid_edge(self):
        doc = graph_document()
        doc['nodes'] += [{'key': 'W', 'x_m': 5.05, 'y_m': 2.0}, {'key': 'O', 'x_m': 12.0, 'y_m': 2.0}]
        doc['edges'] += [{'from': 'A', 'to': 'B', 'width_m': 1.2}, {'from': 'W', 'to': 'C', 'width_m': 1.2},
                         {'from': 'O', 'to': 'D', 'width_m': 1.2}]
        version = self.draft(doc)
        self.assertEqual(self.codes(version, 'error'), ['node_outside_grid'])
        warnings = checks.run(version)
        self.assertIn({'nodes': ['W']}, [f['refs'] for f in warnings if f['code'] == 'node_occupied'])
        crossing = sorted(e for f in warnings if f['code'] == 'edge_occupied' for e in f['refs']['edges'])
        self.assertEqual(crossing, ['A-B', 'W-C'])

    def test_a_keep_out_zone_with_route_in_it_is_flagged(self):
        zone = {'name': 'Theatre', 'kind': 'keep_out', 'polygon': square(3, 4.5, 4, 5.5), 'parameters': {}}
        f = self.finding(self.draft(graph_document(zones=[zone])), 'keep_out_crossed')
        self.assertEqual((f['level'], f['refs']['edges'], f['refs']['nodes']), ('warning', ['C-D'], []))

    def test_a_keep_out_zone_over_a_lane_but_not_the_centre_line_is_flagged(self):
        # C-D runs along y 5, 1.5 m wide: robots keep to lanes either side of the centre line.
        lane = {'name': 'Bay', 'kind': 'keep_out', 'polygon': square(3, 5.3, 4, 5.9), 'parameters': {}}
        f = self.finding(self.draft(graph_document(zones=[lane])), 'keep_out_crossed')
        self.assertEqual((f['level'], f['refs']['edges']), ('warning', ['C-D']))
        self.assertIn('0 edge(s), and 1 more edge(s) whose width it covers part of (C-D)', f['message'])
        clear = {'name': 'Store', 'kind': 'keep_out', 'polygon': square(3, 5.8, 4, 6.5), 'parameters': {}}
        self.assertNotIn('keep_out_crossed', self.codes(self.draft(graph_document(zones=[clear]))))

    def test_errors_stop_publishing(self):
        doc = graph_document()
        doc['nodes'].append({'key': 'Z', 'x_m': 1.0, 'y_m': 5.0})
        doc['edges'].append({'from': 'C', 'to': 'Z', 'width_m': 1})
        version = self.draft(doc)
        self.assertIn('zero_length_edge', self.codes(version, 'error'))
        with self.assertRaisesMessage(services.MapError, 'error'):
            services.publish(None, version, acknowledge_warnings=True)

    def test_without_robot_models_the_per_model_checks_are_said_to_be_skipped(self):
        self.assertEqual(self.codes(self.draft(graph_document())), ['no_robot_models'])
