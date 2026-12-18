"""The route graph as YAML (apps.map.graph_yaml): the Sites page's YAML editor. It reads back exactly what it
exports, puts each problem on its line, imports only a draft (audited), and is written as a simulator floor
writes its graph, so a layout can be copied between them."""
from django.test import TestCase
from rest_framework.test import APITestCase

from apps.core.models import AuditLog
from apps.core.tests.helpers import ApiMixin, make_user
from apps.map import graph, graph_yaml, services
from apps.map.models import MapVersion

from .helpers import graph_document, make_floor, pgm, ros_yaml, square
from .test_versions import TempMediaMixin as MediaMixin


def line(text, needle):
    return next(i for i, l in enumerate(text.splitlines(), 1) if needle in l)


def draft(floor, document=None):
    version = services.create_from_grid(None, floor, ros_yaml(), pgm(), 'test')
    services.import_graph(None, version, document or graph_document())
    return version


class RoundTripTest(MediaMixin, TestCase):

    def setUp(self):
        self.floor, _ = make_floor()

    def test_what_it_writes_reads_back_the_same(self):
        zones = [{'name': 'Theatre', 'kind': 'keep_out', 'polygon': square(2, 2, 4, 4), 'parameters': {}},
                 {'name': 'Slow', 'kind': 'slow', 'polygon': square(5, 2, 7, 4), 'parameters': {'max_speed_mps': 0.5}}]
        doc = graph_document(zones=zones)
        doc['nodes'][1]['kind'] = 'passing'
        doc['nodes'][2]['kind'] = 'door'
        doc['edges'][2]['one_way'] = True
        version = draft(self.floor, doc)
        text = graph_yaml.to_yaml(graph.export(version))
        self.assertIn('  - [C, D, 1.5, {max_speed: 1.2}]', text)
        self.assertIn('  - {name: Pharmacy, node: A}', text)
        self.assertIn('passing: [C]', text)
        found = graph_yaml.check(version, text)
        self.assertEqual(found['errors'], [])
        self.assertEqual(found['graph'], graph.export(version))

    def test_a_simulator_floor_s_graph_reads_the_same(self):
        """The graph part of scenarios/floors/small_loop.yaml, its stations made this floor's."""
        text = """nodes: {A: [2, 2], B: [8, 2], C: [2, 5], D: [8, 5]}
edges: [[A, B, 1.5], [A, C, 1.5], [C, D, 1.5, {max_speed: 0.8}], [D, B, 1.5]]
stations:
  - {name: Pharmacy, node: A, kind: pickup}
  - {name: Ward 3, node: D, kind: pickup}
"""
        found = graph_yaml.check(draft(self.floor), text)
        self.assertEqual(found['errors'], [])
        self.assertEqual([(n['key'], n['kind'], n['station']) for n in found['graph']['nodes']],
                         [('A', 'station', 'Pharmacy'), ('B', 'waypoint', None), ('C', 'waypoint', None),
                          ('D', 'station', 'Ward 3')])


class ProblemsTest(MediaMixin, TestCase):

    def setUp(self):
        self.floor, _ = make_floor()
        self.version = draft(self.floor)
        self.text = graph_yaml.to_yaml(graph.export(self.version))

    def problems(self, text):
        return [(p['message'], p['line']) for p in graph_yaml.check(self.version, text)['errors']]

    def test_each_problem_is_on_its_line(self):
        text = self.text.replace('[C, D, 1.5', '[C, Q, 1.5')
        self.assertEqual(self.problems(text), [('Edge C-Q: from and to must be node keys.', line(text, '[C, Q'))])
        text = self.text.replace('{name: Ward 3, node: B}', '{name: Ward 9, node: B}')
        self.assertEqual(self.problems(text), [('Node B: there is no station "Ward 9" on this floor.', line(text, 'Ward 9'))])
        text = self.text.replace('{name: Ward 3, node: B}', '{name: Ward 3, node: B, kind: dropoff}')
        self.assertEqual(self.problems(text), [('Ward 3 is a pickup station on this floor, not a dropoff.', line(text, 'Ward 3'))])
        text = self.text.replace('C: [1, 5]', 'C: [1]')
        self.assertIn(('Node C: give its place as [x, y] in metres.', line(text, 'C: [1]')), self.problems(text))
        text = self.text + 'walls: []\n'
        self.assertIn('walls is not part of a route graph', self.problems(text)[0][0])
        self.assertIn('Not valid YAML', self.problems('nodes: [unclosed')[0][0])

    def test_the_graph_is_drawn_even_with_problems(self):
        found = graph_yaml.check(self.version, self.text.replace('[C, D, 1.5', '[C, Q, 1.5'))
        self.assertEqual(len(found['graph']['nodes']), 4)
        self.assertEqual(len(found['graph']['edges']), 2, 'the edge to nowhere is left out')


class GraphYamlApiTest(MediaMixin, ApiMixin, APITestCase):

    def setUp(self):
        self.floor, _ = make_floor()
        self.version = draft(self.floor)
        _, self.editor = make_user(email='ed@fleet.test', functions=['SITE_ADMIN'])
        _, self.operator = make_user(email='op@fleet.test', functions=['OPERATOR'])
        self.url = f'/api/map/versions/{self.version.pk}/graph/yaml/'

    def test_edit_a_draft_as_yaml(self):
        self.as_user(self.editor)
        text = self.client.get(self.url).data['yaml']
        changed = text.replace('[A, C, 1.5]', '[A, C, 2]')
        res = self.post(self.url + 'check/', {'yaml': changed})
        self.assertEqual(res.data['errors'], [])
        res = self.client.put(self.url, {'yaml': changed, 'reason': 'wider'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self.version.edges.get(from_node__key='A', to_node__key='C').width_m, 2)
        self.assertTrue(AuditLog.objects.filter(action='import_graph', reason='wider').exists())
        res = self.client.put(self.url, {'yaml': changed.replace('[A, C, 2]', '[A, Q, 2]')}, format='json')
        self.assertEqual((res.status_code, res.data['errors'][0]['message']), (400, 'Edge A-Q: from and to must be node keys.'))
        self.assertEqual(self.version.edges.count(), 3, 'nothing changed')

    def test_a_published_version_is_not_changed_and_operators_only_look(self):
        self.as_user(self.operator)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.put(self.url, {'yaml': 'nodes: {}'}, format='json').status_code, 403)
        self.as_user(self.editor)
        services.publish(None, self.version, acknowledge_warnings=True, reason='x')
        res = self.client.put(self.url, {'yaml': self.client.get(self.url).data['yaml']}, format='json')
        self.assertEqual(res.status_code, 409)
        self.assertEqual(MapVersion.objects.get(pk=self.version.pk).nodes.count(), 4)
