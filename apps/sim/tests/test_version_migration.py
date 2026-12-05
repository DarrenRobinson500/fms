"""Migration 0007: versions so far stay published, a draft that differs from what is published becomes the next
draft version, and a published scenario keeps the world it would have run."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from apps.sim.scenario import library_part, load

BEFORE = [('sim', '0006_duration_minutes')]
AFTER = [('sim', '0009_versions_locked')]


class VersionMigrationTest(TransactionTestCase):

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def tearDown(self):
        self.migrate(executor_leaf())
        super().tearDown()

    def test_drafts_move_into_versions_and_published_scenarios_keep_their_world(self):
        old = self.migrate(BEFORE)
        SimScenario, ScenarioVersion = old.get_model('sim', 'SimScenario'), old.get_model('sim', 'ScenarioVersion')
        floor_text = library_part('floor', 'small_loop')
        floor = SimScenario.objects.create(kind='floor', name='ward_b', source='site', yaml=floor_text, sha256='f1',
                                           draft_yaml=floor_text + '# changed\n')
        ScenarioVersion.objects.create(scenario=floor, number=1, yaml=floor_text, sha256='f1')
        text = load('smoke_two_robots')[1].replace('floor: small_loop', 'floor: ward_b')
        scenario = SimScenario.objects.create(kind='scenario', name='mine', source='site', yaml=text, sha256='s1',
                                              draft_yaml=text)
        ScenarioVersion.objects.create(scenario=scenario, number=1, yaml=text, sha256='s1')
        SimScenario.objects.create(kind='scenario', name='never', source='site', draft_yaml=text)

        new = self.migrate(AFTER)
        Version = new.get_model('sim', 'ScenarioVersion')
        rows = {(v.scenario.name, v.number): v for v in Version.objects.select_related('scenario')}
        self.assertEqual({k: v.status for k, v in rows.items()},
                         {('ward_b', 1): 'published', ('ward_b', 2): 'draft', ('mine', 1): 'published',
                          ('never', 1): 'draft'}, 'mine\'s draft was what it published: no draft')
        self.assertIn('# changed', rows[('ward_b', 2)].yaml)
        published = rows[('mine', 1)]
        self.assertIn('name: Ground', published.world)
        self.assertEqual(published.parts['floor'], {'name': 'ward_b', 'version': 1, 'sha256': 'f1', 'draft': False})


def executor_leaf():
    executor = MigrationExecutor(connection)
    return executor.loader.graph.leaf_nodes()
