"""Missions (FMS spec 6 and 7), the tasks each breaks down into, and their status log (append-only).

A mission is one request: move a payload from a source station to a destination (transport), or irradiate
at a station (simple UV, until dose planning). Intake checks it (FMS-TRN-01) and queues or rejects it;
fleetcore's dispatcher assigns it to a robot, sends the robot its order and follows it to the end.
Times are the FMS clock's (apps.core.clock), so simulator runs faster than real time keep them right."""
from django.conf import settings
from django.db import models

from apps.robot.models import Robot
from apps.site.models import Floor, Station


class Status(models.TextChoices):
    REQUESTED = 'requested', 'Requested'
    VALIDATED = 'validated', 'Validated'
    QUEUED = 'queued', 'Queued'
    ASSIGNED = 'assigned', 'Assigned'
    # Transport (FMS spec 6.2).
    TO_SOURCE = 'to_source', 'To source'
    AT_SOURCE = 'at_source', 'At source'
    LOADED = 'loaded', 'Loaded'
    IN_TRANSIT = 'in_transit', 'In transit'
    AT_DESTINATION = 'at_destination', 'At destination'
    DELIVERED = 'delivered', 'Delivered'
    # Simple UV.
    TO_AREA = 'to_area', 'To area'
    AT_AREA = 'at_area', 'At area'
    IRRADIATING = 'irradiating', 'Irradiating'
    COMPLETED = 'completed', 'Completed'
    # Charging (FMS-NRG-03, 04): a mission the FMS gives itself.
    TO_CHARGER = 'to_charger', 'To charger'
    CHARGING = 'charging', 'Charging'
    # Patrol (FMS-MCH-05).
    PATROLLING = 'patrolling', 'Patrolling'
    # The end.
    CLOSED = 'closed', 'Closed'
    REJECTED = 'rejected', 'Rejected'
    CANCELLED = 'cancelled', 'Cancelled'
    FAILED = 'failed', 'Failed'


FINAL = (Status.CLOSED, Status.REJECTED, Status.CANCELLED, Status.FAILED)
WITH_ROBOT = (Status.ASSIGNED, Status.TO_SOURCE, Status.AT_SOURCE, Status.LOADED, Status.IN_TRANSIT,
              Status.AT_DESTINATION, Status.DELIVERED, Status.TO_AREA, Status.AT_AREA, Status.IRRADIATING,
              Status.COMPLETED, Status.TO_CHARGER, Status.CHARGING, Status.PATROLLING)
CHARGE_ACTIVE = (Status.ASSIGNED, Status.TO_CHARGER, Status.CHARGING)
# Once the payload is on board, the mission stays with its robot (FMS-SCH-02, FMS-TRN-09).
LOADED_OR_LATER = (Status.LOADED, Status.IN_TRANSIT, Status.AT_DESTINATION, Status.DELIVERED)


class Mission(models.Model):

    class Kind(models.TextChoices):
        TRANSPORT = 'transport', 'Transport'
        UV_SURFACE = 'uv_surface', 'UV surface'
        UV_AIR = 'uv_air', 'UV air treatment'
        PATROL = 'patrol', 'Patrol'
        CHARGE = 'charge', 'Charge'

    class Priority(models.TextChoices):
        EMERGENCY = 'emergency', 'Emergency'
        HIGH = 'high', 'High'
        NORMAL = 'normal', 'Normal'
        LOW = 'low', 'Low'

    class Handling(models.TextChoices):
        STANDARD = 'standard', 'Standard'
        FRAGILE = 'fragile', 'Fragile'
        TEMPERATURE_CONTROLLED = 'temperature_controlled', 'Temperature-controlled'
        SECURE = 'secure', 'Secure'
        HAZARDOUS = 'hazardous', 'Hazardous'

    class Via(models.TextChoices):
        UI = 'ui', 'Operator screen'
        API = 'api', 'API client'
        SCHEDULE = 'schedule', 'Schedule'
        SIMULATOR = 'simulator', 'Simulator workload'
        FMS = 'fms', 'The FMS itself'

    kind = models.CharField(max_length=20, choices=Kind.choices)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.REQUESTED, db_index=True)
    floor = models.ForeignKey(Floor, null=True, blank=True, on_delete=models.PROTECT, related_name='missions')
    source = models.ForeignKey(Station, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                               help_text='Where the payload is collected (transport).')
    destination = models.ForeignKey(Station, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                    help_text='Where it is delivered (transport), or where to irradiate (UV).')
    payload_type = models.CharField(max_length=100, blank=True)
    mass_kg = models.FloatField(default=0)
    handling = models.CharField(max_length=30, choices=Handling.choices, default=Handling.STANDARD)
    earliest_pickup = models.DateTimeField(null=True, blank=True)
    latest_delivery = models.DateTimeField(null=True, blank=True)
    window_hard = models.BooleanField(default=False, help_text='A hard window is refused if it cannot be met.')
    duration_s = models.FloatField(null=True, blank=True, help_text='Lamp-on time at the station (UV).')
    note = models.TextField(blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    requested_via = models.CharField(max_length=20, choices=Via.choices, default=Via.API)
    requested_at = models.DateTimeField()
    rejection_code = models.CharField(max_length=40, blank=True)
    rejection = models.TextField(blank=True)
    robot = models.ForeignKey(Robot, null=True, blank=True, on_delete=models.PROTECT, related_name='missions')
    map_version = models.ForeignKey('map.MapVersion', null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='+', help_text='The map its current order was planned on.')
    order_id = models.CharField(max_length=100, blank=True, help_text='The VDA 5050 order sent for it.')
    order_sent_at = models.DateTimeField(null=True, blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    estimate = models.JSONField(default=dict, blank=True, help_text='The allocator\'s cost and ETA when assigned.')
    cancel_requested = models.BooleanField(default=False)
    irradiated_s = models.FloatField(default=0)
    run = models.CharField(max_length=100, blank=True, db_index=True,
                           help_text='The run it went in: the first order of its robot\'s trip, shared by every mission '
                                     'carried together from its source (CONVENTIONS 116).')
    compartment = models.PositiveSmallIntegerField(null=True, blank=True, help_text='Its compartment on the robot.')

    class Meta:
        db_table = 'mission_mission'
        ordering = ['-requested_at', '-id']
        indexes = [models.Index(fields=['status', 'priority'], name='mission_status_priority')]
        constraints = [
            # FMS-NRG-04: a charger is reserved by one charge mission at a time.
            models.UniqueConstraint(fields=['destination'], name='mission_one_charge_per_charger',
                                    condition=models.Q(kind='charge', status__in=['assigned', 'to_charger', 'charging'])),
        ]

    def __str__(self):
        return f'Mission {self.pk} ({self.kind}, {self.status})'

    @property
    def is_final(self):
        return self.status in FINAL


class Task(models.Model):
    """One step of a mission (build spec section 5). The breakdown is made at intake; the dispatcher marks
    each one as the robot does it."""

    class Kind(models.TextChoices):
        NAVIGATE = 'navigate', 'Navigate'
        DOCK = 'dock', 'Dock'
        LOAD = 'load', 'Load'
        UNLOAD = 'unload', 'Unload'
        IRRADIATE = 'irradiate', 'Irradiate'
        WAIT = 'wait', 'Wait'
        CHARGE = 'charge', 'Charge'

    class State(models.TextChoices):
        PENDING = 'pending', 'Pending'
        RUNNING = 'running', 'Running'
        DONE = 'done', 'Done'
        FAILED = 'failed', 'Failed'
        SKIPPED = 'skipped', 'Skipped'

    mission = models.ForeignKey(Mission, on_delete=models.CASCADE, related_name='tasks')
    sequence = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=20, choices=Kind.choices)
    parameters = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=State.choices, default=State.PENDING)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'mission_task'
        ordering = ['mission', 'sequence']
        constraints = [models.UniqueConstraint(fields=['mission', 'sequence'], name='mission_task_sequence_unique')]

    def __str__(self):
        return f'{self.mission_id}.{self.sequence} {self.kind}'


class StatusLogChange(Exception):
    """Raised on any attempt to change or remove a status log row: the log is append-only."""


class StatusLogQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise StatusLogChange('mission_status_log is append-only.')

    def delete(self):
        raise StatusLogChange('mission_status_log is append-only.')


class StatusLog(models.Model):
    """Every status change of every mission, with who (None for the FMS itself) and why. Append-only: the
    model refuses changes and a Postgres trigger (migration 0002) refuses them from anywhere else."""
    mission = models.ForeignKey(Mission, on_delete=models.PROTECT, related_name='log')
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    at = models.DateTimeField()
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    robot = models.ForeignKey(Robot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    reason = models.TextField(blank=True)

    objects = StatusLogQuerySet.as_manager()

    class Meta:
        db_table = 'mission_status_log'
        ordering = ['at', 'id']

    def __str__(self):
        return f'{self.mission_id}: {self.from_status or "-"} -> {self.to_status}'

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise StatusLogChange('mission_status_log is append-only.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise StatusLogChange('mission_status_log is append-only.')
