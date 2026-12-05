"""Nightly telemetry jobs (Celery beat, settings.CELERY_BEAT_SCHEDULE)."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from celery import shared_task
from django.conf import settings
from django.utils import timezone


@shared_task(name='telemetry.kpis_nightly')
def kpis_nightly():
    """Yesterday's KPIs for every floor, by its site's own calendar."""
    from apps.site.models import Floor

    from .kpis import store
    done = []
    for floor in Floor.objects.select_related('site'):
        day = timezone.now().astimezone(ZoneInfo(floor.site.time_zone)).date() - timedelta(days=1)
        store(floor, day)
        done.append({'floor': floor.pk, 'date': day.isoformat()})
    return done


@shared_task(name='telemetry.export_nightly')
def export_nightly():
    """Yesterday's export (the server's calendar), loaded into Snowflake when it is configured."""
    from .export import export_day
    day = timezone.now().astimezone(ZoneInfo(settings.TIME_ZONE)).date() - timedelta(days=1)
    export = export_day(day)
    return {'export': export.pk, 'date': day.isoformat(), 'status': export.status}
