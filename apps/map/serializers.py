import math

from django.db.models import Max
from rest_framework import serializers

from .graph import polygon_problem, zone_parameters_problem
from .models import FloorPlan, MapChange, MapChangePass, MapCurrent, MapEdge, MapNode, MapScan, MapVersion, MapZone


def _person(user):
    return user.email if user else None


class MapVersionSerializer(serializers.ModelSerializer):
    created_by = serializers.SerializerMethodField()
    published_by = serializers.SerializerMethodField()
    editors = serializers.SerializerMethodField()
    is_current = serializers.SerializerMethodField()
    node_count = serializers.SerializerMethodField()
    edge_count = serializers.SerializerMethodField()
    zone_count = serializers.SerializerMethodField()
    next_number = serializers.SerializerMethodField()

    class Meta:
        model = MapVersion
        fields = ['id', 'floor', 'number', 'status', 'based_on', 'reason', 'grid_sha256', 'resolution_m',
                  'origin_x_m', 'origin_y_m', 'origin_theta_rad', 'width_cells', 'height_cells', 'created_by',
                  'created_at', 'updated_at', 'published_by', 'published_at', 'content_sha256', 'editors',
                  'is_current', 'node_count', 'edge_count', 'zone_count', 'next_number']
        read_only_fields = [f for f in fields if f != 'reason']

    def get_next_number(self, v):
        """A draft's number if it were published now (the Sites page calls it Draft v10); None once published."""
        if v.status != MapVersion.Status.DRAFT:
            return None
        top = MapVersion.objects.filter(floor_id=v.floor_id, number__isnull=False).aggregate(n=Max('number'))['n']
        return (top or 0) + 1

    def get_created_by(self, v):
        return _person(v.created_by)

    def get_published_by(self, v):
        return _person(v.published_by)

    def get_editors(self, v):
        return sorted(u.email for u in v.editors.all())

    def get_is_current(self, v):
        return MapCurrent.objects.filter(version=v).exists()

    def get_node_count(self, v):
        return v.nodes.count()

    def get_edge_count(self, v):
        return v.edges.count()

    def get_zone_count(self, v):
        return v.zones.count()


class FloorPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = FloorPlan
        fields = ['floor', 'name', 'sha256', 'width_px', 'height_px', 'm_per_px', 'x_m', 'y_m', 'theta_rad', 'updated_at']
        read_only_fields = fields


class PlanAlignmentSerializer(serializers.Serializer):
    """Where a floor plan is in the site frame (models.FloorPlan): all of it, every time."""
    m_per_px = serializers.FloatField()
    x_m = serializers.FloatField()
    y_m = serializers.FloatField()
    theta_rad = serializers.FloatField(min_value=-math.pi, max_value=math.pi)

    def validate(self, data):
        if not all(math.isfinite(v) for v in data.values()):
            raise serializers.ValidationError('The alignment must be finite numbers.')
        if data['m_per_px'] <= 0:
            raise serializers.ValidationError({'m_per_px': ['Must be more than 0.']})
        return data


class GridUploadSerializer(serializers.Serializer):
    yaml = serializers.FileField()
    image = serializers.FileField()
    reason = serializers.CharField(required=False, allow_blank=True, default='')


class MapNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = MapNode
        fields = ['id', 'key', 'x_m', 'y_m', 'kind', 'station']

    def validate(self, data):
        version = self.context['version']
        for field in ('x_m', 'y_m'):
            if field in data and not math.isfinite(data[field]):
                raise serializers.ValidationError({field: ['Must be a finite number of metres.']})
        station = data.get('station')
        if station is not None and station.floor_id != version.floor_id:
            raise serializers.ValidationError({'station': ['That station is on another floor.']})
        key = data.get('key')
        if key is not None:
            clash = version.nodes.filter(key=key)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError({'key': ['Another node in this version has that key.']})
        if station is not None:
            clash = version.nodes.filter(station=station)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError({'station': ['That station already has a node.']})
        return data


class MapEdgeSerializer(serializers.ModelSerializer):
    class Meta:
        model = MapEdge
        fields = ['id', 'from_node', 'to_node', 'length_m', 'max_speed_mps', 'width_m', 'one_way']
        read_only_fields = ['length_m']

    def validate(self, data):
        version = self.context['version']
        a = data.get('from_node', getattr(self.instance, 'from_node', None))
        b = data.get('to_node', getattr(self.instance, 'to_node', None))
        for node in (a, b):
            if node is not None and node.version_id != version.pk:
                raise serializers.ValidationError('Both nodes must be in this version.')
        if a is not None and a == b:
            raise serializers.ValidationError('An edge must join two different nodes.')
        for field in ('width_m', 'max_speed_mps'):
            if field in data and not (math.isfinite(data[field]) and data[field] > 0):
                raise serializers.ValidationError({field: ['Must be more than zero.']})
        clash = version.edges.filter(from_node=a, to_node=b)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError('There is already an edge between those nodes in that direction.')
        data['length_m'] = math.hypot(b.x_m - a.x_m, b.y_m - a.y_m)
        return data


class MapZoneSerializer(serializers.ModelSerializer):
    class Meta:
        model = MapZone
        fields = ['id', 'name', 'kind', 'polygon', 'parameters']

    def validate(self, data):
        version = self.context['version']
        if 'polygon' in data:
            bad = polygon_problem(data['polygon'])
            if bad:
                raise serializers.ValidationError({'polygon': [f'The polygon {bad}.']})
        kind = data.get('kind', getattr(self.instance, 'kind', None))
        parameters = data.get('parameters', getattr(self.instance, 'parameters', {}))
        bad = zone_parameters_problem(kind, parameters)
        if bad:
            raise serializers.ValidationError({'parameters': [bad[0].upper() + bad[1:] + '.']})
        name = data.get('name')
        if name is not None:
            clash = version.zones.filter(name=name)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError({'name': ['Another zone in this version has that name.']})
        return data


class MapCurrentSerializer(serializers.ModelSerializer):
    set_by = serializers.SerializerMethodField()
    version = MapVersionSerializer()

    class Meta:
        model = MapCurrent
        fields = ['floor', 'version', 'since', 'set_by', 'sequence']

    def get_set_by(self, c):
        return _person(c.set_by)


class MapChangePassSerializer(serializers.ModelSerializer):
    class Meta:
        model = MapChangePass
        fields = ['robot', 'started_at', 'ended_at', 'sightings', 'x_m', 'y_m', 'confidence']


class MapChangeSerializer(serializers.ModelSerializer):
    floor_name = serializers.CharField(source='floor.name', read_only=True)
    published_number = serializers.IntegerField(source='published.number', read_only=True, default=None)
    decided_by_name = serializers.SerializerMethodField()

    class Meta:
        model = MapChange
        fields = ['id', 'floor', 'floor_name', 'version', 'kind', 'klass', 'status', 'x_m', 'y_m', 'radius_m', 'edges',
                  'first_seen', 'last_seen', 'sightings', 'passes', 'robots', 'proposed_at', 'published',
                  'published_number', 'decided_by', 'decided_by_name', 'decided_at', 'reason']
        read_only_fields = fields

    def get_decided_by_name(self, change):
        user = change.decided_by
        return (getattr(user, 'display_name', '') or user.get_username()) if user else None


class MapChangeDetailSerializer(MapChangeSerializer):
    evidence = MapChangePassSerializer(many=True, read_only=True)

    class Meta(MapChangeSerializer.Meta):
        fields = [*MapChangeSerializer.Meta.fields, 'evidence']
        read_only_fields = fields


class MapScanSerializer(serializers.ModelSerializer):
    """A scan of a floor (apps.map.scans), without its pose graph."""
    robot_name = serializers.CharField(source='robot.name', read_only=True)
    started_by = serializers.SerializerMethodField()
    stopped_by = serializers.SerializerMethodField()
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    has_pose_graph = serializers.SerializerMethodField()
    from_map = serializers.SerializerMethodField()
    differences = serializers.SerializerMethodField()
    differences_png = serializers.SerializerMethodField()

    class Meta:
        model = MapScan
        fields = ['id', 'scan_id', 'floor', 'version', 'robot', 'robot_name', 'mode', 'status', 'status_label',
                  'start_x_m', 'start_y_m', 'start_theta_rad', 'phase', 'area_m2', 'distance_m', 'frontiers', 'goal', 'trail',
                  'started_by', 'started_at', 'stopped_by', 'ended_at', 'why', 'has_pose_graph', 'from_map',
                  'differences', 'comparison', 'differences_png']
        read_only_fields = fields

    def get_from_map(self, s):
        """A re-scan's map: its version, mapId and grid placing (for drawing the differences over it)."""
        v = s.from_map
        if v is None:
            return None
        return {'id': v.pk, 'number': v.number, 'map_id': v.vda_map_id, 'resolution_m': v.resolution_m,
                'origin': [v.origin_x_m, v.origin_y_m, v.origin_theta_rad], 'width_cells': v.width_cells,
                'height_cells': v.height_cells}

    def get_differences(self, s):
        return [{k: v for k, v in d.items() if k != 'cells'} for d in s.differences]

    def get_differences_png(self, s):
        """The differences drawn on a clear picture the size of the map, base64 PNG (a finished re-scan only)."""
        if not (s.from_map_id and s.differences):
            return None
        import base64

        from .compare import overlay
        return base64.b64encode(overlay((s.from_map.height_cells, s.from_map.width_cells), s.differences)).decode()

    def get_started_by(self, s):
        return _person(s.started_by)

    def get_stopped_by(self, s):
        return _person(s.stopped_by)

    def get_has_pose_graph(self, s):
        return bool(s.pose_graph)


class ScanStartSerializer(serializers.Serializer):
    robot = serializers.IntegerField()
    mode = serializers.ChoiceField(choices=MapScan.Mode.choices)
    x_m = serializers.FloatField(required=False, allow_null=True, default=None)
    y_m = serializers.FloatField(required=False, allow_null=True, default=None)
    theta_rad = serializers.FloatField(required=False, allow_null=True, default=None)
    reason = serializers.CharField(required=False, allow_blank=True, default='')
    rescan = serializers.BooleanField(required=False, allow_null=True, default=None)

    def validate(self, data):
        given = [data[k] is not None for k in ('x_m', 'y_m', 'theta_rad')]
        if any(given) and not all(given):
            raise serializers.ValidationError('Give the starting pose in full (x, y and heading), or none of it.')
        return data


class ScanDecideSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)
    decision = serializers.ChoiceField(choices=['accepted', 'rejected', 'pending'])
    reason = serializers.CharField(required=False, allow_blank=True, default='')


class ScanGridUploadSerializer(serializers.Serializer):
    yaml = serializers.FileField()
    image = serializers.FileField()
    pose_graph = serializers.FileField(required=False)
