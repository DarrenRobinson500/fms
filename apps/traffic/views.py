"""Traffic API (rooted at /api/traffic/). Reading needs the operator app.

- Reservations: who holds what, the time window each robot is expected to use each node in, who waits for
  whom, and the deadlock counts, as fleetcore last mirrored them.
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


class ReservationsView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'traffic')]

    def get(self, request):
        raw = sync_client().get(TRAFFIC)
        return Response(json.loads(raw) if raw else {'at': None, 'robots': {}, 'stats': {}})


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class ReleaseView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('operator', 'traffic')]

    def post(self, request, pk):
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        robot = Robot.objects.filter(pk=pk).first()
        if robot is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        key = robot_key(robot.manufacturer, robot.serial)
        if read_live([key])[key]['online']:
            return Response({'detail': f'{robot.name} is online: it releases what it holds as it moves.'},
                            status=status.HTTP_409_CONFLICT)
        audit.record(request.user, 'release_reservations', robot, reason=serializer.validated_data['reason'])
        sync_client().sadd(TRAFFIC_RELEASE, key)
        return Response({'detail': f'fleetcore will release the reservations of {robot.name}.'},
                        status=status.HTTP_202_ACCEPTED)
