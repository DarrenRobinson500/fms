import math

from rest_framework import serializers

from .models import Floor, Site, Station


class SiteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Site
        fields = ['id', 'name', 'time_zone', 'confirm_timeout_s', 'camera_on_blocked', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


class FloorSerializer(serializers.ModelSerializer):
    station_count = serializers.SerializerMethodField()
    site_name = serializers.CharField(source='site.name', read_only=True)

    class Meta:
        model = Floor
        fields = ['id', 'site', 'site_name', 'name', 'level', 'station_count', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def get_station_count(self, floor):
        return floor.stations.count()

    def validate_site(self, site):
        # A floor stays on its site: its stations' coordinates are in that site's frame.
        if self.instance is not None and site != self.instance.site:
            raise serializers.ValidationError('A floor cannot move to another site.')
        return site


class StationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Station
        fields = ['id', 'floor', 'name', 'kind', 'x_m', 'y_m', 'theta_rad', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def validate_theta_rad(self, value):
        if not -math.pi <= value <= math.pi:
            raise serializers.ValidationError('Heading must be between -pi and pi radians.')
        return value

    def validate_floor(self, floor):
        if self.instance is not None and floor != self.instance.floor:
            raise serializers.ValidationError('A station cannot move to another floor; add a new one instead.')
        return floor

    def validate(self, data):
        for field in ('x_m', 'y_m'):
            if field in data and not math.isfinite(data[field]):
                raise serializers.ValidationError({field: ['Must be a finite number of metres.']})
        return data
