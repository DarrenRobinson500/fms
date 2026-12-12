"""Fleet API (rooted at /api/fleet/): fleet stop and resume, and alerts. Reading needs the operator app.

- Stop (FMS-SAF-08, rule 7): POST stop/ needs operator.fleet_stop (Fleet operator, Site admin, Infection
  control, Maintenance). A reason is welcome but not required: nothing should slow a stop. It reaches the
  robots without waiting for fleetcore (apps.fleet.stop).
- Resume, one robot or every stopped robot on a floor: needs operator.fleet_resume (Fleet operator, Site
  admin) and a reason. 409 if none of them is stopped.
- Alerts: the open ones (or all, newest first); acknowledging one needs the operator app. An alert about an
  event (a mission failed) clears when acknowledged; one about a condition clears when the condition ends.
- Every command is audited (rule 8).
- Scope (apps.site.scope): a person whose scope is limited stops the robots on their floors (and any on no
  floor yet), resumes only robots and floors in it, and sees only its stopped robots and its alerts, with
  the fleet-wide ones."""
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasAppAccess, HasCapability
from apps.robot.live import robot_key
from apps.robot.models import Robot
from apps.site import scope
from apps.site.models import Floor

from . import position as fleet_position
from . import stop as fleet_stop
from .models import Alert
from .serializers import AlertSerializer, PositionSerializer, ReasonSerializer, StopSerializer

READ = [IsAuthenticated, HasAppAccess('operator')]
# Cleared by acknowledging. A robot refusing orders gets no new work until then (apps.mission.dispatcher).
EVENT_KINDS = (Alert.Kind.MISSION_FAILED, Alert.Kind.REFUSING)


class StopView(APIView):
    permission_classes = READ + [HasCapability('operator', 'fleet_stop')]

    def post(self, request):
        serializer = StopSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        command = fleet_stop.stop_fleet(request.user, serializer.validated_data['reason'],
                                        floors=scope.floor_ids(request.user))
        return Response({'command': command.pk, 'robots': len(command.robots),
                         'detail': f'Stop sent to {len(command.robots)} robot(s).'}, status=status.HTTP_202_ACCEPTED)


def stopped_robots(user=None):
    under_stop = fleet_stop.stopped()
    out = []
    for r in Robot.objects.select_related('current_map_version'):
        key = robot_key(r.manufacturer, r.serial)
        if key in under_stop and (user is None or scope.allows_robot(user, r)):
            out.append({'id': r.pk, 'key': key, 'name': r.name, 'since': under_stop[key]['since'],
                        'floor': r.current_map_version.floor_id if r.current_map_version_id else None})
    return out


class StatusView(APIView):
    """GET: which robots are under a fleet stop, and how many alerts are open."""
    permission_classes = READ

    def get(self, request):
        open_ = scope.limit_or_fleet_wide(Alert.objects.filter(cleared_at__isnull=True), request.user)
        return Response({'stopped': stopped_robots(request.user), 'alerts_open': open_.count(),
                         'alerts_critical': open_.filter(severity=Alert.Severity.CRITICAL).count()})


class _ResumeView(APIView):
    permission_classes = READ + [HasCapability('operator', 'fleet_resume')]

    def resume(self, request, **target):
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        command = fleet_stop.resume(request.user, serializer.validated_data['reason'], **target)
        if command is None:
            return Response({'detail': 'Nothing there is stopped.'}, status=status.HTTP_409_CONFLICT)
        return Response({'command': command.pk, 'robots': command.robots,
                         'detail': f'Resuming {len(command.robots)} robot(s).'}, status=status.HTTP_202_ACCEPTED)


class ResumeRobotView(_ResumeView):
    def post(self, request, pk):
        robot = get_object_or_404(Robot.objects.select_related('current_map_version'), pk=pk)
        if not scope.allows_robot(request.user, robot):
            return Response(status=status.HTTP_404_NOT_FOUND)
        return self.resume(request, robot=robot)


class SetPositionView(APIView):
    """POST {x, y, theta, reason}: tell a robot where it is (ICD Draft 3: initPosition, by way of fleetcore)."""
    permission_classes = READ + [HasCapability('operator', 'robot_status')]

    def post(self, request, pk):
        robot = get_object_or_404(Robot.objects.select_related('current_map_version'), pk=pk)
        if not scope.allows_robot(request.user, robot):
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = PositionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            pose = fleet_position.set_position(request.user, robot, data['x'], data['y'], data['theta'], data['reason'])
        except fleet_position.PositionError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({**{k: v for k, v in pose.items() if k != 'at'},
                         'detail': f'Position sent to {robot.name}.'}, status=status.HTTP_202_ACCEPTED)


class ResumeFloorView(_ResumeView):
    def post(self, request, pk):
        if not scope.allows(request.user, pk):
            return Response(status=status.HTTP_404_NOT_FOUND)
        return self.resume(request, floor=get_object_or_404(Floor, pk=pk))


class Page(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200


class AlertListView(APIView):
    """GET ?state=open (default) or all; ?floor=<id> keeps those of that floor and the fleet-wide ones."""
    permission_classes = READ

    def get(self, request):
        alerts = scope.limit_or_fleet_wide(Alert.objects.select_related('robot', 'acknowledged_by'), request.user)
        if request.query_params.get('state', 'open') == 'open':
            alerts = alerts.filter(cleared_at__isnull=True)
        floor = request.query_params.get('floor')
        if floor:
            alerts = alerts.filter(Q(floor_id=floor) | Q(floor__isnull=True))
        page = Page()
        rows = page.paginate_queryset(alerts, request, view=self)
        return page.get_paginated_response(AlertSerializer(rows, many=True).data)


class AcknowledgeView(APIView):
    permission_classes = READ

    def post(self, request, pk):
        alert = get_object_or_404(scope.limit_or_fleet_wide(Alert.objects.all(), request.user), pk=pk)
        if alert.acknowledged_at is None:
            before = {'acknowledged_at': None, 'cleared_at': alert.cleared_at and alert.cleared_at.isoformat()}
            alert.acknowledged_at, alert.acknowledged_by = timezone.now(), request.user
            if alert.kind in EVENT_KINDS and alert.cleared_at is None:
                alert.cleared_at = alert.acknowledged_at
            alert.save()
            audit.record(request.user, 'acknowledge', alert, before=before,
                         after={'acknowledged_at': alert.acknowledged_at.isoformat(),
                                'cleared_at': alert.cleared_at and alert.cleared_at.isoformat()})
        return Response(AlertSerializer(alert).data)
