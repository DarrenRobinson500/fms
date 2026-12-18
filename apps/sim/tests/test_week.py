"""S11 acceptance (FMS spec Gate A, FMS-NFR-01): 20 virtual robots on 4 floors for 7 consecutive simulated days.

One FMS (the real dispatcher, charging, map changes and traffic, in-process with the simulator: harness.py) runs
the four floors of `week_level0` to `week_level3` together: five small tugs and three chargers on each, about
500 transport missions a day across the site, a bumper fault, a lost link and a trolley left in an aisle on every
floor every day, and from the second day a shelf moved for good on level 1. robot_event is written as the bridge
writes it, as in a real week.

Checked at the end of every simulated day: no collision, no deadlock left unresolved, no robot below its critical
battery level (from the simulator's own energy), every mission asked more than an hour before finished, and the
process's memory not growing without bound. Checked at the end: every site day's KPIs on every floor worked out
from the FMS's records (S10), deliveries matching the robots' own drops, and the moved shelf proposed as a static
change for a person to decide on.

The normal suite runs the first half hour. The week is set FLEET_SOAK=1, and takes many hours (CONVENTIONS 113)."""
import ctypes
import os
import sys
import time
import unittest
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from django.test import TransactionTestCase, tag

from apps.map.models import MapChange
from apps.mission.models import Mission, Status, StatusLog
from apps.mission.tests.harness import FleetHarness
from apps.sim.scenario import load
from apps.telemetry.kpis import day_window, store
from apps.traffic.manager import UNRESOLVED_ALERT_S
from apps.traffic.models import Deadlock

SOAK = os.environ.get('FLEET_SOAK') == '1'
DAY_S = 86400
FINISHED = (Status.CLOSED, Status.FAILED, Status.CANCELLED, Status.REJECTED)


def rss_mb():
    """This process's resident memory."""
    if sys.platform == 'win32':
        class Counters(ctypes.Structure):
            _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong)] + [
                (name, ctypes.c_size_t) for name in ('PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage',
                                                     'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                                                     'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel32, psapi = ctypes.WinDLL('kernel32'), ctypes.WinDLL('psapi')
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p   # a 64-bit handle: as an int it is cut to 32 bits
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
        if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            raise OSError('GetProcessMemoryInfo failed')
        return counters.WorkingSetSize / 2 ** 20
    import resource
    with open('/proc/self/statm') as handle:   # Linux: resident pages
        return int(handle.read().split()[1]) * resource.getpagesize() / 2 ** 20


class WeekTest(TransactionTestCase):
    """Committing as it goes, as the FMS does: in one test transaction nothing a week of updates leaves behind
    could be cleaned away (autovacuum), and the dispatcher's read of the missions under way took 40 times longer six hours in."""

    def run_for(self, seconds, chunk_s):
        scenarios = [load(f'week_level{level}')[0] for level in range(4)]
        critical = {m.name: m.charge.critical_pct for m in scenarios[0].robot_models}['Sim small tug']
        h = FleetHarness(scenarios, record_events=True, keep_sent=False)
        self.assertEqual((len(h.sim.robots), len({v.floor_id for v in h.versions})), (20, 4))
        days, started = [], time.time()
        while h.sim.elapsed < seconds - 1e-9:
            h.run(min(chunk_s, seconds - h.sim.elapsed))
            days.append(self.check_day(h, critical, started))
        return h, days

    def check_day(self, h, critical, started):
        """What must hold at the end of each chunk of the run. Returns its figures."""
        sim = h.sim.stats()
        self.assertEqual(sim['collisions'], 0, sim['collision_log'])
        self.assertEqual(h.traffic.stats['unresolved_alerts'], 0, h.traffic.stats)
        cutoff = datetime.fromtimestamp(h.now - UNRESOLVED_ALERT_S, timezone.utc)
        self.assertFalse(Deadlock.objects.filter(detected_at__lt=cutoff, resolved_at__isnull=True).exists(),
                         'a deadlock left unresolved')
        lowest = min(h.lowest.values())
        self.assertGreaterEqual(lowest, critical, {s: round(p, 1) for s, p in h.lowest.items()})
        states = h.mission_states()
        asked_before = set(Mission.objects.filter(
            pk__in=h.missions, requested_at__lt=datetime.fromtimestamp(h.now - 3600, timezone.utc)).values_list('pk', flat=True))
        unfinished = {pk: states[pk] for pk in asked_before if states[pk] not in FINISHED}
        self.assertFalse(unfinished, f'missions asked over an hour ago and not finished: {unfinished}')
        counts = Counter(states.values())
        figures = {'sim_h': round(h.sim.elapsed / 3600, 1), 'wall_min': round((time.time() - started) / 60, 1),
                   'rss_mb': round(rss_mb()), 'asked': len(h.missions), 'closed': counts[Status.CLOSED],
                   'failed': counts[Status.FAILED] + counts[Status.CANCELLED], 'lowest_pct': round(lowest, 1),
                   'charges': Mission.objects.filter(kind=Mission.Kind.CHARGE, status=Status.CLOSED).count(),
                   'deadlocks': Deadlock.objects.count()}
        if SOAK:
            print(f'\n  week: {figures}', flush=True)
        return figures

    def check_kpis(self, h):
        """Each whole site day of the run, on each floor: the KPIs from the FMS's records, deliveries matching the
        robots' own drops (S10)."""
        truth = h.sim.truth()['robots']
        start = datetime.fromtimestamp(h.sim.t0, timezone.utc)
        end = datetime.fromtimestamp(h.now, timezone.utc)
        checked = []
        for version in h.versions:
            floor = version.floor
            serials = {s for s, robot in h.robots.items() if robot.current_map_version.floor_id == floor.pk}
            day = date(2026, 1, 1)
            while True:
                lo, hi = day_window(floor, day)
                if hi > end:
                    break
                if lo >= start:
                    values = {row.name: row.value for row in store(floor, day)}
                    drops = sum(1 for s in serials for at, _ in truth[s]['drops'] if lo.timestamp() <= at < hi.timestamp())
                    self.assertLessEqual(abs(values['transport_delivered'] - drops), 2,
                                         f'{floor.name} {day}: KPI {values["transport_delivered"]}, drops {drops}')
                    self.assertIsNotNone(values['fleet_availability_pct'])
                    checked.append((floor.name, day.isoformat(), values['transport_delivered'], drops,
                                    values['fleet_availability_pct'], values['fleet_utilisation_pct']))
                day += timedelta(days=1)
        return checked

    @tag('slow')   # a long simulated run: skipped by pre-push unless its code changed (.githooks/pre-push)
    def test_half_an_hour(self):
        h, days = self.run_for(1800, 900)
        self.assertGreaterEqual(days[-1]['closed'], 10, days)   # of about 17 asked across the four floors
        delivered = StatusLog.objects.filter(to_status=Status.DELIVERED, mission__floor__in=[v.floor for v in h.versions])
        self.assertEqual(set(delivered.values_list('mission__floor', flat=True)), {v.floor_id for v in h.versions},
                         'every floor delivered')

    @unittest.skipUnless(SOAK, 'the 7-day acceptance run: set FLEET_SOAK=1 (many hours)')
    def test_seven_days(self):
        h, days = self.run_for(7 * DAY_S, DAY_S)
        self.assertGreaterEqual(days[-1]['closed'], 0.95 * days[-1]['asked'], days)
        # Memory: what the run holds must not grow day on day (day 1 includes warming up).
        self.assertGreater(days[1]['rss_mb'], 0, 'memory was not measured')
        self.assertLess(days[-1]['rss_mb'], days[1]['rss_mb'] * 1.5 + 200, [d['rss_mb'] for d in days])
        kpis = self.check_kpis(h)
        self.assertEqual(len(kpis), 4 * 6, kpis)   # six whole site days on each floor
        level1 = h.versions[1].floor
        shelf = MapChange.objects.filter(floor=level1, status=MapChange.Status.PROPOSED, klass=MapChange.Class.STATIC)
        self.assertTrue(any(abs(c.x_m - 20) < 1.5 and abs(c.y_m - 20) < 1.5 for c in shelf),
                        list(MapChange.objects.filter(floor=level1).values('klass', 'status', 'x_m', 'y_m')))
        print(f'\n  week: {days[-1]}\n  KPIs (floor, day, delivered, drops, availability %, utilisation %):')
        for row in kpis:
            print(f'    {row}')
