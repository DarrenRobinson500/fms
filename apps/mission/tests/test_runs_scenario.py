"""Multi-destination runs in the loop (CONVENTIONS 116): the dispatcher, traffic and the simulator in one process
(harness.py), on `pharmacy_round`: three four-compartment tugs, the pharmacy sending to the wards every 30 s.

- Batched against one compartment each, the same hour: fewer kilometres per delivery and no slower deliveries.
- A run that loses a mission carries on with the rest: one cancelled before its pick, and a robot faulted with
  some of its run loaded and some not (those go back to the queue; the loaded stay with it)."""
from collections import Counter
from statistics import mean

from django.db import transaction
from django.test import TestCase

from apps.mission.models import LOADED_OR_LATER, Mission, Status
from apps.sim.scenario import load

from .harness import FleetHarness

HOUR = 3600


class Rollback(Exception):
    pass


def scenario_with(compartments):
    scenario, _ = load('pharmacy_round')
    if compartments == 4:
        return scenario
    models = [m.model_copy(update={'compartments': compartments}) for m in scenario.robot_models]
    return scenario.model_copy(update={'robot_models': models})


def run_hour(compartments):
    """The hour's figures, the records rolled back so the next run starts clean."""
    result = {}
    try:
        with transaction.atomic():
            h = FleetHarness(scenario_with(compartments))
            h.run(HOUR + 600)
            truth = h.sim.truth()['robots']
            missions = Mission.objects.filter(pk__in=h.missions)
            requested = {m.pk: m.requested_at.timestamp() for m in missions}
            drops = [(at, int(aid.split('-')[0][1:])) for r in truth.values() for at, aid in r['drops']]
            sim = h.sim.stats()
            result = {'delivered': len(drops), 'km': sum(r['distance_m'] for r in truth.values()) / 1000,
                      'delivery_s': mean(at - requested[pk] for at, pk in drops) if drops else None,
                      'closed': missions.filter(status=Status.CLOSED).count(), 'asked': missions.count(),
                      'runs': Counter(Counter(m.run for m in missions if m.run).values()),
                      'collisions': sim['collisions'], 'collision_log': sim['collision_log']}
            raise Rollback
    except Rollback:
        pass
    result['km_per_delivery'] = result['km'] / result['delivered']
    return result


class BatchingPaysTest(TestCase):

    def test_four_compartments_against_one(self):
        batched, single = run_hour(4), run_hour(1)
        print(f'\n  pharmacy_round, an hour: batched {_show(batched)}\n                          one each {_show(single)}')
        for r in (batched, single):
            self.assertEqual(r['collisions'], 0, r['collision_log'])
        self.assertTrue(batched['runs'] and max(batched['runs']) <= 4 and max(batched['runs']) >= 2, batched['runs'])
        self.assertFalse(single['runs'])
        self.assertLess(batched['km_per_delivery'], 0.8 * single['km_per_delivery'])
        self.assertLessEqual(batched['delivery_s'], single['delivery_s'])
        self.assertGreaterEqual(batched['closed'], single['closed'])


def _show(r):
    return (f"{r['closed']} of {r['asked']} closed, {r['km_per_delivery'] * 1000:.0f} m a delivery, "
            f"{r['delivery_s']:.0f} s from asking to drop; runs by size {dict(sorted(r['runs'].items()))}")


class RunLosesAMissionTest(TestCase):

    def setUp(self):
        self.h = FleetHarness(scenario_with(4))

    def first_run(self, loaded=None):
        """Runs until a robot has a run of two or more (with some loaded, if asked). Returns its missions."""
        found = {}

        def ready(h):
            groups = {}
            for m in Mission.objects.filter(pk__in=h.missions, status__in=[s for s in Status.values]).exclude(run=''):
                groups.setdefault(m.run, []).append(m)
            for run, ms in groups.items():
                active = [m for m in ms if m.status not in (Status.CLOSED, Status.CANCELLED, Status.FAILED)]
                if len(active) < 2:
                    continue
                n = sum(m.status in LOADED_OR_LATER for m in active)
                if loaded is None and n == 0 or loaded and n >= 1 and n < len(active):
                    found['run'] = active
                    return True
            return False
        self.assertTrue(self.h.run(1800, until=ready), 'no run of two or more came about')
        return found['run']

    def test_one_cancelled_before_its_pick_the_rest_go_on(self):
        run = self.first_run()
        gone, rest = run[0], run[1:]
        Mission.objects.filter(pk=gone.pk).update(cancel_requested=True)
        self.h.run(900)
        self.assertEqual(Mission.objects.get(pk=gone.pk).status, Status.CANCELLED)
        self.assertEqual({m.status for m in Mission.objects.filter(pk__in=[m.pk for m in rest])}, {Status.CLOSED})
        serial = gone.robot.serial
        dropped = {int(aid.split('-')[0][1:]) for _, aid in self.h.sim.truth()['robots'][serial]['drops']}
        self.assertNotIn(gone.pk, dropped)
        self.assertTrue({m.pk for m in rest} <= dropped)
        self.assertEqual(self.h.sim.stats()['collisions'], 0)

    def test_a_fault_with_part_of_the_run_loaded(self):
        run = self.first_run(loaded=True)
        robot = self.h.sim.robots[run[0].robot.serial]
        robot.inject('bumper', self.h.sim.now, 20, {})
        self.h.run(1200)
        after = {m.pk: m for m in Mission.objects.filter(pk__in=[m.pk for m in run])}
        loaded = [m for m in run if m.status in LOADED_OR_LATER]
        for m in loaded:   # stayed with its robot and was delivered by it
            self.assertEqual((after[m.pk].status, after[m.pk].robot_id), (Status.CLOSED, m.robot_id))
        for m in run:
            if m not in loaded:   # went back to the queue, then delivered by whichever robot
                self.assertTrue(after[m.pk].log.filter(to_status=Status.QUEUED, reason__contains='bumper').exists(),
                                list(after[m.pk].log.values_list('to_status', 'reason')))
                self.assertEqual(after[m.pk].status, Status.CLOSED)
        self.assertEqual(self.h.sim.stats()['collisions'], 0)
