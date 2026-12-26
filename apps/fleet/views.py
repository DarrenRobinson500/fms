"""Fleet API (rooted at /api/fleet/): fleet stop and resume, and alerts. Reading needs the operator app.

- Stop (FMS-SAF-08, rule 7): POST stop/ needs operator.fleet_stop (Fleet operator, Site admin, Infection
  control, Maintenance). A reason is welcome but not required: nothing should slow a stop. It reaches the
  robots without waiting for fleetcore (apps.fleet.stop).
- Resume, one robot, every stopped robot on a floor, or every one stopped: needs operator.fleet_resume (Fleet operator, Site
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
from rest_framework.parsers import FormParser, MultiPartParser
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


class ResumeAllView(_ResumeView):
    """Every stopped robot the person may resume, those on no floor too (no floor's resume reaches them)."""

    def post(self, request):
        robots = Robot.objects.select_related('current_map_version')
        return self.resume(request, robots=[r for r in robots if scope.allows_robot(request.user, r)])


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


class _SeesCamera(IsAuthenticated):
    """Looking at a robot's camera pictures, as well as asking for one, needs operator.robot_camera: DOC-0014,
    "Admin and operators may look" (HasCapability lets every read through)."""
    message = "Your functions do not allow seeing robots' camera pictures."

    def has_permission(self, request, view):
        from apps.core.permissions import user_has_capability
        return super().has_permission(request, view) and user_has_capability(request.user, 'operator', 'robot_camera')


CAMERA = READ + [_SeesCamera]


def _image(image, with_picture=False):
    data = {'id': image.pk, 'robot': image.robot_id, 'reason': image.reason, 'status': image.status, 'why': image.why,
            'asked_by': image.asked_by.email if image.asked_by else None, 'asked_at': image.asked_at,
            'received_at': image.received_at, 'width': image.width, 'height': image.height, 'map_id': image.map_id,
            'x': image.x_m, 'y': image.y_m, 'theta': image.theta_rad}
    if with_picture and image.status == image.Status.RECEIVED:
        import base64
        data['jpeg_base64'] = base64.b64encode(bytes(image.jpeg)).decode()
    return data


class RobotImagesView(APIView):
    """GET: a robot's camera pictures of the last day, newest first, without the pictures themselves. POST: ask it
    for one (ICD Draft 6, Camera; DOC-0014). Operators and administrators only (operator.robot_camera)."""
    permission_classes = CAMERA

    def _robot(self, request, pk):
        robot = get_object_or_404(Robot.objects.select_related('current_map_version'), pk=pk)
        return robot if scope.allows_robot(request.user, robot) else None

    def get(self, request, pk):
        from . import camera
        robot = self._robot(request, pk)
        if robot is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        camera.purge()
        return Response([_image(i) for i in robot.images.select_related('asked_by').defer('jpeg')[:50]])

    def post(self, request, pk):
        from . import camera
        robot = self._robot(request, pk)
        if robot is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        try:
            image = camera.ask(request.user, robot)
        except camera.CameraError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(_image(image), status=status.HTTP_202_ACCEPTED)


class RobotImageView(APIView):
    """GET: one picture, with the JPEG (base64) once it has arrived. Each look at one that has is audited."""
    permission_classes = CAMERA

    def get(self, request, pk):
        from . import camera
        from .models import RobotImage
        image = get_object_or_404(RobotImage.objects.select_related('robot__current_map_version', 'asked_by'), pk=pk)
        if not scope.allows_robot(request.user, image.robot):
            return Response(status=status.HTTP_404_NOT_FOUND)
        if image.status == RobotImage.Status.RECEIVED:
            camera.viewed(request.user, image)
        return Response(_image(image, with_picture=True))


class ImageUploadView(APIView):
    """POST multipart (image, and optionally x, y, theta): the robot's picture for an imageId the FMS sent it, with
    its FMS API token, as for scan grids (ICD Draft 6, Camera)."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, image_id):
        from . import camera
        upload = request.FILES.get('image')
        if upload is None:
            return Response({'detail': 'Send the picture as the form field image.'}, status=status.HTTP_400_BAD_REQUEST)

        def number(field):
            try:
                return float(request.data[field]) if request.data.get(field) not in (None, '') else None
            except (TypeError, ValueError):
                return None
        try:
            image = camera.receive(request.user, image_id, upload.read(), (number('x'), number('y'), number('theta')))
        except camera.CameraError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'imageId': image.image_id, 'status': 'received'})
