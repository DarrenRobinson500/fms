"""A real floor's map as a scenario's world holds it (apps.sim.layouts) and as a run copies it (CONVENTIONS 160):
moved so its corner is (0, 0), every edge keeping its speed, stations keeping their kind, and the real floor never
changed."""
from django.test import TestCase
from apps.map import graph, services
from apps.map.tests.helpers import graph_document, make_floor, pgm, ros_yaml, square
from apps.map.tests.test_versions import TempMediaMixin
from apps.sim import layouts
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

    def test_a_run_copies_the_grid_cell_for_cell_with_its_corner_at_0_0(self):
        """CONVENTIONS 160: the run's map is the real one, moved so its corner is (0, 0) as the text has it."""
        from types import SimpleNamespace

        from apps.site.models import Floor, Site, Station
        from apps.sim.setup import _map
        spec, problems = diagnose_part('floor', layouts.floor_from_map(self.version) + f'map_version: {self.version.pk}\n')
        self.assertEqual(problems, [])
        own = Floor.objects.create(site=Site.objects.create(name='Sim copy', is_simulated=True), name='Ground', level=0)
        for st in spec.stations:   # as setup makes them first
            x, y = spec.nodes[st.node]
            Station.objects.create(floor=own, name=st.name, kind=st.kind, x_m=x, y_m=y)
        copied = _map(SimpleNamespace(floor=spec, robot_models=[SimpleNamespace(max_speed_mps=1.2)]), own)
        self.assertEqual((copied.status, copied.grid_sha256, copied.width_cells, copied.origin_x_m, copied.origin_y_m),
                         ('published', self.version.grid_sha256, self.version.width_cells, 0.0, 0.0))
        nodes = {n['key']: (n['x_m'], n['y_m']) for n in graph.export(copied)['nodes']}
        self.assertEqual((nodes['A'], nodes['D']), ((2.0, 1.5), (9.0, 5.5)), 'A was (1, 1) on a grid starting at (-1, -0.5)')
        self.assertEqual(graph.export(self.version)['nodes'][0]['x_m'], 1.0, 'the real map as it was')
