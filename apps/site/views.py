"""Sites, floors and stations API (rooted at /api/site/). List, create and update; never delete.

Everyone signed in may read them (requesters pick stations, operators see them on the map); changing them
needs the site.sites permission, and every change is written to the audit log.

A person sees and changes only the sites and floors in their scope (apps.site.scope); outside it they are
not found. Only someone who works everywhere may add a site, and only someone with a whole site may add a
floor to it."""
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability

from . import scope
from .models import Floor, Site, Station
from .serializers import FloorSerializer, SiteSerializer, StationSerializer

PERMS = [IsAuthenticated, HasCapability('site', 'sites')]


OUTSIDE = 'That is outside the sites and floors you work on.'


def _outside():
    return Response({'detail': OUTSIDE}, status=status.HTTP_403_FORBIDDEN)


def _create(request, serializer_class, allowed=lambda data: True):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    if not allowed(serializer.validated_data):
        return _outside()
    with transaction.atomic():
        obj = serializer.save(created_by=request.user)
        audit.record(request.user, 'create', obj, None, audit.snapshot(obj))
    return Response(serializer_class(obj).data, status=status.HTTP_201_CREATED)


def _update(request, obj, serializer_class, allowed=lambda data: True):
    if obj is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    serializer = serializer_class(obj, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    if not allowed(serializer.validated_data):
        return _outside()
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
        sites = Site.objects.all()
        ids = scope.site_ids(request.user)
        if ids is not None:
            sites = sites.filter(pk__in=ids)
        return Response(SiteSerializer(sites, many=True).data)

    def post(self, request):
        if not scope.everywhere(request.user):
            return Response({'detail': 'Only someone who works on every site may add one.'},
                            status=status.HTTP_403_FORBIDDEN)
        return _create(request, SiteSerializer)


def _site(request, pk):
    ids = scope.site_ids(request.user)
    return Site.objects.filter(pk=pk).first() if ids is None or int(pk) in ids else None


class SiteDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        return _get(_site(request, pk), SiteSerializer)

    def patch(self, request, pk):
        return _update(request, _site(request, pk), SiteSerializer)


class FloorListView(APIView):
    """GET (?site=<id>), POST."""
    permission_classes = PERMS

    def get(self, request):
        qs = scope.limit(Floor.objects.select_related('site'), request.user, field='pk')
        if request.query_params.get('site'):
            qs = qs.filter(site_id=request.query_params['site'])
        return Response(FloorSerializer(qs, many=True).data)

    def post(self, request):
        return _create(request, FloorSerializer, lambda data: scope.whole_site(request.user, data['site'].pk))


def _in_scope(request, model, pk, field):
    obj = model.objects.filter(pk=pk).first()
    return obj if obj is not None and scope.allows(request.user, getattr(obj, field)) else None


class FloorDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        return _get(_in_scope(request, Floor, pk, 'pk'), FloorSerializer)

    def patch(self, request, pk):
        return _update(request, _in_scope(request, Floor, pk, 'pk'), FloorSerializer,
                       lambda data: 'site' not in data or scope.whole_site(request.user, data['site'].pk))


class StationListView(APIView):
    """GET (?floor=<id>, ?kind=charger, ?active=1), POST."""
    permission_classes = PERMS

    def get(self, request):
        qs = scope.limit(Station.objects.select_related('floor__site'), request.user)
        params = request.query_params
        if params.get('floor'):
            qs = qs.filter(floor_id=params['floor'])
        if params.get('kind'):
            qs = qs.filter(kind=params['kind'])
        if params.get('active') == '1':
            qs = qs.filter(is_active=True)
        return Response(StationSerializer(qs, many=True).data)

    def post(self, request):
        return _create(request, StationSerializer, lambda data: scope.allows(request.user, data['floor'].pk))


class StationDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        return _get(_in_scope(request, Station, pk, 'floor_id'), StationSerializer)

    def patch(self, request, pk):
        return _update(request, _in_scope(request, Station, pk, 'floor_id'), StationSerializer,
                       lambda data: 'floor' not in data or scope.allows(request.user, data['floor'].pk))


class SiteFileView(APIView):
    """GET: the site as a site file (apps.site.site_file), to download. Anyone signed in who may see the site."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from django.http import HttpResponse

        from . import site_file
        site = Site.objects.filter(pk=pk).first()
        ids = scope.site_ids(request.user)
        if site is None or (ids is not None and site.pk not in ids):
            return Response(status=status.HTTP_404_NOT_FOUND)
        response = HttpResponse(site_file.export(site), content_type='application/x-yaml; charset=utf-8')
        slug = ''.join(c if c.isalnum() else '_' for c in site.name.lower()).strip('_') or 'site'
        response['Content-Disposition'] = f'attachment; filename="{slug}.site.yaml"'
        return response


class SiteFilePlanView(APIView):
    """POST {yaml}: what importing the file would do ({actions, errors, token}). Changes nothing."""
    permission_classes = [IsAuthenticated, HasCapability('site', 'sites')]

    def post(self, request):
        from . import site_file
        return Response(site_file.plan(request.user, str(request.data.get('yaml', ''))))


class SiteFileApplyView(APIView):
    """POST {yaml, token}: makes the changes the plan with that token showed, all or nothing; 409 if the file
    has problems or would now do something else (plan again)."""
    permission_classes = [IsAuthenticated, HasCapability('site', 'sites')]

    def post(self, request):
        from . import site_file
        try:
            result = site_file.apply(request.user, str(request.data.get('yaml', '')), request.data.get('token'))
        except site_file.SiteFileError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(result)
