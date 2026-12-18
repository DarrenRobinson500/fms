"""Running a scenario: headless (the engine alone, as fast as the machine allows) or live (each virtual robot
an MQTT client of the real broker, talking VDA 5050 to the real bridge and fleetcore).

Live, the run paces itself to `speed` times real time and publishes its clock (apps/core/clock.py), so the
FMS's heartbeat and watchdog count simulated seconds too. A run faster than real time therefore needs
FLEET_CLOCK=shared; on a site it is 'wall', and a run there can only be real time. While it runs it follows
the clock as published, so a test pause stops it and a change of speed (POST runs/<id>/speed/,
clock.set_speed) takes effect at once.

What the robots send in a live run depends on when the FMS's messages arrive, which the operating system
decides; so only headless runs repeat byte for byte. A run in step with the FMS (lockstep) comes with
missions in S5.
"""
import asyncio
import contextlib
import json
import logging
import time

from django.conf import settings
from django.utils import timezone

from apps.bridge.messages import topic_for
from apps.core import clock, fleetlog

from .engine import DT, MANUFACTURER, Simulation, run_headless

logger = logging.getLogger('fleet.sim')

STOP_CHECK_EVERY_S = 1.0
CLOCK_KEEP_EVERY_S = 5.0
PAUSE_CHECK_EVERY_S = 0.1   # a test pause (apps.core.clock) stops the robots within this, in wall time
LAG_WARN_S = 0.5


class RunError(RuntimeError):
    pass


def check_speed(speed):
    if not 0 < speed <= 50:   # also refuses NaN
        raise RunError('Speed must be more than 0 and at most 50 times real time.')
    if speed != 1 and settings.FLEET_CLOCK != 'shared':
        raise RunError('A live run faster or slower than real time needs FLEET_CLOCK=shared, so the FMS keeps '
                       'the simulator\'s time; this environment has FLEET_CLOCK=wall.')


def headless(scenario, seed=None, duration_s=None):
    started = time.perf_counter()
    sim = run_headless(scenario, seed, duration_s)
    wall = time.perf_counter() - started
    stats = sim.stats()
    stats.update(wall_seconds=round(wall, 3), speed_achieved=round(sim.elapsed / wall, 1) if wall else None,
                 max_lag_s=0.0)
    if scenario.missions:
        stats['missions_skipped'] = len(scenario.mission_list(seed, duration_s))   # nothing to ask without an FMS
    return stats


def workload_submitter(floor, run_id=None):
    """For live runs: asks the FMS for a scenario mission through intake, as an API client would (it runs
    on a worker thread, so it closes its connection each time)."""
    from datetime import datetime, timedelta, timezone as tz

    from django.db import connection

    from apps.mission.intake import Request, submit
    from apps.mission.models import Mission
    from apps.site.models import Station

    from .models import SimRun

    stations = {s.name: s for s in Station.objects.filter(floor=floor)}

    def submit_one(spec, now):
        when = datetime.fromtimestamp(now, tz.utc)
        try:
            mission = submit(None, Request(
                kind=spec.kind, source=stations.get(spec.source), destination=stations.get(spec.destination),
                priority=spec.priority, mass_kg=spec.mass_kg, handling=spec.handling,
                latest_delivery=when + timedelta(seconds=spec.window_s) if spec.window_s else None,
                window_hard=spec.window_hard, duration_s=spec.duration_s), via=Mission.Via.SIMULATOR, now=when)
            if run_id is not None:   # for the run's report
                SimRun.missions.through.objects.create(simrun_id=run_id, mission_id=mission.pk)
            return mission.pk
        finally:
            connection.close()
    return submit_one


async def live(scenario, *, seed=None, speed=1.0, duration_s=None, map_id='sim', run_label='cli',
               should_stop=None, ready=None, submit_mission=None, watch=None):
    """Runs the scenario's robots over MQTT for duration_s simulated seconds (or until should_stop() is true,
    asked about once a wall second). watch(sim), if given, is called after every step (for tests: it must be
    quick). Returns the run's stats."""
    import aiomqtt

    from apps.robot.live import sync_client

    check_speed(speed)
    end = scenario.duration_s if duration_s is None else duration_s
    redis_client = await asyncio.to_thread(sync_client)
    wall0 = time.time()
    from apps.map.signing import public_key_b64
    sim = Simulation(scenario, seed, map_id=map_id, t0=wall0, map_key=public_key_b64())
    shared = settings.FLEET_CLOCK == 'shared'
    if shared and not await asyncio.to_thread(clock.publish, redis_client, sim0=wall0, speed_=speed,
                                              run=run_label, wall0=wall0):
        other = await asyncio.to_thread(clock.holder, redis_client)
        raise RunError(f'Another simulator run ({other}) is using the shared clock; stop it first.')
    lag = {'max': 0.0, 'paused_s': 0.0}
    clients = {}
    submitted = []
    try:
        async with contextlib.AsyncExitStack() as stack:
            for serial in sim.robots:
                connection = str(topic_for(MANUFACTURER, serial, 'connection'))
                will = aiomqtt.Will(connection, json.dumps(_connection(serial, 'CONNECTIONBROKEN', sim)), qos=1,
                                    retain=True)
                client = aiomqtt.Client(settings.MQTT_HOST, settings.MQTT_PORT, identifier=f'fleetsim-{serial}',
                                        username=settings.MQTT_USERNAME or None,
                                        password=settings.MQTT_PASSWORD or None, will=will)
                await stack.enter_async_context(client)
                clients[serial] = client
                for kind in ('order', 'instantActions'):
                    await client.subscribe(str(topic_for(MANUFACTURER, serial, kind)), qos=0)
                await client.publish(connection, json.dumps(_connection(serial, 'ONLINE', sim)), qos=1, retain=True)
            tasks = [asyncio.create_task(_inbound(serial, client, sim)) for serial, client in clients.items()]
            if ready:
                ready.set()
            fleetlog.log(logger, logging.INFO, 'simulator run started', run=run_label, robots=len(clients),
                         speed=speed, seed=sim.seed)
            try:
                workload = scenario.mission_list(seed, end) if submit_mission else []
                await _pace(sim, clients, speed, wall0, end, should_stop, redis_client if shared else None, lag,
                            workload, submit_mission, submitted, watch)
            finally:
                for task in tasks:
                    task.cancel()
                for serial, client in clients.items():
                    with contextlib.suppress(aiomqtt.MqttError):
                        await client.publish(str(topic_for(MANUFACTURER, serial, 'connection')),
                                             json.dumps(_connection(serial, 'OFFLINE', sim)), qos=1, retain=True)
    finally:
        if shared:
            await asyncio.to_thread(clock.withdraw, redis_client)
        redis_client.close()
    stats = sim.stats()
    wall = time.time() - wall0 - lag['paused_s']
    stats.update(wall_seconds=round(wall, 3), speed_achieved=round(sim.elapsed / wall, 2) if wall else None,
                 max_lag_s=round(lag['max'], 3), paused_s=round(lag['paused_s'], 3),
                 # Robots still hearing the FMS's heartbeat at the end: all of them, if the FMS kept up.
                 heartbeat_ok=sum(r.heartbeat_ok(sim.now) for r in sim.robots.values()))
    if submit_mission:
        stats['missions'] = submitted
    fleetlog.log(logger, logging.INFO, 'simulator run ended', run=run_label, **{k: stats[k] for k in
                                                                               ('sim_seconds', 'speed_achieved')})
    return stats


def upload_scan(serial, body):
    """A simulated robot's grid at the end of a kept scan, as a robot uploads it (POST /api/map/scans/<scanId>/grid/,
    apps.map.scans.receive_grid), by the system rather than a robot's account. Never stops the run."""
    import base64

    from django.db import close_old_connections

    from apps.map import scans
    from apps.map.grid import GridError
    close_old_connections()
    try:
        scans.receive_grid(None, body['scanId'], body['yaml'], base64.b64decode(body['image_base64']))
        fleetlog.log(logger, logging.INFO, 'scan uploaded', robot=serial, scan=body['scanId'])
    except (scans.ScanError, GridError) as exc:
        fleetlog.log(logger, logging.WARNING, 'scan upload refused', robot=serial, scan=body['scanId'], why=str(exc))
    finally:
        close_old_connections()


def upload_picture(serial, body):
    """A simulated robot's camera picture, as a robot uploads it (POST /api/fleet/images/<imageId>/,
    apps.fleet.camera.receive), by the system rather than a robot's account. Never stops the run."""
    import base64

    from django.db import close_old_connections

    from apps.fleet import camera
    close_old_connections()
    try:
        camera.receive(None, body['imageId'], base64.b64decode(body['jpeg_base64']), (body.get('x'), body.get('y'), body.get('theta')))
    except camera.CameraError as exc:
        fleetlog.log(logger, logging.WARNING, 'camera picture refused', robot=serial, image=body['imageId'], why=str(exc))
    finally:
        close_old_connections()


def _connection(serial, state, sim):
    from datetime import datetime, timezone as tz

    from apps.bridge.vda5050 import vda_time
    return {'headerId': 0, 'timestamp': vda_time(datetime.fromtimestamp(sim.now, tz.utc)), 'version': '2.0.0',
            'manufacturer': MANUFACTURER, 'serialNumber': serial, 'connectionState': state}


async def _inbound(serial, client, sim):
    async for message in client.messages:
        kind = message.topic.value.rsplit('/', 1)[-1]
        try:
            body = json.loads(message.payload)
        except ValueError:
            continue   # a robot ignores what it cannot read
        sim.deliver(serial, kind, body)


async def _pace(sim, clients, speed, wall0, end, should_stop, redis_client, lag, workload=(), submit_mission=None,
                submitted=None, watch=None):
    next_stop_check = next_keep = next_pause_check = time.time()
    sim0 = sim.t0   # as published at the start: sim time = sim0 + speed * (wall - wall0)
    workload = list(workload)
    while sim.elapsed < end - 1e-9:
        if redis_client and time.time() >= next_pause_check:
            next_pause_check = time.time() + PAUSE_CHECK_EVERY_S
            if await asyncio.to_thread(clock.pause_state, redis_client):
                if await _paused(redis_client, should_stop, lag):
                    return
            # Follow the published clock: moved on by a pause, or re-anchored by a change of speed.
            published = await asyncio.to_thread(clock.run_clock, redis_client)
            if published:
                wall0, sim0, speed = published['wall0'], published['sim0'], published['speed']
        while workload and workload[0].at <= sim.elapsed + 1e-9:
            submitted.append(await asyncio.to_thread(submit_mission, workload.pop(0), sim.now))
        # Simulated time is sim0 + speed * (wall - wall0); the engine's is t0 + elapsed.
        target = wall0 + (sim.elapsed + DT - (sim0 - sim.t0)) / speed
        delay = target - time.time()
        if delay > 0:
            await asyncio.sleep(delay)
        else:
            behind = -delay
            if behind > lag['max']:
                lag['max'] = behind
                if behind > LAG_WARN_S:
                    fleetlog.log(logger, logging.WARNING, 'simulator is behind its clock', behind_s=round(behind, 3))
            await asyncio.sleep(0)
        for serial, kind, body in sim.step():
            if kind == 'scanUpload':   # a kept scan's grid: uploaded as a robot does it, not over MQTT
                await asyncio.to_thread(upload_scan, serial, body)
                continue
            if kind == 'imageUpload':   # a camera picture: uploaded as a robot does it (ICD Draft 6, Camera)
                await asyncio.to_thread(upload_picture, serial, body)
                continue
            await clients[serial].publish(str(topic_for(MANUFACTURER, serial, kind)),
                                          json.dumps(body, separators=(',', ':')), qos=0)
        if watch:
            watch(sim)
        now = time.time()
        if should_stop and now >= next_stop_check:
            next_stop_check = now + STOP_CHECK_EVERY_S
            if await asyncio.to_thread(should_stop):
                return
        if redis_client and now >= next_keep:
            next_keep = now + CLOCK_KEEP_EVERY_S
            await asyncio.to_thread(clock.keep, redis_client)


async def _paused(redis_client, should_stop, lag):
    """Waits out a test pause: the robots do nothing, but the run keeps its clock and can still be stopped.
    Returns True if the run is to stop."""
    started = time.time()
    fleetlog.log(logger, logging.INFO, 'simulator paused')
    next_stop_check = next_keep = started
    try:
        while await asyncio.to_thread(clock.pause_state, redis_client):
            now = time.time()
            if should_stop and now >= next_stop_check:
                next_stop_check = now + STOP_CHECK_EVERY_S
                if await asyncio.to_thread(should_stop):
                    return True
            if now >= next_keep:
                next_keep = now + CLOCK_KEEP_EVERY_S
                await asyncio.to_thread(clock.keep, redis_client)
            await asyncio.sleep(PAUSE_CHECK_EVERY_S)
    finally:
        lag['paused_s'] += time.time() - started
    fleetlog.log(logger, logging.INFO, 'simulator resumed', paused_s=round(time.time() - started, 1))
    return False


ALIVE_EVERY_S = 5.0
ALIVE_TTL_S = 20.0   # a run not marked alive for this long has lost the process running it


def alive_key(run_id):
    return f'fleet:sim:alive:{run_id}'


def is_alive(run_id):
    from apps.robot.live import sync_client
    return bool(sync_client().exists(alive_key(run_id)))


class _Alive:
    """Marks a run alive in Redis every few seconds from a thread of its own, for as long as the process
    running it lives. A worker restarted or killed mid-run stops marking it, so the run can be closed rather
    than shown running for ever (close_orphans)."""

    def __init__(self, run_id):
        import threading
        from apps.robot.live import sync_client
        self.key, self.client, self.done = alive_key(run_id), sync_client(), threading.Event()
        self.thread = threading.Thread(target=self._beat, daemon=True, name=f'sim-run-{run_id}-alive')

    def _beat(self):
        while True:
            try:
                self.client.set(self.key, '1', ex=int(ALIVE_TTL_S))
            except Exception:  # Redis away for a moment: the next beat tries again
                pass
            if self.done.wait(ALIVE_EVERY_S):
                return

    def __enter__(self):
        self.client.set(self.key, '1', ex=int(ALIVE_TTL_S))   # alive before the run starts, not a beat later
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        self.thread.join(timeout=5)
        try:
            self.client.delete(self.key)
        except Exception:
            pass


def close_orphans(now=None):
    """Closes runs shown running whose process has gone (a worker restarted mid-run, as the development worker
    does whenever Python code changes): stopped if a stop was asked for, else failed. Returns how many."""
    from .models import SimRun
    now = now or timezone.now()
    closed = 0
    for run in SimRun.objects.filter(status=SimRun.Status.RUNNING):
        started = run.started_at or run.requested_at
        if (now - started).total_seconds() < ALIVE_TTL_S or is_alive(run.pk):
            continue
        updated = SimRun.objects.filter(pk=run.pk, status=SimRun.Status.RUNNING).update(
            status=SimRun.Status.STOPPED if run.stop_requested else SimRun.Status.FAILED, ended_at=now,
            result={**(run.result or {}), 'failure': 'the process running it stopped before the run ended '
                                                     '(for example, the worker restarted)'})
        if updated:
            closed += 1
            logger.warning('simulator run %s closed: its process has gone', run.pk)
            cancel_leftovers(run)
    return closed


def cancel_leftovers(run):
    """Cancels the missions a live run asked for that no robot has started, once the run has ended (finished,
    stopped or failed). Left queued, they would wait for robots that have gone and then be handed to the next
    run on the floor. Missions under way are left to finish or fail as usual. Returns how many it cancelled."""
    from django.db import transaction

    from apps.core import audit
    from apps.mission.intake import transition
    from apps.mission.models import Mission, Status

    from .models import SimRun
    from .serializers import run_location

    where = run_location(run)
    if where is None or run.started_at is None:
        return 0
    floor = where['floor_id']
    missions = Mission.objects.filter(floor_id=floor, requested_via=Mission.Via.SIMULATOR, status=Status.QUEUED,
                                      requested_at__gte=run.started_at)
    # Not those of a later run on the same floor, already going.
    later = [r.started_at for r in SimRun.objects.filter(status=SimRun.Status.RUNNING, started_at__gt=run.started_at)
             .exclude(pk=run.pk).select_related('scenario')
             if (run_location(r) or {}).get('floor_id') == floor]
    if later:
        missions = missions.filter(requested_at__lt=min(later))
    reason = f'simulation ended: run {run.pk}'
    cancelled = 0
    for pk in list(missions.values_list('pk', flat=True)):
        with transaction.atomic():
            mission = Mission.objects.select_for_update().filter(pk=pk, status=Status.QUEUED).first()
            if mission is None:   # fleetcore gave it to a robot meanwhile
                continue
            before = audit.snapshot(mission)
            transition(mission, Status.CANCELLED, reason=reason)
            mission.ended_at = timezone.now()
            mission.save()
            audit.record(None, 'cancel', mission, before, audit.snapshot(mission), reason=reason)
            cancelled += 1
    if cancelled:
        logger.info('simulator run %s ended: cancelled %s mission(s) no robot had started', run.pk, cancelled)
    return cancelled


def execute(run_id):
    """Runs a SimRun to the end and records how it went. For the Celery task and run_sim."""
    from .models import SimRun

    run = SimRun.objects.select_related('scenario').get(pk=run_id)
    if run.status != SimRun.Status.REQUESTED:
        return run
    run.status, run.started_at = SimRun.Status.RUNNING, timezone.now()
    run.save(update_fields=['status', 'started_at'])
    with _Alive(run_id):
        return _execute(run, run_id)


def _execute(run, run_id):
    from apps.core.asyncrun import selector_policy

    from .models import SimRun
    from .scenario_services import run_scenario
    from .setup import map_id, prepare

    try:
        # The world stored when the run was asked for, even if the scenario or its floor or models have been
        # published again since.
        scenario = run_scenario(run)
        if run.mode == SimRun.Mode.HEADLESS:
            stats = headless(scenario, run.seed, run.duration_s)
        else:
            version, _robots = prepare(scenario)

            def should_stop():   # runs on a worker thread: close its connection each time
                from django.db import connection
                try:
                    return SimRun.objects.filter(pk=run_id, stop_requested=True).exists()
                finally:
                    connection.close()

            selector_policy()
            stats = asyncio.run(live(scenario, seed=run.seed, speed=run.speed, duration_s=run.duration_s,
                                     map_id=map_id(version), run_label=f'run {run_id}', should_stop=should_stop,
                                     submit_mission=workload_submitter(version.floor, run_id)))
        run.refresh_from_db(fields=['stop_requested'])
        run.status = SimRun.Status.STOPPED if run.stop_requested else SimRun.Status.FINISHED
        run.result = stats
    except Exception as exc:  # the run's record must say why it failed
        logger.exception('simulator run %s failed', run_id)
        run.status = SimRun.Status.FAILED
        run.result = {**run.result, 'failure': str(exc)}
    run.ended_at = timezone.now()
    run.save(update_fields=['status', 'result', 'ended_at'])
    if run.mode == SimRun.Mode.LIVE:
        try:
            cancel_leftovers(run)
        except Exception:  # the run's own record is saved; leftovers can be cancelled by hand
            logger.exception('simulator run %s: could not cancel the missions it left', run_id)
    return run
