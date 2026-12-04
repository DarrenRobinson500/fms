"""Missions API (rooted at /api/mission/). Reading needs the operator app (every seeded function has it).

- Creating a mission needs operator.missions (Requester, Fleet operator, Infection control, Site admin).
  Intake answers 201 with the queued mission, or 422 with the rejected one and its reason (FMS-TRN-01):
  either way the request is on record.
- Cancelling needs operator.missions for your own missions, or operator.mission_control for anyone's.
  Changing priority needs operator.mission_control. Only fleetcore talks to robots, so cancelling a
  mission a robot is doing marks it, and the dispatcher stops the robot within a second.
- Every change is audited."""
from django.db import transaction
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit, clock
from apps.core.permissions import HasCapability, user_has_capability
from apps.site.models import Station

from .intake import Request, submit, transition
from .models import FINAL, WITH_ROBOT, Mission, Status
from .serializers import (MissionDetailSerializer, MissionRequestSerializer, MissionSerializer,
                          PrioritySerializer, ReasonSerializer)

ACTIVE = [Status.QUEUED] + list(WITH_ROBOT)


class Page(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 500


class MissionListView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'missions')]

    def get(self, request):
        missions = Mission.objects.select_related('source', 'destination', 'robot', 'requested_by')
        which = request.query_params.get('status')
        if which == 'active':
            missions = missions.filter(status__in=ACTIVE)
        elif which == 'ended':
            missions = missions.filter(status__in=FINAL)
        elif which:
            missions = missions.filter(status=which)
        if request.query_params.get('floor'):
            missions = missions.filter(floor_id=request.query_params['floor'])
        paginator = Page()
        page = paginator.paginate_queryset(missions, request)
        return paginator.get_paginated_response(MissionSerializer(page, many=True).data)

    def post(self, request):
        serializer = MissionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        data['source'] = serializer.station(data.get('source'))
        data['destination'] = serializer.station(data.get('destination'))
        mission = submit(request.user, Request(**data), via=Mission.Via.UI if request.query_params.get('via') == 'ui'
                         else Mission.Via.API)
        body = MissionDetailSerializer(mission).data
        if mission.status == Status.REJECTED:
            return Response(body, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        return Response(body, status=status.HTTP_201_CREATED)


class MissionDetailView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'missions')]

    def get(self, request, pk):
        mission = Mission.objects.select_related('source', 'destination', 'robot').filter(pk=pk).first()
        if mission is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(MissionDetailSerializer(mission).data)


class CancelView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'missions')]

    def post(self, request, pk):
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data['reason']
        with transaction.atomic():
            mission = Mission.objects.select_for_update().filter(pk=pk).first()
            if mission is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            if not (user_has_capability(request.user, 'operator', 'mission_control')
                    or mission.requested_by_id == request.user.pk):
                return Response({'detail': 'You may cancel only the missions you asked for.'},
                                status=status.HTTP_403_FORBIDDEN)
            if mission.is_final:
                return Response({'detail': f'This mission is already {mission.get_status_display().lower()}.'},
                                status=status.HTTP_409_CONFLICT)
            before = audit.snapshot(mission)
            if mission.status == Status.QUEUED:
                transition(mission, Status.CANCELLED, by=request.user, reason=reason)
                mission.ended_at = clock.utcnow()
                mission.save()
            else:
                # A robot has it: only fleetcore talks to robots. The dispatcher sees this within a second.
                Mission.objects.filter(pk=pk).update(cancel_requested=True)
                mission.refresh_from_db()
            audit.record(request.user, 'cancel', mission, before, audit.snapshot(mission), reason=reason)
        return Response(MissionDetailSerializer(mission).data)


class PriorityView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'mission_control')]

    def post(self, request, pk):
        serializer = PrioritySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            mission = Mission.objects.select_for_update().filter(pk=pk).first()
            if mission is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            if mission.is_final:
                return Response({'detail': 'This mission has ended.'}, status=status.HTTP_409_CONFLICT)
            before = audit.snapshot(mission)
            # Only this field: the dispatcher writes the others, and update() leaves them alone.
            Mission.objects.filter(pk=pk).update(priority=serializer.validated_data['priority'])
            mission.refresh_from_db()
            audit.record_update(request.user, mission, before, audit.snapshot(mission),
                                reason=serializer.validated_data['reason'])
        return Response(MissionDetailSerializer(mission).data)


class StationOptionsView(APIView):
    """Stations a mission can name, for the forms."""
    permission_classes = [IsAuthenticated, HasCapability('operator', 'missions')]

    def get(self, request):
        stations = Station.objects.select_related('floor__site').filter(is_active=True)
        return Response([{'id': s.pk, 'name': s.name, 'kind': s.kind, 'floor': s.floor_id,
                          'floor_name': str(s.floor)} for s in stations])
