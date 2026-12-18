"""Robot models (FMS-MAP-06, FMS-DEV-04). S2 needs them to check the route graph against what each model
can traverse; S3 adds robots, their live state and events.

Capability is data, not robot type (FMS spec section 1): a model lists what it can do."""
import re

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
    model may use. Distances in metres, speeds in metres a second.

    One set of robot models serves real robots and scenarios alike (CONVENTIONS 159). Each is a versioned
    document (`apps.sim`'s robot models, named by `key`): this row is its latest published version, written when
    it is published (or, for the library's, from its file), never edited directly. Only the charge levels have a
    quick edit, which publishes a version of its own."""
    key = models.CharField(max_length=64, unique=True, help_text='What scenarios name it by: lower-case letters, '
                                                                  'digits and _. The key of its document.')
    name = models.CharField(max_length=100, unique=True)
    footprint_length_m = models.FloatField()
    footprint_width_m = models.FloatField()
    max_speed_mps = models.FloatField()
    payload_kg = models.FloatField(default=0)
    compartments = models.PositiveSmallIntegerField(
        default=1, help_text='How many loads it carries at once, one in each: a run takes up to this many missions '
                             'from one source to their destinations.')
    compartments_lock = models.BooleanField(default=False, help_text='Its compartments lock: each opens only at its '
                                                                     'own drop.')
    # Traversability profile (FMS-MAP-06).
    min_run_width_m = models.FloatField(help_text='Narrowest corridor the model can run through, clearance included.')
    max_gap_m = models.FloatField(default=0.0, help_text='Widest gap it can cross (lift doors, joints).')
    max_step_m = models.FloatField(default=0.0, help_text='Highest threshold it can cross.')
    max_slope_deg = models.FloatField(default=0.0)
    docking_precision_m = models.FloatField(default=0.01)
    sensor_range_m = models.FloatField(default=3.0, help_text='How far it sees obstacles: what it passes within '
                                       'this of counts as observed (FMS spec 5).')
    # How it moves and what its lamp gives: the simulator drives its robots by these, and they describe the robot.
    accel_mps2 = models.FloatField(default=0.5, help_text='How quickly it speeds up and slows down.')
    turn_rate_rps = models.FloatField(default=1.0, help_text='How fast it turns on the spot, in radians a second.')
    lamp_irradiance_w_m2 = models.FloatField(default=0, help_text='UV lamp irradiance at 1 m, in watts a square metre.')
    capabilities = models.JSONField(default=list, validators=[validate_capabilities])
    # Energy (FMS-NRG-01): what the FMS uses to predict a mission's energy. Power in watts.
    battery_capacity_wh = models.FloatField(default=1000, help_text='Usable battery energy when full.')
    power_idle_w = models.FloatField(default=20, help_text='Drawn standing still, lamp off.')
    power_drive_w = models.FloatField(default=150, help_text='Extra drawn driving at full speed.')
    power_lamp_w = models.FloatField(default=0, help_text='Extra drawn with the UV lamp on.')
    charge_power_w = models.FloatField(default=500, help_text='Charging rate on a charger.')
    # Charge thresholds (FMS-NRG-02, 03), as % of a full battery.
    charge_opportunistic_pct = models.FloatField(default=60, help_text='Charge below this when idle.')
    charge_must_pct = models.FloatField(default=25, help_text='Below this: no new missions until charged.')
    charge_critical_pct = models.FloatField(default=15, help_text='Below this: unstarted work is given up and the '
                                                                  'robot goes to charge at once.')
    charge_reserve_pct = models.FloatField(default=15, help_text='A mission is given only if the robot would '
                                                                 'still have this much on reaching a charger after it.')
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
            models.CheckConstraint(
                condition=models.Q(battery_capacity_wh__gt=0, power_idle_w__gte=0, power_drive_w__gte=0,
                                   power_lamp_w__gte=0, charge_power_w__gt=0),
                name='robot_model_energy_positive'),
            models.CheckConstraint(
                condition=models.Q(charge_critical_pct__gte=0,
                                   charge_must_pct__gte=models.F('charge_critical_pct'),
                                   charge_opportunistic_pct__gte=models.F('charge_must_pct'),
                                   charge_opportunistic_pct__lte=100, charge_reserve_pct__gte=0,
                                   charge_reserve_pct__lte=100),
                name='robot_model_charge_thresholds_in_order'),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.key:   # a key made from the name: 'AMR prototype (sim)' is amr_prototype_sim
            self.key = re.sub(r'[^a-z0-9]+', '_', self.name.lower()).strip('_')[:64] or 'model'
        super().save(*args, **kwargs)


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
