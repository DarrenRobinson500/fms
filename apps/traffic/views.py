"""Traffic API (rooted at /api/traffic/). Reading needs the operator app.

- Reservations: who holds what, the time window each robot is expected to use each node in, who waits for
  whom, and the deadlock counts, as fleetcore last mirrored them.
- Scope (apps.site.scope): a person sees and releases only robots on floors in their scope.
- Releasing an offline robot's reservations (FMS-TRF-07) needs operator.traffic (Fleet operator, Site admin)
  and a reason. Only fleetcore writes reservations (rule 5), so this asks it to, through Redis; it is audited
  here. An online robot is refused: it releases what it holds as it moves."""
import json

from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability
from apps.robot.live import TRAFFIC, TRAFFIC_RELEASE, read_live, robot_key, sync_client
from apps.robot.models import Robot
from apps.site import scope


class ReservationsView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'traffic')]

    def get(self, request):
        raw = sync_client().get(TRAFFIC)
        body = json.loads(raw) if raw else {'at': None, 'robots': {}, 'stats': {}}
        if not scope.everywhere(request.user):
            mine = {robot_key(r.manufacturer, r.serial) for r in Robot.objects.select_related('current_map_version')
                    if scope.allows_robot(request.user, r)}
            body['robots'] = {k: v for k, v in (body.get('robots') or {}).items() if k in mine}
        return Response(body)


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class ReleaseView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'traffic')]

    def post(self, request, pk):
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        robot = Robot.objects.select_related('current_map_version').filter(pk=pk).first()
        if robot is None or not scope.allows_robot(request.user, robot):
            return Response(status=status.HTTP_404_NOT_FOUND)
        key = robot_key(robot.manufacturer, robot.serial)
        if read_live([key])[key]['online']:
            return Response({'detail': f'{robot.name} is online: it releases what it holds as it moves.'},
                            status=status.HTTP_409_CONFLICT)
        audit.record(request.user, 'release_reservations', robot, reason=serializer.validated_data['reason'])
        sync_client().sadd(TRAFFIC_RELEASE, key)
        return Response({'detail': f'fleetcore will release the reservations of {robot.name}.'},
                        status=status.HTTP_202_ACCEPTED)
