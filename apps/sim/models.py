"""Simulator records: the scenarios it knows, the floors and robot models they are made of, and its runs, with
their results (FMS-DEV-05).

Each scenario, floor and robot model (a SimScenario, told apart by kind) is either from the library (a file in
scenarios/, scenarios/floors/ or scenarios/robot_models/, copied in by sync(), read-only here, and used as if
published) or made on the site, as numbered versions (ScenarioVersion):

- Draft: at most one per item, carrying the next number. It can be edited and it can be used: run it, and
  draft scenarios use the drafts of the floors and robot models they name.
- Published: never changes (the model refuses, and so does a Postgres trigger). A published scenario keeps
  the whole world it was published with (its floor and robot models at their latest published versions then),
  so it runs the same however its parts change later. It may name only parts that have been published.

A run stores the whole world it ran, and says whether any of it was a draft."""
from django.conf import settings
from django.db import models


class SimScenario(models.Model):
    """A scenario, floor or robot model (kind); its name is its key, unique within its kind."""

    class Kind(models.TextChoices):
        SCENARIO = 'scenario', 'Scenario'
        FLOOR = 'floor', 'Floor'
        ROBOT_MODEL = 'robot_model', 'Robot model'

    class Source(models.TextChoices):
        LIBRARY = 'library', 'Library (scenarios/)'
        SITE = 'site', 'Made on this site'

    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.SCENARIO)
    name = models.CharField(max_length=100)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.LIBRARY)
    description = models.TextField(blank=True)
    yaml = models.TextField(blank=True, help_text='The file, or the latest published version (kept here to list '
                                                  'and find them quickly; the versions are the record).')
    sha256 = models.CharField(max_length=64, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')

    class Meta:
        db_table = 'sim_scenario'
        ordering = ['kind', 'name']
        constraints = [models.UniqueConstraint(fields=['kind', 'name'], name='sim_scenario_kind_name_unique')]

    def __str__(self):
        return self.name

    @property
    def runnable(self):
        """Something to run: the library's file, a published version, or a draft."""
        return bool(self.yaml) or self.draft is not None

    @property
    def draft(self):
        """The draft version, or None (prefetch versions to list many)."""
        return next((v for v in self.versions.all() if v.status == ScenarioVersion.Status.DRAFT), None)

    @property
    def latest(self):
        """The latest published version, or None."""
        return next((v for v in self.versions.all() if v.status == ScenarioVersion.Status.PUBLISHED), None)


class VersionChange(Exception):
    """Raised on any attempt to change or remove a published scenario version."""


class ScenarioVersion(models.Model):
    """A version of a scenario, floor or robot model made on the site: the draft (at most one, editable and
    usable) or a published version (never changed or removed, so a run can always be traced to exactly what it
    ran). A draft carries the next number; one discarded leaves its number to the next draft."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PUBLISHED = 'published', 'Published'

    scenario = models.ForeignKey(SimScenario, on_delete=models.PROTECT, related_name='versions')
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    yaml = models.TextField(blank=True)
    sha256 = models.CharField(max_length=64)
    world = models.TextField(blank=True, help_text='Published scenarios: the whole world, with its floor and robot '
                                                   'models as they were published then; what every run of it runs.')
    parts = models.JSONField(default=dict, blank=True, help_text='Published scenarios: which floor and robot '
                                                                 'models, at which versions: {floor: {name, version, '
                                                                 'sha256}, robot_models: [...]}.')
    reason = models.TextField(blank=True)
    updated_at = models.DateTimeField(null=True, blank=True, help_text='Drafts: when the text was last saved.')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')

    class Meta:
        db_table = 'sim_scenario_version'
        ordering = ['scenario', '-number']
        constraints = [
            models.UniqueConstraint(fields=['scenario', 'number'], name='sim_scenario_version_unique'),
            models.UniqueConstraint(fields=['scenario'], condition=models.Q(status='draft'),
                                    name='sim_scenario_one_draft'),
            models.CheckConstraint(condition=models.Q(status='draft') | models.Q(published_at__isnull=False),
                                   name='sim_scenario_version_published_has_time'),
        ]

    @property
    def is_draft(self):
        return self.status == self.Status.DRAFT

    def _published_in_db(self):
        return (self.pk is not None and
                ScenarioVersion.objects.filter(pk=self.pk, status=self.Status.PUBLISHED).exists())

    def save(self, *args, **kwargs):
        if self._published_in_db():
            raise VersionChange('A published version never changes; make a new draft.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.pk is not None and not ScenarioVersion.objects.filter(pk=self.pk, status=self.Status.DRAFT).exists():
            raise VersionChange('A published version is kept.')
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f'{self.scenario.name} v{self.number}' + (' (draft)' if self.is_draft else '')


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
    scenario_version = models.ForeignKey(ScenarioVersion, null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name='runs', help_text='Site scenarios: the version run (none if it '
                                                                        'was a draft since discarded: see world).')
    on_draft = models.BooleanField(default=False, help_text='The scenario, its floor or a robot model was a draft: '
                                                            'world says exactly what ran, but that draft may change.')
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
    world = models.TextField(blank=True, help_text='The whole world run: the scenario with its floor and robot '
                                                   'models written in (apps.sim.scenario.parse_world).')
    options = models.JSONField(default=dict, blank=True, help_text='What the run changed of its scenario: '
                                                                   '{robots: how many, rate: missions times as often}.')
    parts = models.JSONField(default=dict, blank=True, help_text='The floor and robot models used, with their '
                                                                 'versions: {scenario, floor: {name, version, '
                                                                 'sha256, draft}, robot_models: [...]}.')
    missions = models.ManyToManyField('mission.Mission', blank=True, related_name='sim_runs',
                                      help_text='The missions a live run asked the FMS for (apps.sim.report).')

    class Meta:
        db_table = 'sim_run'
        ordering = ['-requested_at']

    def __str__(self):
        return f'{self.scenario.name} seed {self.seed} ({self.status})'

    @property
    def active(self):
        return self.status in (self.Status.REQUESTED, self.Status.RUNNING)
