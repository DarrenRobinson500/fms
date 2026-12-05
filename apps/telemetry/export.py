"""The nightly export (build spec: Snowflake as an analytical read replica, loaded nightly, never on the real-time
path; backups and Snowflake from the same export).

Blue has no Snowflake and no loader to copy (CONVENTIONS, deviation 7), so this is the FMS's own, in two steps:

1. export_day() writes one gzipped CSV per table for one day (midnight to midnight in the server's time zone,
   TIME_ZONE: Australia/Sydney, as the KPIs' days) under MEDIA_ROOT/exports/<date>/, with a
   manifest.json of row counts and SHA-256s. Each row carries export_date. Every run writes the files whether
   or not Snowflake is configured: they are also what a nightly backup copies.
2. apps.telemetry.snowflake loads those files, when Snowflake is configured: each table's rows for that
   export_date are replaced, so loading a day twice gives the same result.

What a day holds: rows that began or changed that day. A mission requested one day and ended the next is in
both days' files (a later export_date is the newer copy). KPIs are exported by their own date (the site's day).
Each attempt is an Export row; a failure keeps its error there."""
import csv
import gzip
import hashlib
import json
from datetime import datetime, time, timedelta, timezone as dt_timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.core.models import AuditLog
from apps.map.models import MapChange
from apps.mission.models import Mission, StatusLog
from apps.robot.models import RobotEvent
from apps.traffic.models import Deadlock, TrafficLock

from .models import Export, KpiDaily

EXPORT_DIR = 'exports'

# (table, model, which rows a day holds: a function of (start, end) giving a Q, or 'date' for the KPI table)
TABLES = [
    ('telemetry_kpi_daily', KpiDaily, 'date'),
    ('mission_mission', Mission, lambda a, b: Q(requested_at__gte=a, requested_at__lt=b) | Q(ended_at__gte=a, ended_at__lt=b)),
    ('mission_status_log', StatusLog, lambda a, b: Q(at__gte=a, at__lt=b)),
    ('robot_event', RobotEvent, lambda a, b: Q(at__gte=a, at__lt=b)),
    ('traffic_lock', TrafficLock, lambda a, b: Q(granted_at__gte=a, granted_at__lt=b) | Q(released_at__gte=a, released_at__lt=b)),
    ('traffic_deadlock', Deadlock, lambda a, b: Q(detected_at__gte=a, detected_at__lt=b) | Q(resolved_at__gte=a, resolved_at__lt=b)),
    ('map_change', MapChange, lambda a, b: Q(first_seen__gte=a, first_seen__lt=b) | Q(decided_at__gte=a, decided_at__lt=b)),
    ('core_audit_log', AuditLog, lambda a, b: Q(at__gte=a, at__lt=b)),
]


def columns(model):
    """[(column name, Django internal type)] in the order the CSV holds them, after export_date."""
    return [(f.column, f.get_internal_type()) for f in model._meta.concrete_fields]


def _cell(value):
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.astimezone(dt_timezone.utc).isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(',', ':'), default=str)
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


def _rows(model, where, day):
    tz = ZoneInfo(settings.TIME_ZONE)
    start = datetime.combine(day, time.min, tz).astimezone(dt_timezone.utc)   # in UTC: see kpis.day_window
    end = datetime.combine(day + timedelta(days=1), time.min, tz).astimezone(dt_timezone.utc)
    qs = model.objects.filter(date=day) if where == 'date' else model.objects.filter(where(start, end))
    names = [f.attname for f in model._meta.concrete_fields]
    for values in qs.order_by('pk').values_list(*names).iterator(chunk_size=2000):
        yield values


def export_day(day, now=None):
    """Writes the day's files and, when Snowflake is configured, loads them. Returns the Export row, which says
    how it went (FAILED with the error if anything went wrong)."""
    from . import snowflake
    now = now or timezone.now()
    folder = Path(EXPORT_DIR) / day.isoformat()
    export = Export.objects.create(date=day, started_at=now, folder=str(folder))
    try:
        target = Path(settings.MEDIA_ROOT) / folder
        target.mkdir(parents=True, exist_ok=True)
        files = []
        for table, model, where in TABLES:
            path = target / f'{table}.csv.gz'
            rows = 0
            with gzip.open(path, 'wt', encoding='utf-8', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(['export_date'] + [name for name, _ in columns(model)])
                for values in _rows(model, where, day):
                    writer.writerow([day.isoformat()] + [_cell(v) for v in values])
                    rows += 1
            files.append({'table': table, 'file': path.name, 'rows': rows,
                          'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
        (target / 'manifest.json').write_text(json.dumps({'date': day.isoformat(), 'files': files,
                                                          'written_at': now.isoformat()}, indent=2))
        export.files = files
        if snowflake.configured():
            snowflake.load(target, day, files)
            export.status = Export.Status.LOADED
        else:
            export.status = Export.Status.EXPORTED
    except Exception as exc:   # kept on the row and raised again, never swallowed
        export.status = Export.Status.FAILED
        export.error = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        export.finished_at = timezone.now()
        export.save()
    return export
