"""Telemetry API (rooted at /api/telemetry/). Reading needs the operator app; scope (apps.site.scope) limits a
person to their floors.

- kpis/: a floor's daily KPIs for a range of days (at most 92), and the definitions to show them by.
- kpis/compute/: works one day out again now (KPIs are derived, so this changes no record of what happened).
- events/: the event log (apps.telemetry.eventlog), newest first, a page at a time.
- exports/: the nightly exports and how each went; an administrator may run one for a day."""
from datetime import date, timedelta

from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import HasAppAccess, IsAdmin
from apps.site import scope
from apps.site.models import Floor

from . import eventlog
from .kpis import KPIS, store
from .models import Export, KpiDaily

MAX_DAYS = 92


def _floor(request, value):
    floor = Floor.objects.select_related('site').filter(pk=value).first() if str(value or '').isdigit() else None
    return floor if floor and scope.allows(request.user, floor.pk) else None


def _day(value, default):
    try:
        return date.fromisoformat(value) if value else default
    except ValueError:
        return None


def definitions():
    return [{'name': name, 'area': k.area, 'label': k.label, 'unit': k.unit, 'snapshot': k.snapshot}
            for name, k in KPIS.items()]


def days_of(rows):
    by_day = {}
    for row in rows:
        day = by_day.setdefault(row.date, {'date': row.date.isoformat(), 'values': {}, 'details': {},
                                           'computed_at': row.computed_at})
        day['values'][row.name] = row.value
        day['details'][row.name] = row.detail
        day['computed_at'] = max(day['computed_at'], row.computed_at)
    return [by_day[d] for d in sorted(by_day)]


class KpisView(APIView):
    permission_classes = [IsAuthenticated, HasAppAccess('operator')]

    def get(self, request):
        floor = _floor(request, request.query_params.get('floor'))
        if floor is None:
            return Response({'floor': ['Choose a floor you work on.']}, status=status.HTTP_400_BAD_REQUEST)
        last = _day(request.query_params.get('to'), date.today())
        first = _day(request.query_params.get('from'), last - timedelta(days=13) if last else None)
        if first is None or last is None or first > last or (last - first).days >= MAX_DAYS:
            return Response({'from': [f'Give from and to as dates, from before to, at most {MAX_DAYS} days apart.']},
                            status=status.HTTP_400_BAD_REQUEST)
        rows = KpiDaily.objects.filter(floor=floor, date__gte=first, date__lte=last)
        return Response({'floor': floor.pk, 'from': first.isoformat(), 'to': last.isoformat(),
                         'kpis': definitions(), 'days': days_of(rows)})


class ComputeSerializer(serializers.Serializer):
    floor = serializers.IntegerField()
    date = serializers.DateField()


class ComputeView(APIView):
    permission_classes = [IsAuthenticated, HasAppAccess('operator')]

    def post(self, request):
        serializer = ComputeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        floor = _floor(request, serializer.validated_data['floor'])
        if floor is None:
            return Response({'floor': ['Choose a floor you work on.']}, status=status.HTTP_400_BAD_REQUEST)
        rows = store(floor, serializer.validated_data['date'])
        return Response({'floor': floor.pk, 'kpis': definitions(), 'days': days_of(rows)})


class EventsView(APIView):
    permission_classes = [IsAuthenticated, HasAppAccess('operator')]

    def get(self, request):
        params = request.query_params
        mine = scope.floor_ids(request.user)
        if params.get('floor'):
            floor = _floor(request, params['floor'])
            if floor is None:
                return Response({'floor': ['Choose a floor you work on.']}, status=status.HTTP_400_BAD_REQUEST)
            floors = [floor.pk]
        else:
            floors = None if mine is None else sorted(mine)
        sources = [s for s in (params.get('source') or ','.join(eventlog.SOURCES)).split(',') if s]
        if any(s not in eventlog.SOURCES for s in sources):
            return Response({'source': [f'Sources are {", ".join(eventlog.SOURCES)}.']}, status=status.HTTP_400_BAD_REQUEST)
        try:
            before = eventlog.parse_time(params.get('before'))
            robot = int(params['robot']) if params.get('robot') else None
            mission = int(params['mission']) if params.get('mission') else None
            limit = int(params.get('limit') or 200)
        except ValueError:
            return Response({'detail': 'before is a time; robot, mission and limit are numbers.'},
                            status=status.HTTP_400_BAD_REQUEST)
        entries, cursor = eventlog.read(floors, sources, robot, mission, before, limit)
        return Response({'events': entries, 'next_before': cursor})


class ExportSerializer(serializers.ModelSerializer):
    class Meta:
        model = Export
        fields = ['id', 'date', 'status', 'started_at', 'finished_at', 'folder', 'files', 'error']


class RunExportSerializer(serializers.Serializer):
    date = serializers.DateField()


class ExportsView(APIView):
    permission_classes = [IsAuthenticated, HasAppAccess('operator')]

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAuthenticated(), IsAdmin()]
        return super().get_permissions()

    def get(self, request):
        return Response(ExportSerializer(Export.objects.all()[:30], many=True).data)

    def post(self, request):
        from .export import export_day
        serializer = RunExportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            export = export_day(serializer.validated_data['date'])
        except Exception:
            export = Export.objects.filter(date=serializer.validated_data['date']).first()
            return Response(ExportSerializer(export).data, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response(ExportSerializer(export).data, status=status.HTTP_201_CREATED)
