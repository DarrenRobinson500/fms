"""What the operator screen needs beyond missions and robots (build spec S7): alerts, and the record of fleet
stops and resumes (FMS-SAF-08, rule 7)."""
from django.conf import settings
from django.db import models


class Alert(models.Model):
    """Something an operator should know about. One open alert per key: raising it again while it is open
    does nothing. An alert about a condition (a robot offline, a robot kept waiting) clears itself when the
    condition ends; one about an event (a mission failed) clears when an operator acknowledges it."""

    class Severity(models.TextChoices):
        INFO = 'info', 'Information'
        WARNING = 'warning', 'Warning'
        CRITICAL = 'critical', 'Critical'

    class Kind(models.TextChoices):
        FLEET_STOP = 'fleet_stop', 'Fleet stopped'
        OFFLINE = 'offline', 'Robot offline'
        FAULT = 'fault', 'Robot fault'
        STUCK = 'stuck', 'Robot kept waiting'
        DEADLOCK = 'deadlock', 'Deadlock not resolved'
        MISSION_FAILED = 'mission_failed', 'Mission failed'
        FLEETCORE = 'fleetcore', 'Fleet control halted'
        BATTERY = 'battery', 'Battery'
        MAP_CHANGE = 'map_change', 'Map change'
        REFUSING = 'refusing', 'Robot refusing orders'

    key = models.CharField(max_length=200, db_index=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    severity = models.CharField(max_length=10, choices=Severity.choices)
    message = models.CharField(max_length=500)
    floor = models.ForeignKey('site.Floor', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    robot = models.ForeignKey('robot.Robot', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    mission = models.ForeignKey('mission.Mission', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    detail = models.JSONField(default=dict, blank=True)
    raised_at = models.DateTimeField()
    cleared_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name='+')

    class Meta:
        db_table = 'fleet_alert'
        ordering = ['-raised_at', '-id']
        constraints = [models.UniqueConstraint(fields=['key'], condition=models.Q(cleared_at__isnull=True),
                                               name='fleet_alert_one_open_per_key')]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.message}'


class FleetCommand(models.Model):
    """A fleet stop or a resume, as the operator gave it. Also in core_audit_log (rule 8)."""

    class Action(models.TextChoices):
        STOP = 'stop', 'Stop'
        RESUME = 'resume', 'Resume'

    class Scope(models.TextChoices):
        FLEET = 'fleet', 'Every robot'
        FLOOR = 'floor', 'A floor'
        ROBOT = 'robot', 'One robot'

    action = models.CharField(max_length=10, choices=Action.choices)
    scope = models.CharField(max_length=10, choices=Scope.choices)
    floor = models.ForeignKey('site.Floor', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    robot = models.ForeignKey('robot.Robot', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    robots = models.JSONField(default=list)        # the robot keys it applied to
    reason = models.CharField(max_length=500, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    at = models.DateTimeField()

    class Meta:
        db_table = 'fleet_command'
        ordering = ['-at', '-id']

    def __str__(self):
        target = {'fleet': 'every robot', 'floor': f'floor {self.floor_id}', 'robot': f'robot {self.robot_id}'}
        return f'{self.get_action_display()} {target[self.scope]}'
