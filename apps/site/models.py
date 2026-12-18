"""Sites, floors and stations (FMS spec section 3, semantic layer). Records are changed, never deleted:
missions and maps will point at them, so a station no longer used is made inactive instead.

Coordinates are in the floor's site-fixed frame (FMS-MAP-05), in metres, with headings in radians."""
import math
from zoneinfo import available_timezones

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


def validate_time_zone(value):
    if value not in available_timezones():
        raise ValidationError(f'{value} is not a known time zone (for example Australia/Sydney).')


class Site(models.Model):
    """One site the fleet works on. The FMS runs one site per server pair; the table allows more."""
    name = models.CharField(max_length=200, unique=True)
    time_zone = models.CharField(max_length=64, default='Australia/Sydney', validators=[validate_time_zone])
    is_simulated = models.BooleanField(default=False, help_text='Made by the simulator for a scenario. The '
                                       'simulator changes only sites it made (apps.sim.setup).')
    camera_on_blocked = models.BooleanField(
        default=False, help_text='A robot that reports itself blocked or stuck sends a picture from its camera by '
        'itself (ICD Draft 6, Camera; DOC-0014: decided site by site).')
    confirm_timeout_s = models.PositiveIntegerField(
        default=300, validators=[MinValueValidator(10), MaxValueValidator(3600)],
        help_text='How long a robot waits at a pick or drop for someone to press its confirm button (ICD).')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'site_site'
        ordering = ['name']

    def __str__(self):
        return self.name


class Floor(models.Model):
    """A floor of a site. `level` orders floors (0 ground, -1 basement) and is unique within the site; lifts
    link floors from S2 (FMS-MAP-03)."""
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name='floors')
    name = models.CharField(max_length=100)
    level = models.IntegerField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'site_floor'
        ordering = ['site__name', 'level']
        constraints = [
            models.UniqueConstraint(fields=['site', 'name'], name='site_floor_name_unique'),
            models.UniqueConstraint(fields=['site', 'level'], name='site_floor_level_unique'),
        ]

    def __str__(self):
        return f'{self.site.name} / {self.name}'


class Station(models.Model):
    """A named place robots go to: where loads are picked up or dropped off, where robots charge, park or
    swap modules. Its kind decides which missions may use it. Its pose is where a robot stops to use it.
    Linked to a route-graph node of each map version from S2."""

    class Kind(models.TextChoices):
        PICKUP = 'pickup', 'Pickup'
        DROPOFF = 'dropoff', 'Drop-off'
        CHARGER = 'charger', 'Charger'
        PARKING = 'parking', 'Parking'
        SWAP = 'swap', 'Swap station'

    floor = models.ForeignKey(Floor, on_delete=models.PROTECT, related_name='stations')
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    x_m = models.FloatField(help_text='Metres east in the site frame.')
    y_m = models.FloatField(help_text='Metres north in the site frame.')
    theta_rad = models.FloatField(default=0.0, help_text='Heading a robot faces at the station, radians, -pi to pi.')
    is_active = models.BooleanField(default=True, help_text='Inactive stations take no new missions.')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'site_station'
        ordering = ['floor__site__name', 'floor__level', 'name']
        constraints = [
            models.UniqueConstraint(fields=['floor', 'name'], name='site_station_name_unique'),
            models.CheckConstraint(condition=models.Q(theta_rad__gte=-math.pi) & models.Q(theta_rad__lte=math.pi),
                                   name='site_station_theta_range'),
        ]

    def __str__(self):
        return f'{self.floor} / {self.name}'
