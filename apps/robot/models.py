"""Robot models (FMS-MAP-06, FMS-DEV-04). S2 needs them to check the route graph against what each model
can traverse; S3 adds robots, their live state and events.

Capability is data, not robot type (FMS spec section 1): a model lists what it can do."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

CAPABILITIES = [
    ('transport', 'Transport'),
    ('uv_surface', 'UV surface irradiation'),
    ('uv_air', 'UV air treatment'),
    # Handling classes (FMS spec 6.1) a transport robot must have to carry them (S5).
    ('secure_compartment', 'Locked compartment (secure payloads)'),
    ('temperature_controlled', 'Temperature-controlled compartment'),
    ('hazardous_goods', 'Certified for hazardous goods'),
]


def validate_capabilities(value):
    known = {k for k, _ in CAPABILITIES}
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValidationError('Capabilities must be a list of names.')
    unknown = sorted(set(value) - known)
    if unknown:
        raise ValidationError(f'Not a known capability: {", ".join(unknown)}.')


class RobotModel(models.Model):
    """A kind of robot: its size, speed, payload, what it can do, and its traversability profile, which
    filters the route graph per model (FMS-MAP-06): an edge narrower than `min_run_width_m` is not one this
    model may use. Distances in metres, speeds in metres a second."""
    name = models.CharField(max_length=100, unique=True)
    footprint_length_m = models.FloatField()
    footprint_width_m = models.FloatField()
    max_speed_mps = models.FloatField()
    payload_kg = models.FloatField(default=0)
    # Traversability profile (FMS-MAP-06).
    min_run_width_m = models.FloatField(help_text='Narrowest corridor the model can run through, clearance included.')
    max_gap_m = models.FloatField(default=0.0, help_text='Widest gap it can cross (lift doors, joints).')
    max_step_m = models.FloatField(default=0.0, help_text='Highest threshold it can cross.')
    max_slope_deg = models.FloatField(default=0.0)
    docking_precision_m = models.FloatField(default=0.01)
    capabilities = models.JSONField(default=list, validators=[validate_capabilities])
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'robot_model'
        ordering = ['name']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(footprint_length_m__gt=0, footprint_width_m__gt=0, max_speed_mps__gt=0,
                                   min_run_width_m__gt=0),
                name='robot_model_positive_dimensions'),
        ]

    def __str__(self):
        return self.name


class Robot(models.Model):
    """One robot, physical or virtual, known to the FMS by its VDA 5050 manufacturer and serial number
    (the topic it talks on). `status` is what people decide: active, or in maintenance (FMS-FLT-03: out of
    allocation and traffic, still on the map). Whether it is connected is live state, kept in Redis by the
    bridge and the watchdog, not here.

    `is_virtual` is for reports only: no code may branch on it (build spec rule 9, FMS-DEV-01)."""

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        MAINTENANCE = 'maintenance', 'Maintenance'

    manufacturer = models.CharField(max_length=100)
    serial = models.CharField(max_length=100, help_text='The serialNumber the robot reports in VDA 5050.')
    name = models.CharField(max_length=100, unique=True)
    model = models.ForeignKey(RobotModel, on_delete=models.PROTECT, related_name='robots')
    is_virtual = models.BooleanField(default=False, help_text='For reports only; never for control.')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    current_map_version = models.ForeignKey('map.MapVersion', null=True, blank=True, on_delete=models.PROTECT,
                                            related_name='+', help_text='The map version the robot runs on.')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'robot_robot'
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['manufacturer', 'serial'], name='robot_robot_serial_unique')]

    def __str__(self):
        return self.name


class RobotEventChange(Exception):
    """Raised on any attempt to change or remove a robot event: the event log is append-only."""


class RobotEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise RobotEventChange('robot_event is append-only.')

    def delete(self):
        raise RobotEventChange('robot_event is append-only.')


class RobotEvent(models.Model):
    """What happened to a robot, append-only (build spec section 5): connection changes, state snapshots
    (every 10 s and on every change), messages refused as invalid, faults and maintenance. A Postgres trigger
    (migration 0003) refuses changes from anywhere else too."""

    class Kind(models.TextChoices):
        ONLINE = 'online', 'Came online'
        OFFLINE = 'offline', 'Went offline'
        STATE = 'state', 'State snapshot'
        INVALID_MESSAGE = 'invalid_message', 'Invalid message refused'
        ERROR = 'error', 'Robot reported an error'
        FACTSHEET = 'factsheet', 'Factsheet received'
        STATUS = 'status', 'Status changed'

    robot = models.ForeignKey(Robot, on_delete=models.PROTECT, related_name='events')
    at = models.DateTimeField(db_index=True)
    kind = models.CharField(max_length=30, choices=Kind.choices)
    payload = models.JSONField(default=dict, blank=True)

    objects = RobotEventQuerySet.as_manager()

    class Meta:
        db_table = 'robot_event'
        ordering = ['-at', '-id']
        indexes = [models.Index(fields=['robot', '-at'], name='robot_event_robot_at')]

    def __str__(self):
        return f'{self.robot} {self.kind} at {self.at:%Y-%m-%d %H:%M:%S}'

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise RobotEventChange('robot_event is append-only.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RobotEventChange('robot_event is append-only.')
