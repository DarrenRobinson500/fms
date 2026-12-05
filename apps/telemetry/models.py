"""Telemetry (S10, FMS spec section 14): daily KPIs per floor, and the nightly export for Snowflake.

KPIs are derived: worked out again from the append-only records (missions and their status log, robot events,
traffic locks and deadlocks, map changes, the audit log) whenever asked, so a row here is replaced, never
edited by hand. Exports are a log: one row per attempt, kept."""
from django.db import models


class KpiDaily(models.Model):
    """One KPI for one floor on one day (the site's own calendar day). value is null when the day gave
    nothing to measure (no delivery had a deadline, say); detail says what it was worked out from."""
    date = models.DateField()
    floor = models.ForeignKey('site.Floor', on_delete=models.PROTECT, related_name='kpis')
    name = models.CharField(max_length=60)
    value = models.FloatField(null=True, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    computed_at = models.DateTimeField()

    class Meta:
        db_table = 'telemetry_kpi_daily'
        ordering = ['date', 'floor_id', 'name']
        constraints = [models.UniqueConstraint(fields=['date', 'floor', 'name'], name='telemetry_kpi_daily_unique')]

    def __str__(self):
        return f'{self.date} floor {self.floor_id} {self.name} = {self.value}'


class Export(models.Model):
    """One attempt at the nightly export of a day (build spec: Snowflake loaded nightly, never on the real-time
    path). Files are written first; loading them into Snowflake is a second step that runs only when Snowflake
    is configured. A failure is kept here with its error, never lost (engineering principle: no silent failures)."""

    class Status(models.TextChoices):
        RUNNING = 'running', 'Running'
        EXPORTED = 'exported', 'Files written; Snowflake not configured'
        LOADED = 'loaded', 'Loaded into Snowflake'
        FAILED = 'failed', 'Failed'

    date = models.DateField(help_text="The day exported, in the server's time zone.")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    folder = models.CharField(max_length=255, blank=True, help_text='Where the files are, under MEDIA_ROOT.')
    files = models.JSONField(default=list, blank=True, help_text='[{table, file, rows, sha256}]')
    error = models.TextField(blank=True)

    class Meta:
        db_table = 'telemetry_export'
        ordering = ['-started_at', '-id']

    def __str__(self):
        return f'export {self.date} {self.status}'
