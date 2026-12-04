"""Simulator records: the scenarios it knows (copied from scenarios/ so the API and history can show
exactly what was run) and its runs, with their results (FMS-DEV-05)."""
from django.conf import settings
from django.db import models


class SimScenario(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    yaml = models.TextField()
    sha256 = models.CharField(max_length=64)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'sim_scenario'
        ordering = ['name']

    def __str__(self):
        return self.name


class SimRun(models.Model):

    class Mode(models.TextChoices):
        LIVE = 'live', 'Live (over MQTT to the FMS)'
        HEADLESS = 'headless', 'Headless (no FMS)'

    class Status(models.TextChoices):
        REQUESTED = 'requested', 'Requested'
        RUNNING = 'running', 'Running'
        FINISHED = 'finished', 'Finished'
        STOPPED = 'stopped', 'Stopped'
        FAILED = 'failed', 'Failed'

    scenario = models.ForeignKey(SimScenario, on_delete=models.PROTECT, related_name='runs')
    scenario_sha256 = models.CharField(max_length=64, help_text='The scenario as it was when the run began.')
    seed = models.IntegerField()
    speed = models.FloatField(help_text='Times real time (live runs).')
    duration_s = models.FloatField(help_text='Simulated seconds to run.')
    mode = models.CharField(max_length=20, choices=Mode.choices, default=Mode.LIVE)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.REQUESTED)
    stop_requested = models.BooleanField(default=False)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'sim_run'
        ordering = ['-requested_at']

    def __str__(self):
        return f'{self.scenario.name} seed {self.seed} ({self.status})'

    @property
    def active(self):
        return self.status in (self.Status.REQUESTED, self.Status.RUNNING)
