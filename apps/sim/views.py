"""Simulator API (rooted at /api/sim/): scenarios, the robot models they name, and runs of scenarios (FMS-DEV-05).
A scenario's floor is a floor of the Sites page (CONVENTIONS 160). Scenarios are at scenarios/ and robot models at
robot-models/,
each with the same calls: list and create, one, its draft (save, discard), publish, a version, download, and
check. Versions: apps.sim.models. A run may be of the draft or of any version.

Anyone signed in may read; starting and stopping runs needs site.simulations. A run is carried out by the
Celery worker (task sim.run). Only one live run at a time: it holds the shared clock. Every request to start
or stop a run is audited.

Speed: POST runs/<id>/speed/ {"speed": n} changes a live run's speed while it runs (the operator map), from
now on and without a jump in time; it needs FLEET_CLOCK 'shared' unless n is 1, as at the start. Audited.

Pause (test only): GET pause/ says whether everything is paused; POST pause/ {"paused": true|false} pauses or
resumes everything, time included (apps.core.clock). Only where FLEET_CLOCK is 'shared' (development and the
simulation environment), never on a site; elsewhere GET says it is not available and POST is refused. Not
audited, as it changes no record: it is logged."""
import logging

from django.conf import settings
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit, clock, fleetlog
from apps.core.permissions import HasCapability

from . import runner
from .models import SimRun, SimScenario
from .scenario import ScenarioError
from . import scenario_services
from .models import ScenarioVersion
from .serializers import (ScenarioVersionSerializer, SimRunRequestSerializer, SimRunSerializer,
                          SimScenarioDetailSerializer, SimScenarioSerializer)
from .sync import sync

PERMS = [IsAuthenticated, HasCapability('site', 'simulations')]


class KindPermissions:
    """Scenarios change with site.simulations; robot models, shared by real robots and scenarios
    (CONVENTIONS 159), with site.robot_models."""

    def get_permissions(self):
        kind = self.kwargs.get('kind', SimScenario.Kind.SCENARIO)
        resource = 'robot_models' if kind == SimScenario.Kind.ROBOT_MODEL else 'simulations'
        return [IsAuthenticated(), HasCapability('site', resource)()]

logger = logging.getLogger('fleet.sim')


class ScenarioListView(KindPermissions, APIView):
    permission_classes = PERMS

    def get(self, request, kind=SimScenario.Kind.SCENARIO):
        """{'scenarios': [...] of this kind, 'problems': {library file: why it cannot be used} of every kind}."""
        problems = sync()
        records = SimScenario.objects.filter(kind=kind).prefetch_related('versions')
        return Response({'scenarios': SimScenarioSerializer(records, many=True).data, 'problems': problems})

    def post(self, request, kind=SimScenario.Kind.SCENARIO):
        """A new one made on the site: {name, copy_from?: name, version?: number, yaml?: the draft to start from,
        floor?: a new scenario's floor, Site / Floor}."""
        source = None
        if request.data.get('copy_from'):
            source = scenario_services.find(kind, request.data['copy_from'])
            if source is None:
                return Response({'detail': f'There is no {scenario_services.LABELS[kind]} {request.data["copy_from"]}.'},
                                status=status.HTTP_400_BAD_REQUEST)
        try:
            text = request.data.get('yaml')
            scenario = scenario_services.create(request.user, (request.data.get('name') or '').strip(), source,
                                                request.data.get('version'), kind,
                                                text=None if text is None else str(text),
                                                floor=(request.data.get('floor') or '').strip() or None)
        except (scenario_services.ScenarioRefused, ScenarioVersion.DoesNotExist) as exc:
            return Response({'detail': str(exc) if str(exc) else 'There is no such version.'},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(SimScenarioDetailSerializer(scenario).data, status=status.HTTP_201_CREATED)


def _scenario(name, kind=SimScenario.Kind.SCENARIO):
    return SimScenario.objects.filter(kind=kind, name=name).prefetch_related('versions').first()


class ScenarioDetailView(KindPermissions, APIView):
    permission_classes = PERMS

    def get(self, request, name, kind=SimScenario.Kind.SCENARIO):
        scenario = _scenario(name, kind)
        if scenario is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(SimScenarioDetailSerializer(scenario).data)


class ScenarioDraftView(KindPermissions, APIView):
    """PUT {yaml, base?}: keeps the draft as typed (the page saves it each pause in typing), starting one if there
    is none. base: the draft_sha256 the page last had; 409 if someone else has saved since. DELETE {reason?}:
    discards the draft."""
    permission_classes = PERMS

    def put(self, request, name, kind=SimScenario.Kind.SCENARIO):
        scenario = _scenario(name, kind)
        if scenario is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        try:
            draft = scenario_services.save_draft(request.user, scenario, str(request.data.get('yaml', '')),
                                                 request.data.get('base') or None)
        except scenario_services.DraftConflict as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except scenario_services.ScenarioRefused as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'draft': draft.number, 'draft_sha256': draft.sha256, 'draft_updated_at': draft.updated_at})

    def delete(self, request, name, kind=SimScenario.Kind.SCENARIO):
        scenario = _scenario(name, kind)
        if scenario is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        try:
            scenario_services.discard_draft(request.user, scenario, str(request.data.get('reason', '')))
        except scenario_services.ScenarioRefused as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(SimScenarioDetailSerializer(_scenario(name, kind)).data)


class ScenarioPublishView(KindPermissions, APIView):
    """POST {yaml?, reason?}: publishes the draft (with yaml saved into it first, if given), if it has no problems
    (400 with them otherwise)."""
    permission_classes = PERMS

    def post(self, request, name, kind=SimScenario.Kind.SCENARIO):
        scenario = _scenario(name, kind)
        if scenario is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        try:
            text = request.data.get('yaml')
            version = scenario_services.publish(request.user, scenario, None if text is None else str(text),
                                                str(request.data.get('reason', '')))
        except scenario_services.ScenarioRefused as exc:
            return Response({'detail': str(exc), 'errors': exc.problems}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'version': ScenarioVersionSerializer(version).data,
                         'scenario': SimScenarioDetailSerializer(_scenario(name, kind)).data})


class ScenarioVersionView(KindPermissions, APIView):
    permission_classes = PERMS

    def get(self, request, name, number, kind=SimScenario.Kind.SCENARIO):
        version = ScenarioVersion.objects.filter(scenario__kind=kind, scenario__name=name, number=number).first()
        if version is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response({**ScenarioVersionSerializer(version).data, 'yaml': version.yaml})


class ScenarioDownloadView(KindPermissions, APIView):
    """The scenario as a file, to add to the library (scenarios/) through the repository. ?version=n for that
    version; otherwise the draft, or what is published."""
    permission_classes = PERMS

    def get(self, request, name, kind=SimScenario.Kind.SCENARIO):
        from django.http import HttpResponse
        scenario = _scenario(name, kind)
        if scenario is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        text = scenario_services.text_of(scenario)
        if request.query_params.get('version'):
            version = scenario.versions.filter(number=request.query_params['version']).first()
            if version is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            text = version.yaml
        response = HttpResponse(text, content_type='application/x-yaml; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{scenario.name}.yaml"'
        return response


class RobotModelChargeView(APIView):
    """POST {charge: {opportunistic_pct, must_pct, critical_pct, reserve_pct}, reason?}: the quick change of a robot
    model's charge levels, published as a version of its own (apps.sim.robot_models.set_charge_levels)."""
    permission_classes = [IsAuthenticated, HasCapability('site', 'robot_models')]

    def post(self, request, name):
        from .robot_models import set_charge_levels
        record = _scenario(name, SimScenario.Kind.ROBOT_MODEL)
        if record is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        try:
            version = set_charge_levels(request.user, record, request.data.get('charge') or {},
                                        str(request.data.get('reason', '')))
        except scenario_services.ScenarioRefused as exc:
            return Response({'detail': str(exc), 'errors': exc.problems}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'version': ScenarioVersionSerializer(version).data,
                         'scenario': SimScenarioDetailSerializer(_scenario(name, SimScenario.Kind.ROBOT_MODEL)).data})


class RobotModelsDownloadView(APIView):
    """Every robot model's latest published version as one YAML file, keyed by model: to read or keep. Each is
    still changed in its own document."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.http import HttpResponse
        sync()
        parts = ['# Every robot model of this FMS, as published: each is changed in its own document.\n']
        for record in SimScenario.objects.filter(kind=SimScenario.Kind.ROBOT_MODEL).exclude(yaml='').order_by('name'):
            body = ''.join(f'  {line}\n' if line.strip() else '\n' for line in record.yaml.splitlines())
            parts.append(f'{record.name}:\n{body}')
        response = HttpResponse('\n'.join(parts), content_type='application/x-yaml; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="robot_models.yaml"'
        return response


class ScenarioCheckView(APIView):
    """POST {yaml, name?}: what the editor shows as you type (problems with their lines, warnings, and what the
    text describes: a floor drawn, a scenario's workload). Changes nothing, so anyone signed in may ask."""
    permission_classes = [IsAuthenticated]

    def post(self, request, kind=SimScenario.Kind.SCENARIO):
        return Response(scenario_services.check(str(request.data.get('yaml', '')), request.data.get('name'), kind))


class SchemaView(APIView):
    """GET: {scenario, floor, robot_model} JSON schemas, for the editor's suggestions."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        sync()
        return Response(scenario_services.schemas())


class RunListView(APIView):
    permission_classes = PERMS

    def get(self, request):
        runner.close_orphans()   # a run whose process has gone is not shown running
        return Response(SimRunSerializer(SimRun.objects.select_related('scenario', 'requested_by')[:50], many=True).data)

    def post(self, request):
        serializer = SimRunRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        record = data['scenario']
        version = None
        asked = data.get('version')
        if asked:
            version = (scenario_services.draft_of(record) if asked == 'draft' else
                       record.versions.filter(number=asked).first() if asked.isdigit() else None)
            if version is None:
                return Response({'detail': f'{record.name} has no {"draft" if asked == "draft" else f"version {asked}"}.'},
                                status=status.HTTP_400_BAD_REQUEST)
        elif not record.runnable:
            return Response({'detail': f'{record.name} has nothing to run yet.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            scenario, world, parts = scenario_services.compose(record, version)
            version = version or (record.versions.filter(number=parts['scenario']['version']).first()
                                  if parts['scenario']['version'] else None)
            options = {k: data[k] for k in ('robots', 'rate') if data.get(k) is not None}
            if options:
                from .scenario import with_options, world_text
                scenario = with_options(scenario, options.get('robots'), options.get('rate'))
                world = world_text(scenario)
        except ScenarioError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if data['mode'] == SimRun.Mode.LIVE:
            from .setup import ownership_problems
            refused = ownership_problems(scenario)
            if refused:
                return Response({'detail': ' '.join(m for m, _ in refused)}, status=status.HTTP_400_BAD_REQUEST)
        speed = data.get('speed', scenario.speed)
        if data['mode'] == SimRun.Mode.LIVE:
            try:
                runner.check_speed(speed)
            except runner.RunError as exc:
                return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            runner.close_orphans()   # a run whose process has gone does not stand in the way
            going = SimRun.objects.select_related('scenario').filter(
                mode=SimRun.Mode.LIVE, status__in=[SimRun.Status.REQUESTED, SimRun.Status.RUNNING]).first()
            if going is not None:
                # running: which, so the page can offer to stop it.
                return Response({'detail': f'Run {going.pk} ({going.scenario.name}) is still going: only one live run '
                                           f'at a time.',
                                 'running': {'id': going.pk, 'scenario_name': going.scenario.name,
                                             'stopping': going.stop_requested}},
                                status=status.HTTP_409_CONFLICT)
        with transaction.atomic():
            run = SimRun.objects.create(scenario=record, scenario_sha256=parts['scenario']['sha256'] or record.sha256,
                                        scenario_version=version, world=world, parts=parts, options=options,
                                        on_draft=scenario_services.on_draft(parts),
                                        seed=data.get('seed', scenario.seed), speed=speed,
                                        duration_s=data.get('duration_s', scenario.duration_s), mode=data['mode'],
                                        requested_by=request.user)
            audit.record(request.user, 'create', run, None, audit.snapshot(run))
            transaction.on_commit(lambda: _start(run.pk))
        return Response(SimRunSerializer(run).data, status=status.HTTP_201_CREATED)

    def delete(self, request):
        """Clear all: removes every run that has ended, each audited as a delete. Runs still requested or running
        stay (stop them first). Answers how many went and how many stayed."""
        runner.close_orphans()
        deleted = 0
        with transaction.atomic():
            for run in SimRun.objects.select_for_update().select_related('scenario').exclude(
                    status__in=[SimRun.Status.REQUESTED, SimRun.Status.RUNNING]):
                audit.record(request.user, 'delete', run, {'scenario': run.scenario.name, 'mode': run.mode,
                                                           'seed': run.seed, 'status': run.status, 'result': run.result},
                             reason='clear all')
                run.delete()
                deleted += 1
            kept = SimRun.objects.filter(status__in=[SimRun.Status.REQUESTED, SimRun.Status.RUNNING]).count()
        return Response({'deleted': deleted, 'kept': kept})


def _start(run_id):
    from .tasks import run_simulation
    run_simulation.delay(run_id)


class LiveRunView(APIView):
    """GET: the live run going now, if any: {run: {id, scenario_name, status, stop_requested, speed,
    elapsed_s, duration_s (simulated seconds so far and in all), speed_changeable, location} or null}. Light,
    for the operator map's Stop simulation, speed and time (which stop it with runs/<id>/stop/ and change its
    speed with runs/<id>/speed/)."""
    permission_classes = PERMS

    def get(self, request):
        from .serializers import run_location
        runner.close_orphans()   # a run whose process has gone is not going
        run = SimRun.objects.select_related('scenario').filter(
            mode=SimRun.Mode.LIVE, status__in=[SimRun.Status.REQUESTED, SimRun.Status.RUNNING]).first()
        if run is None:
            return Response({'run': None})
        return Response({'run': {'id': run.pk, 'scenario_name': run.scenario.name, 'status': run.status,
                                 'stop_requested': run.stop_requested, 'speed': run.speed,
                                 'elapsed_s': _elapsed(run), 'duration_s': run.duration_s,
                                 # Faster or slower than real time needs the shared clock (runs/<id>/speed/).
                                 'speed_changeable': settings.FLEET_CLOCK == 'shared',
                                 'location': run_location(run)}})


def _elapsed(run):
    """How far a live run has got, in simulated seconds: by the clock it holds, or with the wall clock (real
    time only) since it started. None before it has."""
    if settings.FLEET_CLOCK == 'shared':
        from apps.robot.live import sync_client
        seconds = clock.run_elapsed(sync_client(), f'run {run.pk}')
        if seconds is not None:
            return min(seconds, run.duration_s)
    if run.status != SimRun.Status.RUNNING or not run.started_at:
        return None
    from django.utils import timezone
    return min(max(0.0, (timezone.now() - run.started_at).total_seconds()), run.duration_s)


class RunSpeedView(APIView):
    """POST {speed}: changes a live run's speed while it runs (see the module's docstring)."""
    permission_classes = PERMS

    def post(self, request, pk):
        try:
            speed = float(request.data.get('speed'))
        except (TypeError, ValueError):
            return Response({'speed': ['Give the speed as a number: times real time.']},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            runner.check_speed(speed)
        except runner.RunError as e:
            return Response({'speed': [str(e)]}, status=status.HTTP_400_BAD_REQUEST)
        runner.close_orphans()
        with transaction.atomic():
            run = SimRun.objects.select_for_update().filter(pk=pk).first()
            if run is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            if run.mode != SimRun.Mode.LIVE or run.status != SimRun.Status.RUNNING or run.stop_requested:
                return Response({'detail': 'Only a live run that is going can change speed.'},
                                status=status.HTTP_409_CONFLICT)
            if settings.FLEET_CLOCK == 'shared':
                from apps.robot.live import sync_client
                if not clock.set_speed(sync_client(), speed, f'run {run.pk}'):
                    return Response({'detail': "This run is not holding the simulator's clock (yet): try again "
                                               'in a moment.'}, status=status.HTTP_409_CONFLICT)
            before = run.speed
            run.speed = speed
            run.save(update_fields=['speed'])
            audit.record(request.user, 'set_speed', run, {'speed': before}, {'speed': speed})
        fleetlog.log(logger, logging.INFO, 'simulator speed changed', run=f'run {run.pk}', speed=speed,
                     by=request.user.email)
        return Response(SimRunSerializer(run).data)


class RunDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        run = SimRun.objects.select_related('scenario', 'requested_by').filter(pk=pk).first()
        if run is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(SimRunSerializer(run).data)

    def delete(self, request, pk):
        """Removes a run that has ended from the list. One still requested or running must be stopped first:
        its process would otherwise go on writing to a run that is gone."""
        runner.close_orphans()
        with transaction.atomic():
            run = SimRun.objects.select_for_update().select_related('scenario').filter(pk=pk).first()
            if run is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            if run.active:
                return Response({'detail': 'Stop this run before deleting it.'}, status=status.HTTP_409_CONFLICT)
            audit.record(request.user, 'delete', run, {'scenario': run.scenario.name, 'mode': run.mode,
                                                       'seed': run.seed, 'status': run.status, 'result': run.result})
            run.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class RunReportView(APIView):
    """A run's report with a row per path: trips, shortest, average and longest times, the time on an empty
    floor and the time lost to congestion (apps.sim.report)."""
    permission_classes = PERMS

    def get(self, request, pk):
        from . import report
        run = SimRun.objects.select_related('scenario').filter(pk=pk).first()
        if run is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(report.build(run))


class RunStopView(APIView):
    permission_classes = PERMS

    def post(self, request, pk):
        runner.close_orphans()   # a run whose process has gone is closed now, not left stopping
        with transaction.atomic():
            run = SimRun.objects.select_for_update().filter(pk=pk).first()
            if run is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            if not run.active:
                return Response({'detail': f'This run has already {run.status}.'}, status=status.HTTP_409_CONFLICT)
            run.stop_requested = True
            if run.status == SimRun.Status.REQUESTED:   # not started: it never will
                run.status = SimRun.Status.STOPPED
            run.save(update_fields=['stop_requested', 'status'])
            audit.record(request.user, 'stop', run, {'stop_requested': False}, {'stop_requested': True})
        return Response(SimRunSerializer(run).data)


def _pause_status():
    if not clock.pause_available():
        return {'available': False, 'paused': False, 'frozen_at': None}
    from apps.robot.live import sync_client
    state = clock.pause_state(sync_client())
    return {'available': True, 'paused': bool(state), 'frozen_at': state['frozen'] if state else None}


class PauseView(APIView):
    """Pauses everything, time included, for testing (see the module's docstring). Anyone signed in may ask
    whether it is paused (the operator screen shows it); pausing and resuming need site.simulations."""
    permission_classes = PERMS

    def get_permissions(self):
        return [IsAuthenticated()] if self.request.method == 'GET' else super().get_permissions()

    def get(self, request):
        return Response(_pause_status())

    def post(self, request):
        if not clock.pause_available():
            return Response({'detail': 'Pausing is for test environments only (FLEET_CLOCK=shared); it is not '
                                       'available here.'}, status=status.HTTP_409_CONFLICT)
        wanted = request.data.get('paused')
        if not isinstance(wanted, bool):
            return Response({'paused': ['Say true to pause or false to resume.']}, status=status.HTTP_400_BAD_REQUEST)
        from apps.robot.live import sync_client
        client = sync_client()
        if wanted:
            state = clock.pause(client)
            fleetlog.log(logger, logging.WARNING, 'everything paused for testing', by=request.user.email,
                         frozen_at=state['frozen'])
        else:
            seconds = clock.resume(client)
            fleetlog.log(logger, logging.WARNING, 'resumed after a test pause', by=request.user.email,
                         paused_s=round(seconds, 1))
        return Response(_pause_status())
