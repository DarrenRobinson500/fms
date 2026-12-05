"""Robots API (rooted at /api/robot/). Everything is readable by everyone signed in; every change is audited.

- Robot models: changed with site.robot_models; never deleted (robots and plans refer to them).
- Robots: registered and changed with site.robots; never deleted (their events refer to them). A robot
  comes with its live state from Redis. Maintenance is set with operator.robot_status (FMS-FLT-03)."""
from django.db import transaction
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability
from apps.site import scope

from . import events
from .live import read_live, read_unknown, robot_key
from .models import Robot, RobotEvent, RobotModel
from .serializers import RobotEventSerializer, RobotModelSerializer, RobotSerializer


def _robot(request, pk, *related):
    """The robot, if the person's scope covers it (a robot on no floor yet is anyone's to see)."""
    robot = Robot.objects.select_related('current_map_version', *related).filter(pk=pk).first()
    return robot if robot is not None and scope.allows_robot(request.user, robot) else None

PERMS = [IsAuthenticated, HasCapability('site', 'robot_models')]


class RobotModelListView(APIView):
    permission_classes = PERMS

    def get(self, request):
        return Response(RobotModelSerializer(RobotModel.objects.all(), many=True).data)

    def post(self, request):
        serializer = RobotModelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            model = serializer.save(created_by=request.user)
            audit.record(request.user, 'create', model, None, audit.snapshot(model))
        return Response(RobotModelSerializer(model).data, status=status.HTTP_201_CREATED)


class RobotModelDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        model = RobotModel.objects.filter(pk=pk).first()
        if model is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(RobotModelSerializer(model).data)

    def patch(self, request, pk):
        model = RobotModel.objects.filter(pk=pk).first()
        if model is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = RobotModelSerializer(model, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            before = audit.snapshot(model)
            model = serializer.save()
            audit.record_update(request.user, model, before, audit.snapshot(model))
        return Response(RobotModelSerializer(model).data)


ROBOT_PERMS = [IsAuthenticated, HasCapability('site', 'robots')]


def _with_live(robots):
    """Robot records, each with its live state from Redis (online, pose, battery...)."""
    robots = list(robots)
    live = read_live(robot_key(r.manufacturer, r.serial) for r in robots)
    out = []
    for robot, data in zip(robots, RobotSerializer(robots, many=True).data):
        data['live'] = live.get(robot_key(robot.manufacturer, robot.serial), {})
        out.append(data)
    return out


class RobotListView(APIView):
    """GET: every robot with its live state. POST: register a robot."""
    permission_classes = ROBOT_PERMS

    def get(self, request):
        robots = Robot.objects.select_related('model', 'current_map_version')
        return Response(_with_live(r for r in robots if scope.allows_robot(request.user, r)))

    def post(self, request):
        serializer = RobotSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            robot = serializer.save(created_by=request.user)
            audit.record(request.user, 'create', robot, None, audit.snapshot(robot))
        return Response(_with_live([robot])[0], status=status.HTTP_201_CREATED)


class RobotDetailView(APIView):
    permission_classes = ROBOT_PERMS

    def get(self, request, pk):
        robot = _robot(request, pk, 'model')
        if robot is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(_with_live([robot])[0])

    def patch(self, request, pk):
        robot = _robot(request, pk)
        if robot is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = RobotSerializer(robot, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            before = audit.snapshot(robot)
            robot = serializer.save()
            audit.record_update(request.user, robot, before, audit.snapshot(robot), reason=request.data.get('reason', ''))
        return Response(_with_live([robot])[0])


class MaintenanceView(APIView):
    """POST {maintenance: true|false, reason}: take a robot out of allocation and traffic, or put it back
    (FMS-FLT-03). Audited, with a robot_event."""
    permission_classes = [IsAuthenticated, HasCapability('operator', 'robot_status')]

    def post(self, request, pk):
        robot = _robot(request, pk)
        if robot is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not isinstance(request.data.get('maintenance'), bool):
            return Response({'maintenance': ['Say true or false.']}, status=status.HTTP_400_BAD_REQUEST)
        reason = (request.data.get('reason') or '').strip()
        if not reason:
            return Response({'reason': ['Say why.']}, status=status.HTTP_400_BAD_REQUEST)
        new = Robot.Status.MAINTENANCE if request.data['maintenance'] else Robot.Status.ACTIVE
        if robot.status != new:
            with transaction.atomic():
                before = audit.snapshot(robot)
                robot.status = new
                robot.save(update_fields=['status', 'updated_at'])
                audit.record_update(request.user, robot, before, audit.snapshot(robot), reason=reason)
                events.record(robot.pk, RobotEvent.Kind.STATUS, {'status': new, 'by': request.user.email, 'reason': reason})
        return Response(_with_live([robot])[0])


class RobotEventPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 500


class RobotEventListView(APIView):
    """GET ?kind=: a robot's events, newest first."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if _robot(request, pk) is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        qs = RobotEvent.objects.filter(robot_id=pk)
        if request.query_params.get('kind'):
            qs = qs.filter(kind=request.query_params['kind'])
        paginator = RobotEventPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(RobotEventSerializer(page, many=True).data)


class UnregisteredView(APIView):
    """GET: robots talking on the broker that are not registered (so someone can register them)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        known = {robot_key(m, s) for m, s in Robot.objects.values_list('manufacturer', 'serial')}
        return Response([{'key': k, **v} for k, v in sorted(read_unknown().items()) if k not in known])
