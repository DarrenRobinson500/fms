"""Traffic records (build spec section 5). The live reservations are in fleetcore's memory, mirrored to Redis
for the screens and for a fleetcore that takes over (apps.traffic.manager); these tables keep the audit copy
of exclusive locks and every deadlock, for the KPIs of FMS spec 14.2 (wait time at locks, deadlock
resolutions per day). Times are the FMS clock's."""
from django.db import models

from apps.map.models import MapVersion
from apps.robot.models import Robot


class TrafficLock(models.Model):
    """An exclusive lock a robot held: a narrow corridor (doors and lifts come with their integrations)."""
    map_version = models.ForeignKey(MapVersion, on_delete=models.PROTECT, related_name='+')
    resource = models.CharField(max_length=200, help_text='What was locked, e.g. "corridor c0 (WC, K1, K2, EC)".')
    robot = models.ForeignKey(Robot, on_delete=models.PROTECT, related_name='traffic_locks')
    requested_at = models.DateTimeField(help_text='When the robot began to wait for it.')
    granted_at = models.DateTimeField()
    released_at = models.DateTimeField(null=True, blank=True)
    waited_s = models.FloatField(default=0)

    class Meta:
        db_table = 'traffic_lock'
        ordering = ['-granted_at', '-id']

    def __str__(self):
        return f'{self.resource} held by {self.robot_id}'


class Deadlock(models.Model):
    """Robots waiting on one another in a loop (FMS-TRF-03), and how it was broken."""

    class Action(models.TextChoices):
        PASSING_PLACE = 'passing_place', 'Sent to a passing place'
        BACK_OFF = 'back_off', 'Backed off along its path'
        UNRESOLVED = 'unresolved', 'Not resolved yet'

    map_version = models.ForeignKey(MapVersion, on_delete=models.PROTECT, related_name='+')
    detected_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    robots = models.JSONField(help_text='The robots in the loop, by serial.')
    victim = models.ForeignKey(Robot, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                               help_text='The robot that moved aside.')
    action = models.CharField(max_length=20, choices=Action.choices)
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'traffic_deadlock'
        ordering = ['-detected_at', '-id']

    def __str__(self):
        return f'Deadlock {self.pk} ({self.action})'
