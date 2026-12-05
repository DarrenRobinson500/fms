"""Copying a layout between a real floor's map and a simulator floor (apps.sim.layouts): moved between the
two origins, every edge keeping its speed, stations keeping their kind, and neither side's records changed
by the other."""
from django.test import TestCase
from rest_framework.test import APITestCase

from apps.core.tests.helpers import ApiMixin, make_user
from apps.map import graph, graph_yaml, services
from apps.map.tests.helpers import graph_document, make_floor, pgm, ros_yaml, square
from apps.map.tests.test_versions import TempMediaMixin
from apps.sim import layouts
from apps.sim.models import SimScenario
from apps.sim.scenario import diagnose_part


def real_map(floor):
    """A draft whose grid's corner is at (-1, -0.5): node A at (1, 1) is 2 m in and 1.5 m up."""
    version = services.create_from_grid(None, floor, ros_yaml(origin=(-1.0, -0.5, 0.0)), pgm(), 'test')
    doc = graph_document(zones=[{'name': 'Theatre', 'kind': 'keep_out', 'polygon': square(2, 2, 4, 4), 'parameters': {}}])
    doc['nodes'][1]['kind'] = 'passing'
    services.import_graph(None, version, doc)
    return version


class LayoutTest(TempMediaMixin, TestCase):

    def setUp(self):
        self.floor, stations = make_floor()
        stations['Ward 3'].kind = 'dropoff'
        stations['Ward 3'].save()
        self.version = real_map(self.floor)

    def test_a_real_map_makes_a_simulator_floor(self):
        text = layouts.floor_from_map(self.version)
        spec, problems = diagnose_part('floor', text)
        self.assertEqual(problems, [])
        self.assertEqual((spec.name, spec.nodes['A'], spec.nodes['D']), ('Ground', (2.0, 1.5), (9.0, 5.5)))
        self.assertEqual([(s.name, s.node, s.kind) for s in spec.stations],
                         [('Pharmacy', 'A', 'pickup'), ('Ward 3', 'B', 'dropoff')])
        self.assertEqual(spec.passing, ['C'])
        self.assertEqual([o.get('max_speed') for *_, o in spec.edge_list()], [1, 1.2, 1], 'every speed written')
        self.assertEqual(spec.zones[0].polygon, [(3, 2.5), (5, 2.5), (5, 4.5), (3, 4.5)])
        self.assertIn('Walls are not copied', text)

    def test_and_back_onto_a_draft_where_it_was(self):
        spec, _ = diagnose_part('floor', layouts.floor_from_map(self.version))
        target = real_map(self.floor)
        services.import_graph(None, target, {'format': graph.FORMAT, 'nodes': [], 'edges': [], 'zones': []})
        found = graph_yaml.check(target, layouts.map_text_from_floor(spec, target, 'copy'))
        self.assertEqual(found['errors'], [])
        self.assertEqual(found['graph'], graph.export(self.version), 'the same graph, in the same place')

    def test_a_station_this_floor_does_not_have_is_a_problem_on_its_line(self):
        spec, _ = diagnose_part('floor', layouts.floor_from_map(self.version).replace('name: Ward 3', 'name: Ward 9'))
        text = layouts.map_text_from_floor(spec, self.version, 'copy')
        messages = [p['message'] for p in graph_yaml.check(self.version, text)['errors']]
        self.assertEqual(messages, ['Node B: there is no station "Ward 9" on this floor.'])


class LayoutApiTest(TempMediaMixin, ApiMixin, APITestCase):

    def setUp(self):
        self.floor, _ = make_floor()
        self.version = real_map(self.floor)
        _, self.admin = make_user(email='ad@fleet.test', functions=['SITE_ADMIN'])
        _, self.operator = make_user(email='op@fleet.test', functions=['OPERATOR'])

    def test_simulate_this_floor_makes_a_draft_simulator_floor(self):
        self.as_user(self.operator)
        url = f'/api/map/versions/{self.version.pk}/simulate/'
        self.assertEqual(self.post(url, {'name': 'ground_copy'}).status_code, 403)
        self.as_user(self.admin)
        res = self.post(url, {'name': 'ground_copy'})
        self.assertEqual(res.status_code, 201, res.data)
        record = SimScenario.objects.get(kind='floor', name='ground_copy')
        self.assertEqual((record.source, record.runnable, record.yaml), ('site', True, ''), 'a draft, to look at and publish')
        self.assertEqual(self.post(url, {'name': 'ground_copy'}).status_code, 400, 'the name is taken')

    def test_use_this_layout_gives_the_editor_text_and_changes_nothing(self):
        self.as_user(self.admin)
        res = self.client.get(f'/api/map/versions/{self.version.pk}/from-sim-floor/', {'floor': 'small_loop'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn('# From the simulator floor small_loop (Ground)', res.data['yaml'])
        self.assertIn('  CH: [9, 0.2]', res.data['yaml'], 'moved onto the grid: 10 - 1, 0.7 - 0.5')
        self.assertEqual(self.version.nodes.count(), 4, 'nothing saved')
        res = self.client.get(f'/api/map/versions/{self.version.pk}/from-sim-floor/', {'floor': 'nowhere'})
        self.assertEqual(res.status_code, 404)
