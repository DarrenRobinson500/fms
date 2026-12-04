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
