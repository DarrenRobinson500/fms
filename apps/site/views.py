"""Sites, floors and stations API (rooted at /api/site/). List, create and update; never delete.

Everyone signed in may read them (requesters pick stations, operators see them on the map); changing them
needs the site.sites permission, and every change is written to the audit log."""
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability

from .models import Floor, Site, Station
from .serializers import FloorSerializer, SiteSerializer, StationSerializer

PERMS = [IsAuthenticated, HasCapability('site', 'sites')]


def _create(request, serializer_class):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        obj = serializer.save(created_by=request.user)
        audit.record(request.user, 'create', obj, None, audit.snapshot(obj))
    return Response(serializer_class(obj).data, status=status.HTTP_201_CREATED)


def _update(request, obj, serializer_class):
    if obj is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    serializer = serializer_class(obj, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        before = audit.snapshot(obj)
        obj = serializer.save()
        audit.record_update(request.user, obj, before, audit.snapshot(obj), reason=request.data.get('reason', ''))
    return Response(serializer_class(obj).data)


def _get(obj, serializer_class):
    if obj is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    return Response(serializer_class(obj).data)


class SiteListView(APIView):
    permission_classes = PERMS

    def get(self, request):
        return Response(SiteSerializer(Site.objects.all(), many=True).data)

    def post(self, request):
        return _create(request, SiteSerializer)


class SiteDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        return _get(Site.objects.filter(pk=pk).first(), SiteSerializer)

    def patch(self, request, pk):
        return _update(request, Site.objects.filter(pk=pk).first(), SiteSerializer)


class FloorListView(APIView):
    """GET (?site=<id>), POST."""
    permission_classes = PERMS

    def get(self, request):
        qs = Floor.objects.select_related('site')
        if request.query_params.get('site'):
            qs = qs.filter(site_id=request.query_params['site'])
        return Response(FloorSerializer(qs, many=True).data)

    def post(self, request):
        return _create(request, FloorSerializer)


class FloorDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        return _get(Floor.objects.filter(pk=pk).first(), FloorSerializer)

    def patch(self, request, pk):
        return _update(request, Floor.objects.filter(pk=pk).first(), FloorSerializer)


class StationListView(APIView):
    """GET (?floor=<id>, ?kind=charger, ?active=1), POST."""
    permission_classes = PERMS

    def get(self, request):
        qs = Station.objects.select_related('floor__site')
        params = request.query_params
        if params.get('floor'):
            qs = qs.filter(floor_id=params['floor'])
        if params.get('kind'):
            qs = qs.filter(kind=params['kind'])
        if params.get('active') == '1':
            qs = qs.filter(is_active=True)
        return Response(StationSerializer(qs, many=True).data)

    def post(self, request):
        return _create(request, StationSerializer)


class StationDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        return _get(Station.objects.filter(pk=pk).first(), StationSerializer)

    def patch(self, request, pk):
        return _update(request, Station.objects.filter(pk=pk).first(), StationSerializer)
