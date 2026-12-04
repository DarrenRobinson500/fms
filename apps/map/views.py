"""Maps API (rooted at /api/map/). Everyone signed in may read maps; changing drafts needs site.maps, and
publishing and rolling back need site.map_publish. Published versions never change (409). Every change is
written to the audit log."""
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability
from apps.site.models import Floor

from . import checks, graph, services
from .grid import GridError
from .models import MapCurrent, MapEdge, MapLocked, MapNode, MapVersion, MapZone
from .serializers import (GridUploadSerializer, MapCurrentSerializer, MapEdgeSerializer, MapNodeSerializer,
                          MapVersionSerializer, MapZoneSerializer)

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
    """A MapLocked raised anywhere below a view (the models' own guard) is a 409, not a 500."""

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
    from a ROS map."""
    permission_classes = EDIT
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        qs = MapVersion.objects.select_related('created_by', 'published_by').prefetch_related('editors')
        if request.query_params.get('floor'):
            qs = qs.filter(floor_id=request.query_params['floor'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        return Response(MapVersionSerializer(qs, many=True).data)

    def post(self, request):
        floor = Floor.objects.filter(pk=request.data.get('floor') or None).first()
        if floor is None:
            return Response({'floor': ['Choose the floor this map is of.']}, status=status.HTTP_400_BAD_REQUEST)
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
        return Response(status=status.HTTP_204_NO_CONTENT)


class NewDraftView(MapView):
    """POST {reason}: a draft copied from this version."""
    permission_classes = EDIT

    def post(self, request, pk):
        source = get_object_or_404(MapVersion, pk=pk)
        version = services.new_draft(request.user, source, request.data.get('reason', ''))
        return Response(MapVersionSerializer(version).data, status=status.HTTP_201_CREATED)


class GridView(MapView):
    """GET: the normalised grid as a PNG. PUT multipart (yaml, image, reason): replace a draft's grid."""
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


class ChecksView(MapView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        version = get_object_or_404(MapVersion, pk=pk)
        findings = checks.run(version)
        return Response({'summary': checks.summary(findings), 'findings': findings,
                         'zones_changed': services.zones_changed(version)})


class PublishView(MapView):
    """POST {acknowledge_warnings, reason}."""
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
    permission_classes = [IsAuthenticated]

    def get(self, request, floor):
        current = MapCurrent.objects.filter(floor_id=floor).select_related('version', 'set_by').first()
        if current is None:
            return Response({'detail': 'This floor has no published map yet.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(MapCurrentSerializer(current).data)


class RollbackView(MapView):
    """POST {version, reason}: make an earlier published version current again (FMS-MAP-04)."""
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
