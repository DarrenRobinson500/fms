"""Maps API (rooted at /api/map/). Everyone signed in may read maps; changing drafts needs site.maps, and
publishing and rolling back need site.map_publish. Published versions never change (409). Every change is
written to the audit log. Maps of floors outside a person's scope (apps.site.scope) are not found."""
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability
from apps.site import scope
from apps.site.models import Floor

from . import checks, graph, graph_yaml, services
from .grid import GridError
from .models import FloorPlan, MapCurrent, MapEdge, MapLocked, MapNode, MapVersion, MapZone
from .serializers import (FloorPlanSerializer, GridUploadSerializer, MapCurrentSerializer, MapEdgeSerializer, MapNodeSerializer,
                          MapScanSerializer, MapVersionSerializer, MapZoneSerializer, PlanAlignmentSerializer)

EDIT = [IsAuthenticated, HasCapability('site', 'maps')]
PUBLISH = [IsAuthenticated, HasCapability('site', 'map_publish')]

LOCKED = 'This version is published and cannot change. Make a new draft from it instead.'


def _locked():
    return Response({'detail': LOCKED}, status=status.HTTP_409_CONFLICT)


def _error(exc):
    body = {'detail': str(exc)}
    if getattr(exc, 'findings', None) is not None:
        body['findings'] = exc.findings
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


class MapView(APIView):
    """A MapLocked raised anywhere below a view (the models' own guard) is a 409, not a 500.

    `scoped_by` says what the URL names, so the floor it is on can be checked against the person's scope
    before the view runs: 'version' (pk is a map version), 'change' (pk is a map change), 'scan' (pk is a scan),
    'scan_id' (a scan's scanId) or 'floor'."""
    scoped_by = None

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if self.scoped_by is None or scope.everywhere(request.user):
            return
        if self.scoped_by == 'floor':
            floor = kwargs['floor']
        elif self.scoped_by == 'version':
            floor = MapVersion.objects.filter(pk=kwargs['pk']).values_list('floor_id', flat=True).first()
        elif self.scoped_by in ('scan', 'scan_id'):
            from .models import MapScan
            lookup = {'pk': kwargs['pk']} if self.scoped_by == 'scan' else {'scan_id': kwargs['scan_id']}
            floor = MapScan.objects.filter(**lookup).values_list('floor_id', flat=True).first()
        else:
            from .models import MapChange
            floor = MapChange.objects.filter(pk=kwargs['pk']).values_list('floor_id', flat=True).first()
        if not scope.allows(request.user, floor):
            raise NotFound()

    def handle_exception(self, exc):
        if isinstance(exc, MapLocked):
            return _locked()
        return super().handle_exception(exc)


def _draft(pk):
    """The version, and a ready response if it cannot be edited."""
    version = get_object_or_404(MapVersion, pk=pk)
    return version, (_locked() if version.is_published else None)


class VersionListView(MapView):
    """GET (?floor=<id>, ?status=draft|published). POST multipart (floor, yaml, image, reason): a new draft
    from a ROS map. POST {floor, without_scan: true, reason}: an empty one, for a floor not scanned yet."""
    permission_classes = EDIT
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        qs = scope.limit(MapVersion.objects.select_related('created_by', 'published_by').prefetch_related('editors'),
                         request.user)
        if request.query_params.get('floor'):
            qs = qs.filter(floor_id=request.query_params['floor'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        return Response(MapVersionSerializer(qs, many=True).data)

    def post(self, request):
        floor = Floor.objects.filter(pk=request.data.get('floor') or None).first()
        if floor is None or not scope.allows(request.user, floor.pk):
            return Response({'floor': ['Choose the floor this map is of.']}, status=status.HTTP_400_BAD_REQUEST)
        if request.data.get('without_scan') in (True, 'true'):
            try:
                version = services.create_without_grid(request.user, floor, str(request.data.get('reason', '')))
            except services.MapError as exc:
                return _error(exc)
            return Response(MapVersionSerializer(version).data, status=status.HTTP_201_CREATED)
        upload = GridUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        try:
            version = services.create_from_grid(
                request.user, floor, upload.validated_data['yaml'].read().decode('utf-8', errors='replace'),
                upload.validated_data['image'].read(), upload.validated_data['reason'])
        except GridError as exc:
            return _error(exc)
        return Response(MapVersionSerializer(version).data, status=status.HTTP_201_CREATED)


class VersionDetailView(MapView):
    """GET; PATCH {reason} and DELETE for a draft only."""
    scoped_by = 'version'
    permission_classes = EDIT

    def get(self, request, pk):
        return Response(MapVersionSerializer(get_object_or_404(MapVersion, pk=pk)).data)

    def patch(self, request, pk):
        version, refused = _draft(pk)
        if refused:
            return refused
        serializer = MapVersionSerializer(version, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            before = audit.snapshot(version)
            version = serializer.save()
            audit.record_update(request.user, version, before, audit.snapshot(version))
        return Response(MapVersionSerializer(version).data)

    def delete(self, request, pk):
        version, refused = _draft(pk)
        if refused:
            return refused
        try:
            services.delete_draft(request.user, version, request.data.get('reason', ''))
        except ProtectedError:
            return Response({'detail': 'Another draft was copied from this one; remove that first.'},
                            status=status.HTTP_409_CONFLICT)
        except services.MapError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(status=status.HTTP_204_NO_CONTENT)


class NewDraftView(MapView):
    """POST {reason}: a draft copied from this version."""
    scoped_by = 'version'
    permission_classes = EDIT

    def post(self, request, pk):
        source = get_object_or_404(MapVersion, pk=pk)
        version = services.new_draft(request.user, source, request.data.get('reason', ''))
        return Response(MapVersionSerializer(version).data, status=status.HTTP_201_CREATED)


class GridView(MapView):
    """GET: the normalised grid as a PNG. PUT multipart (yaml, image, reason): replace a draft's grid."""
    scoped_by = 'version'
    permission_classes = EDIT
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request, pk):
        version = get_object_or_404(MapVersion, pk=pk)
        if not version.grid_image:
            return Response(status=status.HTTP_404_NOT_FOUND)
        response = FileResponse(version.grid_image.open('rb'), content_type='image/png')
        response['Cache-Control'] = 'private, max-age=3600' if version.is_published else 'no-store'
        return response

    def put(self, request, pk):
        version, refused = _draft(pk)
        if refused:
            return refused
        upload = GridUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        try:
            version = services.replace_grid(
                request.user, version, upload.validated_data['yaml'].read().decode('utf-8', errors='replace'),
                upload.validated_data['image'].read(), upload.validated_data['reason'])
        except GridError as exc:
            return _error(exc)
        return Response(MapVersionSerializer(version).data)


class GraphView(MapView):
    """GET: the route graph and zones as one fleet-route-graph/1 document. PUT the same: replaces a draft's."""
    scoped_by = 'version'
    permission_classes = EDIT

    def get(self, request, pk):
        return Response(graph.export(get_object_or_404(MapVersion, pk=pk)))

    def put(self, request, pk):
        version, refused = _draft(pk)
        if refused:
            return refused
        document = request.data.get('graph', request.data)
        try:
            counts = services.import_graph(request.user, version, document, request.data.get('reason', ''))
        except graph.GraphError as exc:
            return Response({'detail': 'The graph cannot be imported.', 'problems': exc.problems},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(counts)


class GraphYamlView(MapView):
    """The route graph and zones as the editor's YAML (apps.map.graph_yaml). GET {yaml}. PUT {yaml, reason}:
    replaces a draft's, audited; 400 with {errors: [{message, line}]} if the text has problems."""
    scoped_by = 'version'
    permission_classes = EDIT

    def get(self, request, pk):
        return Response({'yaml': graph_yaml.to_yaml(graph.export(get_object_or_404(MapVersion, pk=pk)))})

    def put(self, request, pk):
        version, refused = _draft(pk)
        if refused:
            return refused
        try:
            counts = graph_yaml.import_text(request.user, version, str(request.data.get('yaml', '')),
                                            request.data.get('reason', ''))
        except graph.GraphError as exc:
            return Response({'detail': 'The route graph has problems to put right first.',
                             'errors': getattr(exc, 'placed', [{'message': m, 'line': None} for m in exc.problems])},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(counts)


class GraphYamlCheckView(MapView):
    """POST {yaml}: the editor's problems with their lines, and the graph to draw. Changes nothing."""
    scoped_by = 'version'
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        version = get_object_or_404(MapVersion, pk=pk)
        return Response(graph_yaml.check(version, str(request.data.get('yaml', ''))))


class TryInScenarioView(MapView):
    """POST {name}: a new draft scenario on this version's floor (Site / Floor), its robots and missions on the
    floor's own nodes and stations, to try the floor in the simulator, before it goes live, say. A draft scenario
    runs on the floor's draft map if it has one (CONVENTIONS 160). Changes nothing on the floor. Needs
    site.simulations."""
    scoped_by = 'version'
    permission_classes = [IsAuthenticated, HasCapability('site', 'simulations')]

    def post(self, request, pk):
        from apps.sim import scenario_services
        from apps.sim.floors import ref_of
        version = get_object_or_404(MapVersion.objects.select_related('floor__site'), pk=pk)
        try:
            record = scenario_services.create(request.user, (request.data.get('name') or '').strip(),
                                              floor=ref_of(version.floor), reason=f'to try {ref_of(version.floor)}')
        except scenario_services.ScenarioRefused as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'kind': record.kind, 'name': record.name}, status=status.HTTP_201_CREATED)


class GraphSchemaView(APIView):
    """GET: the JSON schema of the route graph's YAML, for the editor's suggestions."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(graph_yaml.SCHEMA)


class ChecksView(MapView):
    """GET: what the checks find, and whether publishing needs someone else: the zones differ from the current
    version's (zones_changed) and the person asking changed this draft (edited_by_you), FMS-SAF-10."""
    scoped_by = 'version'
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        version = get_object_or_404(MapVersion, pk=pk)
        findings = checks.run(version)
        return Response({'summary': checks.summary(findings), 'findings': findings,
                         'zones_changed': services.zones_changed(version),
                         'edited_by_you': version.editors.filter(pk=request.user.pk).exists()})


class PublishView(MapView):
    """POST {acknowledge_warnings, reason}."""
    scoped_by = 'version'
    permission_classes = PUBLISH

    def post(self, request, pk):
        version = get_object_or_404(MapVersion, pk=pk)
        if version.is_published:
            return Response({'detail': 'This version is already published.'}, status=status.HTTP_409_CONFLICT)
        try:
            version = services.publish(request.user, version,
                                       acknowledge_warnings=bool(request.data.get('acknowledge_warnings')),
                                       reason=request.data.get('reason', ''))
        except services.MapError as exc:
            return _error(exc)
        return Response(MapVersionSerializer(version).data)


class CurrentView(MapView):
    """GET: the floor's current version (404 if it has none yet)."""
    scoped_by = 'floor'
    permission_classes = [IsAuthenticated]

    def get(self, request, floor):
        current = MapCurrent.objects.filter(floor_id=floor).select_related('version', 'set_by').first()
        if current is None:
            return Response({'detail': 'This floor has no published map yet.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(MapCurrentSerializer(current).data)


class FloorPlanView(MapView):
    """The picture of a floor shown behind its map (models.FloorPlan). GET: {plan}, null if it has none. PUT
    multipart (file): set or replace the picture. PATCH {m_per_px, x_m, y_m, theta_rad}: line it up. DELETE."""
    scoped_by = 'floor'
    permission_classes = EDIT
    parser_classes = [MultiPartParser, JSONParser]

    def get(self, request, floor):
        get_object_or_404(Floor, pk=floor)
        plan = FloorPlan.objects.defer('data').filter(floor_id=floor).first()
        return Response({'plan': FloorPlanSerializer(plan).data if plan else None})

    def put(self, request, floor):
        from apps.docs.pictures import NotAPicture
        floor = get_object_or_404(Floor, pk=floor)
        upload = request.FILES.get('file')
        if upload is None:
            return Response({'detail': 'No picture was sent.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            plan = services.set_plan(request.user, floor, upload.read(), upload.name)
        except NotAPicture as exc:
            return _error(exc)
        return Response({'plan': FloorPlanSerializer(plan).data})

    def patch(self, request, floor):
        plan = get_object_or_404(FloorPlan, floor_id=floor)
        alignment = PlanAlignmentSerializer(data=request.data)
        alignment.is_valid(raise_exception=True)
        plan = services.align_plan(request.user, plan, alignment.validated_data)
        return Response({'plan': FloorPlanSerializer(plan).data})

    def delete(self, request, floor):
        services.remove_plan(request.user, get_object_or_404(FloorPlan, floor_id=floor))
        return Response(status=status.HTTP_204_NO_CONTENT)


class FloorPlanImageView(MapView):
    """GET: the picture itself. The page asks with ?v=<sha256>, so the browser may keep each one."""
    scoped_by = 'floor'
    permission_classes = EDIT

    def get(self, request, floor):
        plan = get_object_or_404(FloorPlan, floor_id=floor)
        response = HttpResponse(bytes(plan.data), content_type=plan.content_type)
        fixed = request.query_params.get('v') == plan.sha256
        response['Cache-Control'] = 'private, max-age=31536000, immutable' if fixed else 'no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class RollbackView(MapView):
    """POST {version, reason}: make an earlier published version current again (FMS-MAP-04)."""
    scoped_by = 'floor'
    permission_classes = PUBLISH

    def post(self, request, floor):
        floor = get_object_or_404(Floor, pk=floor)
        version = MapVersion.objects.filter(pk=request.data.get('version') or None).first()
        if version is None:
            return Response({'version': ['Choose the version to roll back to.']}, status=status.HTTP_400_BAD_REQUEST)
        try:
            current = services.rollback(request.user, floor, version, request.data.get('reason', ''))
        except services.MapError as exc:
            return _error(exc)
        return Response(MapCurrentSerializer(current).data)


def _part_views(model, serializer_class, label):
    """List/create and detail views for one kind of part of a draft (nodes, edges or zones)."""

    def queryset(version):
        return model.objects.filter(version=version)

    def after_change(obj):
        if model is MapNode:  # moving a node changes the length of its edges
            for edge in MapEdge.objects.filter(Q(from_node=obj) | Q(to_node=obj)).select_related('from_node', 'to_node'):
                edge.length_m = checks.edge_length(edge.from_node, edge.to_node)
                edge.save(update_fields=['length_m'])

    class ListView(MapView):
        scoped_by = 'version'
        permission_classes = EDIT

        def get(self, request, pk):
            version = get_object_or_404(MapVersion, pk=pk)
            return Response(serializer_class(queryset(version), many=True).data)

        def post(self, request, pk):
            version, refused = _draft(pk)
            if refused:
                return refused
            serializer = serializer_class(data=request.data, context={'version': version})
            serializer.is_valid(raise_exception=True)
            with transaction.atomic():
                obj = serializer.save(version=version)
                services.touch(request.user, version)
                audit.record(request.user, 'create', obj, None, audit.snapshot(obj))
            return Response(serializer_class(obj).data, status=status.HTTP_201_CREATED)

    class DetailView(MapView):
        scoped_by = 'version'
        permission_classes = EDIT

        def get(self, request, pk, part):
            obj = get_object_or_404(model, pk=part, version_id=pk)
            return Response(serializer_class(obj).data)

        def patch(self, request, pk, part):
            version, refused = _draft(pk)
            if refused:
                return refused
            obj = get_object_or_404(model, pk=part, version=version)
            serializer = serializer_class(obj, data=request.data, partial=True, context={'version': version})
            serializer.is_valid(raise_exception=True)
            with transaction.atomic():
                before = audit.snapshot(obj)
                obj = serializer.save()
                after_change(obj)
                services.touch(request.user, version)
                audit.record_update(request.user, obj, before, audit.snapshot(obj), reason=request.data.get('reason', ''))
            return Response(serializer_class(obj).data)

        def delete(self, request, pk, part):
            version, refused = _draft(pk)
            if refused:
                return refused
            obj = get_object_or_404(model, pk=part, version=version)
            with transaction.atomic():
                before = audit.snapshot(obj)
                if model is MapNode:
                    before['edges_removed'] = MapEdge.objects.filter(Q(from_node=obj) | Q(to_node=obj)).count()
                audit.record(request.user, 'delete', obj, before, None, reason=request.data.get('reason', ''))
                obj.delete()
                services.touch(request.user, version)
            return Response(status=status.HTTP_204_NO_CONTENT)

    ListView.__name__ = f'{label}ListView'
    DetailView.__name__ = f'{label}DetailView'
    return ListView, DetailView


NodeListView, NodeDetailView = _part_views(MapNode, MapNodeSerializer, 'Node')
EdgeListView, EdgeDetailView = _part_views(MapEdge, MapEdgeSerializer, 'Edge')
ZoneListView, ZoneDetailView = _part_views(MapZone, MapZoneSerializer, 'Zone')


# Map changes (S9, FMS spec 5).

def _may_clear(user):
    """Clearing what robots saw (a hazard cleaned up, a trolley moved): site.maps, or operator.mission_control
    (fleet operators deal with hazards as they happen)."""
    from apps.core.permissions import user_has_capability
    return user_has_capability(user, 'site', 'maps') or user_has_capability(user, 'operator', 'mission_control')


class ChangeListView(MapView):
    """GET ?floor=<id>&open=1: map changes, newest first (open ones only with open=1; at most 200)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .models import MapChange
        from .serializers import MapChangeSerializer
        qs = scope.limit(MapChange.objects.select_related('floor', 'published', 'decided_by'), request.user)
        if request.query_params.get('floor'):
            qs = qs.filter(floor_id=request.query_params['floor'])
        if request.query_params.get('open') in ('1', 'true'):
            qs = qs.filter(status__in=MapChange.OPEN)
        else:
            qs = qs.exclude(klass='transient')
        return Response(MapChangeSerializer(qs[:200], many=True).data)


class ChangeDetailView(MapView):
    """GET: a change with its evidence passes (FMS-MCH-02)."""
    scoped_by = 'change'
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from .models import MapChange
        from .serializers import MapChangeDetailSerializer
        change = get_object_or_404(MapChange.objects.select_related('floor', 'published', 'decided_by'), pk=pk)
        return Response(MapChangeDetailSerializer(change).data)


class ChangeDecisionView(MapView):
    """POST approve {acknowledge_warnings, reason}, reject {reason} or clear {reason}. Approving publishes a
    new version, so it needs site.map_publish, as rejecting does; clearing, see _may_clear."""
    scoped_by = 'change'
    permission_classes = [IsAuthenticated]
    action = None

    def post(self, request, pk):
        from apps.core.permissions import user_has_capability

        from . import change_services
        from .models import MapChange
        from .serializers import MapChangeDetailSerializer, MapVersionSerializer
        change = get_object_or_404(MapChange, pk=pk)
        allowed = _may_clear(request.user) if self.action == 'clear' else \
            user_has_capability(request.user, 'site', 'map_publish')
        if not allowed:
            return Response({'detail': 'Your functions do not allow this.'}, status=status.HTTP_403_FORBIDDEN)
        reason = request.data.get('reason', '')
        try:
            if self.action == 'approve':
                version, rejected = change_services.approve(
                    request.user, change, acknowledge_warnings=bool(request.data.get('acknowledge_warnings')),
                    reason=reason)
                change.refresh_from_db()
                return Response({'change': MapChangeDetailSerializer(change).data,
                                 'version': MapVersionSerializer(version).data, 'missions_rejected': rejected})
            change = getattr(change_services, self.action)(request.user, change, reason)
        except change_services.ChangeError as exc:
            return _error(exc)
        return Response({'change': MapChangeDetailSerializer(change).data})


class StalenessView(MapView):
    """GET: how long since each edge of the floor's current map was observed (FMS-MCH-05), stalest first."""
    scoped_by = 'floor'
    permission_classes = [IsAuthenticated]

    def get(self, request, floor):
        from django.conf import settings
        from django.utils import timezone

        from apps.mission.patrol import PATROL_FROM

        from .changes import FloorEdges
        from .models import MapEdgeSeen
        current = MapCurrent.objects.filter(floor_id=floor).select_related('version').first()
        if current is None:
            return Response({'detail': 'This floor has no published map yet.'}, status=status.HTTP_404_NOT_FOUND)
        first = MapVersion.objects.filter(floor_id=floor, published_at__isnull=False).order_by('published_at').first()
        seen = {(s.a, s.b): s.seen_at for s in MapEdgeSeen.objects.filter(floor_id=floor)}
        now = timezone.now()
        limit = float(settings.FLEET_MAP_MAX_UNOBSERVED_S)
        edges = []
        for (a, b), _pa, _pb, _w in FloorEdges.of(current.version).edges:
            when = seen.get((a, b))
            age = (now - (when or first.published_at)).total_seconds()
            edges.append({'a': a, 'b': b, 'seen_at': when, 'age_s': round(age), 'staleness': round(age / limit, 3)})
        edges.sort(key=lambda e: -e['age_s'])
        return Response({'max_unobserved_s': limit, 'patrol_from_s': round(PATROL_FROM * limit),
                         'over_limit': sum(1 for e in edges if e['staleness'] >= 1), 'edges': edges})


class SigningKeyView(APIView):
    """GET: the public key robots check map packages with (build spec rule 6)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from . import signing
        return Response({'algorithm': 'Ed25519', 'public_key': signing.public_key_b64()})


class PackageView(MapView):
    """GET: a published version as robots receive it: its grid (PNG, base64) and route graph, with the hash
    and signature downloadMap carries. Robots' credentials for this are the ICD's (FMS-SEC-02)."""
    scoped_by = 'version'
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        import base64

        from . import signing
        version = get_object_or_404(MapVersion, pk=pk)
        if not version.is_published:
            return Response({'detail': 'Only a published version is sent to robots.'}, status=status.HTTP_404_NOT_FOUND)
        grid_png = ''
        if version.grid_image:
            with version.grid_image.open('rb') as f:
                grid_png = base64.b64encode(f.read()).decode()
        current = MapCurrent.objects.filter(floor_id=version.floor_id).first()
        body = {'mapId': version.vda_map_id, 'mapVersion': str(version.number), 'mapHash': version.content_sha256,
                'grid': {'png_base64': grid_png, 'resolution_m': version.resolution_m,
                         'origin': [version.origin_x_m, version.origin_y_m, version.origin_theta_rad]},
                'graph': graph.for_robots(version)}
        if current and current.version_id == version.pk:
            body['sequence'] = current.sequence
            body['signature'] = signing.sign(version.vda_map_id, current.sequence, version.content_sha256)
        return Response(body)


# Scanning a floor with a robot (ICD Draft 4, Maps: Scanning a floor; apps.map.scans).

def _scan_error(exc):
    return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


def _robot_choice(robot, floor_id, live):
    """A robot as the Scan with a robot form lists it, with why it cannot scan now (None: it can)."""
    from apps.robot.models import Robot
    why = None
    if robot.status != Robot.Status.ACTIVE:
        why = 'in maintenance'
    elif robot.current_map_version_id and robot.current_map_version.floor_id != floor_id:
        why = f'on {robot.current_map_version.floor}'
    elif not live.get('online'):
        why = 'offline'
    elif live.get('operating_mode') not in (None, 'AUTOMATIC'):
        why = f'in {live["operating_mode"].lower()} mode'
    elif live.get('nodes_left') or live.get('driving'):
        why = 'busy'
    return {'id': robot.pk, 'name': robot.name, 'why_not': why, 'battery': live.get('battery')}


def _rescan_choice(version, robot, live):
    """Why the robot cannot re-scan this draft (None: it can, if it can scan at all)."""
    from . import scans
    return scans.rescan_blocker(version, robot, live) if scans.rescan_blocker(version) is None else None


class VersionScansView(MapView):
    """GET: the draft's scans, the robots that could scan for it, and whether it can take a re-scan (rescan:
    from_map, why_not). POST (robot, mode, x_m, y_m, theta_rad, reason, rescan): start a scan; rescan left out means
    a re-scan where the floor has a published map."""
    scoped_by = 'version'
    permission_classes = EDIT

    def get(self, request, pk):
        from apps.robot.live import read_live, robot_key
        from apps.robot.models import Robot
        version = get_object_or_404(MapVersion, pk=pk)
        robots = [r for r in Robot.objects.select_related('current_map_version__floor')
                  if r.current_map_version_id is None or r.current_map_version.floor_id == version.floor_id]
        from . import scans
        live = read_live([robot_key(r.manufacturer, r.serial) for r in robots])
        current = scans.current_map(version.floor_id)
        choices = []
        for r in robots:
            state = live[robot_key(r.manufacturer, r.serial)]
            choices.append({**_robot_choice(r, version.floor_id, state),
                            'why_not_rescan': _rescan_choice(version, r, state) if current else None})
        return Response({
            'scans': MapScanSerializer(version.scans.select_related('robot', 'started_by', 'stopped_by', 'from_map'),
                                       many=True).data,
            'robots': choices,
            'rescan': {'from_map': {'id': current.pk, 'number': current.number, 'map_id': current.vda_map_id}
                       if current else None, 'why_not': scans.rescan_blocker(version) if current else None}})

    def post(self, request, pk):
        from apps.robot.models import Robot

        from . import scans
        from .serializers import ScanStartSerializer
        version = get_object_or_404(MapVersion, pk=pk)
        data = ScanStartSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        robot = Robot.objects.select_related('current_map_version__floor').filter(pk=d['robot']).first()
        if robot is None:
            return _scan_error('No such robot.')
        pose = (d['x_m'], d['y_m'], d['theta_rad']) if d['x_m'] is not None else None
        try:
            scan = scans.start(request.user, version, robot, d['mode'], pose, d['reason'], rescan=d['rescan'])
        except scans.ScanError as exc:
            return _scan_error(exc)
        return Response(MapScanSerializer(scan).data, status=status.HTTP_201_CREATED)


class ScanDetailView(MapView):
    """GET: a scan with its live view: the robot's state, its progress and the map so far."""
    scoped_by = 'scan'
    permission_classes = EDIT

    def get(self, request, pk):
        from . import scans
        from .models import MapScan
        scan = get_object_or_404(MapScan.objects.select_related('robot', 'started_by', 'stopped_by'), pk=pk)
        return Response({**MapScanSerializer(scan).data, 'live': scans.live_view(scan)})


class ScanActionView(MapView):
    """POST resume/: explore again. POST finish/ (reason): the robot saves and uploads its grid. POST discard/
    (reason): throw the scan away."""
    scoped_by = 'scan'
    permission_classes = EDIT
    action = None

    def post(self, request, pk):
        from . import scans
        from .models import MapScan
        scan = get_object_or_404(MapScan.objects.select_related('robot'), pk=pk)
        reason = request.data.get('reason', '')
        try:
            if self.action == 'resume':
                scan = scans.resume(request.user, scan)
            else:
                scan = scans.stop(request.user, scan, keep=self.action == 'finish', reason=reason)
        except scans.ScanError as exc:
            return _scan_error(exc)
        return Response(MapScanSerializer(scan).data)


class ScanGoalView(MapView):
    """POST (goal: toward, with x and y on the map so far; or start): the robot drives itself there (ICD Draft 6,
    exploreToward and returnToStart)."""
    scoped_by = 'scan'
    permission_classes = EDIT

    def post(self, request, pk):
        from . import scans
        from .models import MapScan
        scan = get_object_or_404(MapScan.objects.select_related('robot'), pk=pk)
        try:
            scan = scans.goal(request.user, scan, request.data.get('goal'), request.data.get('x'), request.data.get('y'))
        except scans.ScanError as exc:
            return _scan_error(exc)
        return Response(MapScanSerializer(scan).data)


class ScanDecideView(MapView):
    """POST (ids, decision: accepted, rejected or pending, reason): decide on some of a finished re-scan's
    differences; the draft's grid becomes the map it started from with the accepted ones."""
    scoped_by = 'scan'
    permission_classes = EDIT

    def post(self, request, pk):
        from . import scans
        from .models import MapScan
        from .serializers import ScanDecideSerializer
        scan = get_object_or_404(MapScan, pk=pk)
        data = ScanDecideSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        try:
            scan = scans.decide(request.user, scan, d['ids'], d['decision'], d['reason'])
        except scans.ScanError as exc:
            return _scan_error(exc)
        return Response(MapScanSerializer(scan).data)


class ScanGridView(MapView):
    """POST multipart (yaml, image, pose_graph): the robot's grid at the end of a scan, with its FMS API token, as
    for map downloads. The scanId in the URL is the robot's own, sent only to it."""
    scoped_by = 'scan_id'
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, scan_id):
        from . import scans
        from .serializers import ScanGridUploadSerializer
        upload = ScanGridUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        d = upload.validated_data
        try:
            scan = scans.receive_grid(request.user, scan_id, d['yaml'].read().decode('utf-8', errors='replace'),
                                      d['image'].read(), d['pose_graph'].read() if d.get('pose_graph') else b'')
        except (scans.ScanError, GridError) as exc:
            return _scan_error(exc)
        return Response({'scanId': scan.scan_id, 'status': scan.status, 'version': scan.version_id})
