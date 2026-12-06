"""S11 acceptance, end to end: failover under 30 s, with robots stopping safely meanwhile (FMS-NFR-06).

The active fleetcore is a process of its own (`manage.py run_fleetcore`), the standby runs in the test, with the
real vdabridge, the real broker (Mosquitto from docker-compose.dev.yml) and ten virtual robots of
`hundred_missions` working through missions in real time. Mid-shift the active process fails, in one of two ways:

- killed: its database connection drops with it, so the lock is free at once;
- hung (suspended, as a frozen process or a machine that stops scheduling it): its connection stays open, so
  only the idle timeout on the lock's connection frees the lock (FLEET_LOCK_IDLE_TIMEOUT_S, 5 s). Then it is
  woken, and must stand down rather than act alongside the new active one (fencing, CONVENTIONS 110).

In both: the standby is active within 30 s; while no fleetcore runs, each robot that loses the heartbeat goes no
further than the next node (ICD: a gap over 3 s means stop); there are no collisions; and missions assigned before
the failure move on after the takeover, and new ones are assigned, so the new active instance carried on the old one's work.

Topics use their own interface name, so a development bridge on the same broker ignores them."""
import asyncio
import ctypes
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import TransactionTestCase, override_settings

from apps.bridge import bridge
from apps.fleetcore import service
from apps.mission.models import Status, StatusLog
from apps.robot.live import FLEETCORE, sync_client
from apps.robot.tests.helpers import RedisMixin
from apps.sim import runner
from apps.sim.scenario import load
from apps.sim.setup import map_id, prepare

INTERFACE = 'uagvfail'
FAIL_AT_S = 25          # wall seconds into the run
RUN_S = 80
TARGET_S = 30           # FMS-NFR-06
ROOT = Path(settings.BASE_DIR)


def suspend(pid, resume=False):
    """Freezes (or thaws) a process, as a hang would."""
    if sys.platform == 'win32':
        kernel32, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
        handle = kernel32.OpenProcess(0x0800, False, pid)   # PROCESS_SUSPEND_RESUME
        assert handle, f'cannot open process {pid}'
        try:
            (ntdll.NtResumeProcess if resume else ntdll.NtSuspendProcess)(handle)
        finally:
            kernel32.CloseHandle(handle)
    else:
        os.kill(pid, signal.SIGCONT if resume else signal.SIGSTOP)


def kill(pid):
    try:
        os.kill(pid, signal.SIGKILL if hasattr(signal, 'SIGKILL') else signal.SIGTERM)   # Windows: TerminateProcess
    except OSError:
        pass


def progress(failed, active):
    """(missions the old instance assigned that moved on after the takeover, missions the new one assigned)."""
    try:
        before = set(StatusLog.objects.filter(to_status=Status.ASSIGNED, at__lt=failed).values_list('mission', flat=True))
        after = StatusLog.objects.filter(at__gte=active)
        carried_on = set(after.filter(mission__in=before).exclude(to_status=Status.ASSIGNED).values_list('mission', flat=True))
        return len(carried_on), after.filter(to_status=Status.ASSIGNED).count()
    finally:
        connection.close()


class Watch:
    """Follows every robot through each simulator step: while it has lost the heartbeat, how many nodes it
    reaches (at most one, the next: then it stops)."""

    def __init__(self):
        self.lost_at = {}          # serial -> last_node_seq when it lost the heartbeat
        self.nodes_while_lost = {}  # serial -> most nodes reached while lost
        self.losses = 0

    def __call__(self, sim):
        for serial, robot in sim.robots.items():
            if robot.heartbeat_ok(sim.now) or robot.last_heartbeat is None:
                self.lost_at.pop(serial, None)
                continue
            if serial not in self.lost_at:
                self.lost_at[serial] = robot.last_node_seq
                self.losses += 1
            reached = (robot.last_node_seq - self.lost_at[serial]) // 2   # node sequence ids go up in twos
            self.nodes_while_lost[serial] = max(self.nodes_while_lost.get(serial, 0), reached)


@override_settings(VDA_INTERFACE=INTERFACE, FLEET_CLOCK='wall')
class FailoverLiveTest(RedisMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        self.redis_sync = sync_client()
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        self.processes = []

    def tearDown(self):
        for proc, pid in self.processes:
            kill(pid)   # suspended or not
            proc.kill()
            proc.wait(timeout=10)
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(None)
        self.redis_sync.close()
        super().tearDown()

    def start_active(self, log):
        env = {**os.environ, 'DB_NAME': settings.DATABASES['default']['NAME'], 'REDIS_URL': settings.REDIS_URL,
               'VDA_INTERFACE': INTERFACE, 'FLEET_CLOCK': 'wall', 'PYTHONUNBUFFERED': '1'}
        proc = subprocess.Popen([sys.executable, 'manage.py', 'run_fleetcore'], cwd=ROOT, env=env,
                                stdout=log, stderr=subprocess.STDOUT)
        # The instance is host:pid of the interpreter itself (on Windows a venv's python.exe is a launcher with
        # the real interpreter as its child), so the pid to fail is read from what the instance reports.
        deadline = time.time() + 30
        while time.time() < deadline:
            instance = self.redis_sync.hget(FLEETCORE, 'instance') or ''
            if instance and self.redis_sync.hget(FLEETCORE, 'active_since'):
                pid = int(instance.rsplit(':', 1)[1])
                self.processes.append((proc, pid))
                return instance, pid
            assert proc.poll() is None, 'the active fleetcore exited'
            time.sleep(0.2)
        raise AssertionError('the active fleetcore never took the lock')

    def failover(self, how):
        scenario, _ = load('hundred_missions')
        version, _ = prepare(scenario)
        submit = runner.workload_submitter(version.floor)   # reads stations: not in the event loop
        log_path = Path(tempfile.gettempdir()) / f'fms-failover-{how}.log'
        with open(log_path, 'w', encoding='utf-8') as log:
            old_instance, pid = self.start_active(log)
            result = asyncio.run(asyncio.wait_for(self.run_fleet(scenario, version, submit, how, pid), timeout=RUN_S + 60))
        result['old_instance'] = old_instance
        result['log'] = log_path.read_text(encoding='utf-8', errors='replace')
        return result

    async def run_fleet(self, scenario, version, submit, how, pid):
        stop = asyncio.Event()
        bridge_ready, standby_active = asyncio.Event(), asyncio.Event()
        times = {}

        def became_active():
            times['active'] = time.time()
            standby_active.set()
        tasks = [asyncio.create_task(bridge.run(stop, ready=bridge_ready)),
                 asyncio.create_task(service.run(stop, on_active=became_active))]
        watch = Watch()
        try:
            await asyncio.wait_for(bridge_ready.wait(), timeout=10)
            run = asyncio.create_task(runner.live(scenario, speed=1, duration_s=RUN_S, map_id=map_id(version),
                                                  run_label='failover', submit_mission=submit, watch=watch))
            await asyncio.sleep(FAIL_AT_S)
            self.assertFalse(standby_active.is_set(), 'the standby took over while the active one was fine')
            times['failed'] = time.time()
            if how == 'killed':
                kill(pid)
            else:
                suspend(pid)
            await asyncio.wait_for(standby_active.wait(), timeout=TARGET_S + 10)
            if how == 'hung':
                await asyncio.sleep(2)
                suspend(pid, resume=True)          # it wakes, and must stand down
                await asyncio.sleep(4)
                times['instance_after_wake'] = await asyncio.to_thread(self.redis_sync.hget, FLEETCORE, 'instance')
            stats = await run
            carried_on, assigned_after = await asyncio.to_thread(
                progress, *(datetime.fromtimestamp(times[k], timezone.utc) for k in ('failed', 'active')))
            new_instance = await asyncio.to_thread(self.redis_sync.hget, FLEETCORE, 'instance')
            return {'takeover_s': times['active'] - times['failed'], 'stats': stats, 'watch': watch,
                    'carried_on': carried_on, 'assigned_after': assigned_after, 'new_instance': new_instance,
                    'instance_after_wake': times.get('instance_after_wake')}
        finally:
            stop.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    def check(self, result):
        stats, watch = result['stats'], result['watch']
        self.assertLess(result['takeover_s'], TARGET_S, f"took over in {result['takeover_s']:.1f} s")
        self.assertNotEqual(result['new_instance'], result['old_instance'])
        self.assertEqual(stats['collisions'], 0, stats['collision_log'])
        too_far = {s: n for s, n in watch.nodes_while_lost.items() if n > 1}
        self.assertFalse(too_far, f'robots went past the next node without a heartbeat: {too_far}')
        self.assertGreater(result['carried_on'], 0, 'no mission the old instance assigned moved on after the takeover')
        self.assertGreater(result['assigned_after'], 0, 'the new instance assigned no mission')
        self.assertEqual(stats['heartbeat_ok'], stats['robots'], 'robots still without the heartbeat at the end')

    def test_the_active_fleetcore_killed(self):
        result = self.failover('killed')
        self.check(result)
        print(f"\n  killed: standby active {result['takeover_s']:.2f} s later; {result['watch'].losses} heartbeat "
              f"loss(es); {result['carried_on']} mission(s) carried on, {result['assigned_after']} assigned after; 0 collisions")

    @unittest.skipUnless(os.environ.get('FLEET_HANG_TEST') == '1',
                         'set FLEET_HANG_TEST=1: run on its own until its intermittent freeze is understood (CONVENTIONS 111)')
    def test_the_active_fleetcore_hung_then_woken(self):
        result = self.failover('hung')
        self.check(result)
        self.assertGreater(result['watch'].losses, 0, 'a 5 s gap should have stopped robots for want of a heartbeat')
        self.assertEqual(result['instance_after_wake'], result['new_instance'], 'the woken fleetcore acted again')
        self.assertRegex(result['log'], r'lost the fleetcore lock|another fleetcore has taken over')
        print(f"\n  hung: standby active {result['takeover_s']:.2f} s later; {result['watch'].losses} robot(s) "
              f"stopped for want of the heartbeat, none past the next node; {result['carried_on']} mission(s) "
              f"carried on, {result['assigned_after']} assigned after; the woken one stood down")
