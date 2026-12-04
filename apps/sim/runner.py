"""Running a scenario: headless (the engine alone, as fast as the machine allows) or live (each virtual robot
an MQTT client of the real broker, talking VDA 5050 to the real bridge and fleetcore).

Live, the run paces itself to `speed` times real time and publishes its clock (apps/core/clock.py), so the
FMS's heartbeat and watchdog count simulated seconds too. A run faster than real time therefore needs
FLEET_CLOCK=shared; on a site it is 'wall', and a run there can only be real time.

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
LAG_WARN_S = 0.5


class RunError(RuntimeError):
    pass


def check_speed(speed):
    if speed <= 0 or speed > 50:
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
        stats['missions_skipped'] = len(scenario.mission_list(seed))   # nothing to ask without an FMS
    return stats


def workload_submitter(floor):
    """For live runs: asks the FMS for a scenario mission through intake, as an API client would (it runs
    on a worker thread, so it closes its connection each time)."""
    from datetime import datetime, timedelta, timezone as tz

    from django.db import connection

    from apps.mission.intake import Request, submit
    from apps.mission.models import Mission
    from apps.site.models import Station

    stations = {s.name: s for s in Station.objects.filter(floor=floor)}

    def submit_one(spec, now):
        when = datetime.fromtimestamp(now, tz.utc)
        try:
            mission = submit(None, Request(
                kind=spec.kind, source=stations.get(spec.source), destination=stations.get(spec.destination),
                priority=spec.priority, mass_kg=spec.mass_kg, handling=spec.handling,
                latest_delivery=when + timedelta(seconds=spec.window_s) if spec.window_s else None,
                window_hard=spec.window_hard, duration_s=spec.duration_s), via=Mission.Via.SIMULATOR, now=when)
            return mission.pk
        finally:
            connection.close()
    return submit_one


async def live(scenario, *, seed=None, speed=1.0, duration_s=None, map_id='sim', run_label='cli',
               should_stop=None, ready=None, submit_mission=None):
    """Runs the scenario's robots over MQTT for duration_s simulated seconds (or until should_stop() is true,
    asked about once a wall second). Returns the run's stats."""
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
    lag = {'max': 0.0}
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
                workload = scenario.mission_list(seed) if submit_mission else []
                await _pace(sim, clients, speed, wall0, end, should_stop, redis_client if shared else None, lag,
                            workload, submit_mission, submitted)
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
    wall = time.time() - wall0
    stats.update(wall_seconds=round(wall, 3), speed_achieved=round(sim.elapsed / wall, 2) if wall else None,
                 max_lag_s=round(lag['max'], 3),
                 # Robots still hearing the FMS's heartbeat at the end: all of them, if the FMS kept up.
                 heartbeat_ok=sum(r.heartbeat_ok(sim.now) for r in sim.robots.values()))
    if submit_mission:
        stats['missions'] = submitted
    fleetlog.log(logger, logging.INFO, 'simulator run ended', run=run_label, **{k: stats[k] for k in
                                                                               ('sim_seconds', 'speed_achieved')})
    return stats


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
                submitted=None):
    next_stop_check = next_keep = time.time()
    workload = list(workload)
    while sim.elapsed < end - 1e-9:
        while workload and workload[0].at <= sim.elapsed + 1e-9:
            submitted.append(await asyncio.to_thread(submit_mission, workload.pop(0), sim.now))
        target = wall0 + (sim.elapsed + DT) / speed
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
            await clients[serial].publish(str(topic_for(MANUFACTURER, serial, kind)),
                                          json.dumps(body, separators=(',', ':')), qos=0)
        now = time.time()
        if should_stop and now >= next_stop_check:
            next_stop_check = now + STOP_CHECK_EVERY_S
            if await asyncio.to_thread(should_stop):
                return
        if redis_client and now >= next_keep:
            next_keep = now + CLOCK_KEEP_EVERY_S
            await asyncio.to_thread(clock.keep, redis_client)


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
    return closed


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

    from . import scenario as scenarios
    from .models import SimRun
    from .setup import map_id, prepare

    try:
        scenario = scenarios.parse(run.scenario.yaml, run.scenario.name)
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
                                     submit_mission=workload_submitter(version.floor)))
        run.refresh_from_db(fields=['stop_requested'])
        run.status = SimRun.Status.STOPPED if run.stop_requested else SimRun.Status.FINISHED
        run.result = stats
    except Exception as exc:  # the run's record must say why it failed
        logger.exception('simulator run %s failed', run_id)
        run.status = SimRun.Status.FAILED
        run.result = {**run.result, 'failure': str(exc)}
    run.ended_at = timezone.now()
    run.save(update_fields=['status', 'result', 'ended_at'])
    return run
