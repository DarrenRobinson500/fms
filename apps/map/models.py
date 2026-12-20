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
    # The stations robots dock at, as they stood when this version was published (ICD Draft 3: name, kind, node,
    # docking pose). Stations are not versioned, so they are fixed here: what robots receive must match the hash.
    # None: published before stations were sent to robots (hashed without them).
    stations = models.JSONField(null=True, blank=True)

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
        NO_CAMERA = 'no_camera', 'No camera pictures'   # ICD Draft 6, Camera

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
    sequence = models.PositiveIntegerField(default=1, help_text='Counts every move of the pointer, rollbacks '
                                           'included: robots refuse a map package whose sequence is not newer '
                                           'than the last they took (build spec section 8, rule 6).')

    class Meta:
        db_table = 'map_current'

    def __str__(self):
        return f'{self.floor}: {self.version}'


class FloorPlan(models.Model):
    """A picture of a floor (an architect's plan, say) shown behind its stations, route graph and zones. For people
    only: robots never receive it, it is in no map version or hash, and it may be changed whatever is published.
    (The occupancy grid is the robots' own map: text and furniture drawn on a plan would be walls in it.)

    The alignment says where the picture is in the site frame: how big a pixel is, where its top-left corner is,
    and how far it is turned (anticlockwise). It is empty until someone gives the picture's size, on the Sites page.
    The picture is in the row, as documents' pictures are, so it goes wherever the database goes."""
    floor = models.OneToOneField(Floor, on_delete=models.CASCADE, related_name='plan')
    data = models.BinaryField()
    content_type = models.CharField(max_length=50)
    name = models.CharField(max_length=255, blank=True, help_text='The file it came from.')
    sha256 = models.CharField(max_length=64)
    width_px = models.PositiveIntegerField()
    height_px = models.PositiveIntegerField()
    m_per_px = models.FloatField(null=True, blank=True)
    x_m = models.FloatField(null=True, blank=True)
    y_m = models.FloatField(null=True, blank=True)
    theta_rad = models.FloatField(null=True, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'map_floor_plan'
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(m_per_px__isnull=True, x_m__isnull=True, y_m__isnull=True, theta_rad__isnull=True)
                           | models.Q(m_per_px__gt=0, x_m__isnull=False, y_m__isnull=False, theta_rad__isnull=False)),
                name='map_floor_plan_aligned_or_not'),
        ]

    def __str__(self):
        return f'Plan of {self.floor}'


class MapScan(models.Model):
    """A robot scanning a floor for a draft version (ICD Draft 4, Maps: Scanning a floor; apps.map.scans). The FMS
    starts and stops it and follows it; it never steers the robot, which explores by itself or is driven with a
    joystick, with a person always with it. The grid the robot uploads at the end goes into the draft."""

    class Mode(models.TextChoices):
        EXPLORE = 'explore', 'Explores by itself'
        DRIVE = 'drive', 'Driven with the joystick'

    class Status(models.TextChoices):
        STARTING = 'starting', 'Starting'      # startMapping sent, not yet RUNNING
        RUNNING = 'running', 'Scanning'
        SAVING = 'saving', 'Saving'            # stopMapping (keep) sent: waiting for the upload
        DONE = 'done', 'Done'                  # the grid is in the draft
        DISCARDED = 'discarded', 'Thrown away'
        FAILED = 'failed', 'Failed'

    OPEN = ('starting', 'running', 'saving')

    scan_id = models.CharField(max_length=64, unique=True, help_text='The scanId the robot is sent; also its upload URL.')
    floor = models.ForeignKey(Floor, on_delete=models.PROTECT, related_name='scans')
    version = models.ForeignKey(MapVersion, on_delete=models.CASCADE, related_name='scans',
                                help_text='The draft the grid goes into.')
    robot = models.ForeignKey('robot.Robot', on_delete=models.PROTECT, related_name='scans')
    mode = models.CharField(max_length=10, choices=Mode.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.STARTING)
    # Where the robot stood, on the floor plan, sent as startMapping's x, y and theta (None: not given).
    start_x_m = models.FloatField(null=True, blank=True)
    start_y_m = models.FloatField(null=True, blank=True)
    start_theta_rad = models.FloatField(null=True, blank=True)
    # The robot's last word on it (state's scan entry).
    phase = models.CharField(max_length=20, blank=True)
    area_m2 = models.FloatField(null=True, blank=True)
    distance_m = models.FloatField(null=True, blank=True)
    frontiers = models.IntegerField(null=True, blank=True)
    # The last goal a person sent from the live view (exploreToward or returnToStart, ICD Draft 6): {action_id, type,
    # x, y (exploreToward), asked_at, and once the robot has answered it, status FINISHED or FAILED and why}. {}: none.
    goal = models.JSONField(default=dict, blank=True)
    # Where it went, with the Wi-Fi signal there when the robot reports it: [[seconds from start, x, y, rssi_dbm]].
    trail = models.JSONField(default=list, blank=True)
    pose_graph = models.BinaryField(blank=True, default=b'', help_text="slam_toolbox's saved pose graph, as uploaded.")
    # A re-scan (ICD Draft 6): the robot starts localised on the floor's current map, and its grid is compared with
    # that map instead of going into the draft (apps.map.compare). None: a first scan, from scratch.
    from_map = models.ForeignKey(MapVersion, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                 help_text='The published map a re-scan started from (startMapping fromMap).')
    grid_png = models.BinaryField(blank=True, default=b'', help_text="A re-scan's uploaded grid, normalised.")
    grid_meta = models.JSONField(default=dict, blank=True, help_text="Its resolution, origin, size and sha256.")
    differences = models.JSONField(default=list, blank=True,
                                   help_text='What the re-scan found changed, each with its cells and decision.')
    comparison = models.JSONField(default=dict, blank=True,
                                  help_text='Area compared, area new to the map, and the grid last written into the '
                                            'draft from the accepted differences.')
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    started_at = models.DateTimeField()
    stopped_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    ended_at = models.DateTimeField(null=True, blank=True)
    why = models.TextField(blank=True, help_text='Why it failed or ended, in the robot\'s words where it gave them.')

    class Meta:
        db_table = 'map_scan'
        ordering = ['-started_at']
        constraints = [
            models.UniqueConstraint(fields=['floor'], condition=models.Q(status__in=('starting', 'running', 'saving')),
                                    name='map_scan_one_open_per_floor'),
            models.UniqueConstraint(fields=['robot'], condition=models.Q(status__in=('starting', 'running', 'saving')),
                                    name='map_scan_one_open_per_robot'),
        ]

    def __str__(self):
        return f'Scan {self.scan_id[:8]} of {self.floor} by {self.robot}'

    @property
    def is_open(self):
        return self.status in self.OPEN


class MapChange(models.Model):
    """Something robots saw that differs from the published map (FMS spec 5.2): reports from robots clustered by
    where they are, counted in passes and classified by how long they persist. Written by fleetcore only
    (apps.map.changes), and decided on by people (apps.map.change_services)."""

    class Kind(models.TextChoices):
        OBSTACLE = 'obstacle', 'Obstacle'
        FREE_SPACE = 'free_space', 'Free space'
        LOCALISATION = 'localisation', 'Localisation'
        HAZARD = 'hazard', 'Hazard'

    class Class(models.TextChoices):
        PENDING = 'pending', 'Not yet classified'
        TRANSIENT = 'transient', 'Transient'
        SEMI_STATIC = 'semi_static', 'Semi-static'
        STATIC = 'static', 'Static change'
        LOCALISATION = 'localisation', 'Localisation degradation'
        HAZARD = 'hazard', 'Hazard'

    class Status(models.TextChoices):
        WATCHING = 'watching', 'Watching'        # seen, not (yet) acted on
        BLOCKING = 'blocking', 'Blocking'        # edges blocked in the dynamic layer
        PROPOSED = 'proposed', 'Proposed'        # a static change waiting for a person
        APPROVED = 'approved', 'Approved'        # in a published version
        REJECTED = 'rejected', 'Rejected'       # the map stays as it is; still blocking until seen clear
        CLEARED = 'cleared', 'Cleared'           # seen clear, or cleared by a person
        IGNORED = 'ignored', 'Ignored'           # transient: never re-observed

    OPEN = ('watching', 'blocking', 'proposed', 'rejected')   # watched by fleetcore

    floor = models.ForeignKey(Floor, on_delete=models.PROTECT, related_name='map_changes')
    version = models.ForeignKey(MapVersion, on_delete=models.PROTECT, related_name='changes_seen',
                                help_text='The version robots were on when it was first seen.')
    kind = models.CharField(max_length=20, choices=Kind.choices)
    klass = models.CharField('class', max_length=20, choices=Class.choices, default=Class.PENDING)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WATCHING)
    x_m = models.FloatField()
    y_m = models.FloatField()
    radius_m = models.FloatField(default=0.3)
    edges = models.JSONField(default=list, blank=True, help_text='[[from, to], ...] node keys it blocks.')
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    sightings = models.PositiveIntegerField(default=0)
    passes = models.PositiveIntegerField(default=0)
    robots = models.JSONField(default=list, blank=True, help_text='Serials of the robots that saw it.')
    proposed_at = models.DateTimeField(null=True, blank=True)
    published = models.ForeignKey(MapVersion, null=True, blank=True, on_delete=models.PROTECT, related_name='changes',
                                  help_text='The version it was approved into.')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(blank=True, help_text='Why it was decided, cleared or ignored.')

    class Meta:
        db_table = 'map_change'
        ordering = ['-last_seen']
        indexes = [models.Index(fields=['floor', 'status'], name='map_change_floor_status_idx')]

    def __str__(self):
        return f'Map change {self.pk}: {self.get_klass_display()} at ({self.x_m:.1f}, {self.y_m:.1f})'

    @property
    def is_open(self):
        return self.status in self.OPEN


class MapChangePass(models.Model):
    """One robot's sightings of a change on one pass by (sightings no more than a pass gap apart): the
    evidence shown with a proposal (FMS-MCH-02)."""
    change = models.ForeignKey(MapChange, on_delete=models.CASCADE, related_name='evidence')
    robot = models.CharField(max_length=100, help_text='Serial.')
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField()
    sightings = models.PositiveIntegerField(default=1)
    x_m = models.FloatField(help_text='Mean of the pass.')
    y_m = models.FloatField()
    confidence = models.FloatField(default=0)

    class Meta:
        db_table = 'map_change_pass'
        ordering = ['change_id', 'started_at']


class MapEdgeSeen(models.Model):
    """When a robot last had an edge in view (FMS-MCH-05). Keyed by node keys, which drafts keep, so it
    carries over from version to version."""
    floor = models.ForeignKey(Floor, on_delete=models.CASCADE, related_name='+')
    a = models.CharField(max_length=50)
    b = models.CharField(max_length=50)
    seen_at = models.DateTimeField()

    class Meta:
        db_table = 'map_edge_seen'
        constraints = [models.UniqueConstraint(fields=['floor', 'a', 'b'], name='map_edge_seen_unique')]
