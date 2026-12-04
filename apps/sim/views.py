"""Simulator API (rooted at /api/sim/): the scenarios in scenarios/, and runs of them (FMS-DEV-05).

Anyone signed in may read; starting and stopping runs needs site.simulations. A run is carried out by the
Celery worker (task sim.run). Only one live run at a time: it holds the shared clock. Every request to start
or stop a run is audited."""
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability

from . import runner
from .models import SimRun, SimScenario
from .scenario import ScenarioError, parse
from .serializers import SimRunRequestSerializer, SimRunSerializer, SimScenarioSerializer
from .sync import sync

PERMS = [IsAuthenticated, HasCapability('site', 'simulations')]


class ScenarioListView(APIView):
    permission_classes = PERMS

    def get(self, request):
        problems = sync()
        data = SimScenarioSerializer(SimScenario.objects.all(), many=True).data
        return Response({'scenarios': data, 'problems': problems})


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
        try:
            scenario = parse(record.yaml, record.name)
        except ScenarioError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        speed = data.get('speed', scenario.speed)
        if data['mode'] == SimRun.Mode.LIVE:
            try:
                runner.check_speed(speed)
            except runner.RunError as exc:
                return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            if SimRun.objects.filter(mode=SimRun.Mode.LIVE, status__in=[SimRun.Status.REQUESTED,
                                                                        SimRun.Status.RUNNING]).exists():
                return Response({'detail': 'A live run is already going; stop it first.'},
                                status=status.HTTP_409_CONFLICT)
        with transaction.atomic():
            run = SimRun.objects.create(scenario=record, scenario_sha256=record.sha256,
                                        seed=data.get('seed', scenario.seed), speed=speed,
                                        duration_s=data.get('duration_s', scenario.duration_s), mode=data['mode'],
                                        requested_by=request.user)
            audit.record(request.user, 'create', run, None, audit.snapshot(run))
            transaction.on_commit(lambda: _start(run.pk))
        return Response(SimRunSerializer(run).data, status=status.HTTP_201_CREATED)


def _start(run_id):
    from .tasks import run_simulation
    run_simulation.delay(run_id)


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
