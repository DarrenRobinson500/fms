"""Versioned maps (FMS spec sections 3 and 5): per floor, an occupancy grid with a route graph (nodes and
edges) and zones on top.

A version starts as a draft, is edited, checked and published. Once published it never changes
(FMS-MAP-01): the models refuse it and Postgres triggers (migration 0001) refuse it from anywhere else.
Which published version robots use is the floor's MapCurrent pointer: publishing moves it to the new
version, and rolling back moves it to an earlier one (FMS-MAP-04), so no published version is touched.

Coordinates are metres in the floor's site-fixed frame (FMS-MAP-05)."""
from django.conf import settings
from django.db import models

from apps.site.models import Floor, Station


class MapLocked(Exception):
    """Raised on any attempt to change a published map version or anything in it."""


class MapVersion(models.Model):

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PUBLISHED = 'published', 'Published'

    floor = models.ForeignKey(Floor, on_delete=models.PROTECT, related_name='map_versions')
    # Given at publishing, increasing per floor, so published versions are numbered without gaps.
    number = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    based_on = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='drafts',
                                 help_text='The version this draft was copied from.')
    reason = models.TextField(blank=True, help_text='Why this version exists (FMS-MAP-01 attribution).')
    # The occupancy grid, stored normalised as an 8-bit PNG: 0 occupied, 254 free, 205 unknown (ROS map_server
    # values), row 0 at the top. Origin is the bottom-left cell's position in the site frame.
    grid_image = models.FileField(upload_to='maps/grids/', blank=True)
    grid_yaml = models.TextField(blank=True, help_text='The YAML the grid was imported with, as received.')
    grid_sha256 = models.CharField(max_length=64, blank=True)
    resolution_m = models.FloatField(null=True, blank=True, help_text='Metres per cell.')
    origin_x_m = models.FloatField(default=0.0)
    origin_y_m = models.FloatField(default=0.0)
    origin_theta_rad = models.FloatField(default=0.0)
    width_cells = models.PositiveIntegerField(default=0)
    height_cells = models.PositiveIntegerField(default=0)
    # Everyone who changed this draft. A zone change needs someone else to publish it (FMS-SAF-10).
    editors = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='+')
    published_at = models.DateTimeField(null=True, blank=True)
    # Fingerprint of everything robots receive (grid and graph export); the package's signature comes with S3.
    content_sha256 = models.CharField(max_length=64, blank=True)

    @property
    def vda_map_id(self):
        """The mapId robots and orders use for this version: floor and version number (published only)."""
        return f'floor{self.floor_id}-v{self.number}'

    class Meta:
        db_table = 'map_version'
        ordering = ['floor_id', '-number', '-created_at']
        constraints = [
            models.UniqueConstraint(fields=['floor', 'number'], name='map_version_number_unique'),
            models.CheckConstraint(
                condition=models.Q(status='draft') | models.Q(number__isnull=False, published_at__isnull=False),
                name='map_version_published_has_number'),
        ]

    def __str__(self):
        label = f'v{self.number}' if self.number else f'draft {self.pk}'
        return f'{self.floor} {label}'

    @property
    def is_published(self):
        return self.status == self.Status.PUBLISHED

    def _published_in_db(self):
        return (self.pk is not None and
                MapVersion.objects.filter(pk=self.pk, status=self.Status.PUBLISHED).exists())

    def save(self, *args, **kwargs):
        if self._published_in_db():
            raise MapLocked(f'{self} is published and cannot change.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self._published_in_db():
            raise MapLocked(f'{self} is published and cannot be removed.')
        return super().delete(*args, **kwargs)


class DraftOnly(models.Model):
    """Nodes, edges and zones: changeable only while their version is a draft."""

    class Meta:
        abstract = True

    def _check_draft(self):
        if MapVersion.objects.filter(pk=self.version_id, status=MapVersion.Status.PUBLISHED).exists():
            raise MapLocked('This map version is published and cannot change.')

    def save(self, *args, **kwargs):
        self._check_draft()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._check_draft()
        return super().delete(*args, **kwargs)


class MapNode(DraftOnly):
    """A route-graph vertex. `key` is a short name kept from version to version (so changes can be compared
    and robots can follow a node across versions). A node may be where a station is used."""

    class Kind(models.TextChoices):
        WAYPOINT = 'waypoint', 'Waypoint'
        STATION = 'station', 'Station'
        PASSING = 'passing', 'Passing place'
        DOOR = 'door', 'Door'
        LIFT = 'lift', 'Lift'

    version = models.ForeignKey(MapVersion, on_delete=models.CASCADE, related_name='nodes')
    key = models.CharField(max_length=50)
    x_m = models.FloatField()
    y_m = models.FloatField()
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.WAYPOINT)
    station = models.ForeignKey(Station, null=True, blank=True, on_delete=models.PROTECT, related_name='map_nodes')

    class Meta:
        db_table = 'map_node'
        ordering = ['version_id', 'key']
        constraints = [
            models.UniqueConstraint(fields=['version', 'key'], name='map_node_key_unique'),
            models.UniqueConstraint(fields=['version', 'station'], name='map_node_station_unique'),
        ]

    def __str__(self):
        return f'{self.key} ({self.x_m:.2f}, {self.y_m:.2f})'


class MapEdge(DraftOnly):
    """A route-graph segment robots may drive. Both ways unless `one_way` (then from -> to only). `width_m`
    is the usable width, compared with each robot model's minimum run width (FMS-MAP-06)."""
    version = models.ForeignKey(MapVersion, on_delete=models.CASCADE, related_name='edges')
    from_node = models.ForeignKey(MapNode, on_delete=models.CASCADE, related_name='edges_out')
    to_node = models.ForeignKey(MapNode, on_delete=models.CASCADE, related_name='edges_in')
    length_m = models.FloatField(help_text='Set from the two nodes.')
    max_speed_mps = models.FloatField(default=1.0)
    width_m = models.FloatField()
    one_way = models.BooleanField(default=False)

    class Meta:
        db_table = 'map_edge'
        ordering = ['version_id', 'id']
        constraints = [
            models.UniqueConstraint(fields=['version', 'from_node', 'to_node'], name='map_edge_unique'),
            models.CheckConstraint(condition=~models.Q(from_node=models.F('to_node')), name='map_edge_not_loop'),
            models.CheckConstraint(condition=models.Q(width_m__gt=0, max_speed_mps__gt=0), name='map_edge_positive'),
        ]

    def __str__(self):
        arrow = '->' if self.one_way else '<->'
        return f'{self.from_node.key} {arrow} {self.to_node.key}'


class MapZone(DraftOnly):
    """A polygon with a rule (FMS spec section 3, rules layer). `polygon` is a GeoJSON Polygon in the site frame;
    `parameters` holds the rule's settings, such as {"max_speed_mps": 0.5} for a slow zone."""

    class Kind(models.TextChoices):
        KEEP_OUT = 'keep_out', 'Keep out'
        SLOW = 'slow', 'Slow'
        ONE_WAY = 'one_way', 'One way'
        NO_STOP = 'no_stop', 'No stopping'
        UV_PERMITTED = 'uv_permitted', 'UV permitted'
        UV_PROHIBITED = 'uv_prohibited', 'UV prohibited'

    version = models.ForeignKey(MapVersion, on_delete=models.CASCADE, related_name='zones')
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    polygon = models.JSONField()
    parameters = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'map_zone'
        ordering = ['version_id', 'name']
        constraints = [models.UniqueConstraint(fields=['version', 'name'], name='map_zone_name_unique')]

    def __str__(self):
        return f'{self.name} ({self.kind})'


class MapCurrent(models.Model):
    """Which published version a floor runs on. Moved by publishing and by rollback; each move is audited."""
    floor = models.OneToOneField(Floor, on_delete=models.PROTECT, related_name='current_map')
    version = models.ForeignKey(MapVersion, on_delete=models.PROTECT, related_name='+')
    since = models.DateTimeField()
    set_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        db_table = 'map_current'

    def __str__(self):
        return f'{self.floor}: {self.version}'
