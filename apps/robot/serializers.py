from rest_framework import serializers

from apps.site import scope

from .models import Robot, RobotEvent, RobotModel


THRESHOLDS = ('charge_opportunistic_pct', 'charge_must_pct', 'charge_critical_pct', 'charge_reserve_pct')
ENERGY_FIELDS = ('battery_capacity_wh', 'power_idle_w', 'power_drive_w', 'power_lamp_w', 'charge_power_w', *THRESHOLDS)


class RobotModelSerializer(serializers.ModelSerializer):
    class Meta:
        model = RobotModel
        fields = ['id', 'key', 'name', 'footprint_length_m', 'footprint_width_m', 'max_speed_mps', 'payload_kg',
                  'compartments', 'compartments_lock',
                  'min_run_width_m', 'max_gap_m', 'max_step_m', 'max_slope_deg', 'docking_precision_m', 'sensor_range_m',
                  'capabilities', 'accel_mps2', 'turn_rate_rps', 'lamp_irradiance_w_m2', *ENERGY_FIELDS,
                  'created_at', 'updated_at']
        read_only_fields = fields   # each is its document's latest published version (CONVENTIONS 159)


class RobotSerializer(serializers.ModelSerializer):
    model_name = serializers.CharField(source='model.name', read_only=True)
    floor = serializers.SerializerMethodField()

    class Meta:
        model = Robot
        fields = ['id', 'name', 'manufacturer', 'serial', 'model', 'model_name', 'is_virtual', 'status',
                  'current_map_version', 'floor', 'created_at', 'updated_at']
        read_only_fields = ['status', 'current_map_version', 'created_at', 'updated_at']

    def get_floor(self, robot):
        """The floor of the map version the robot runs on (the Sites page lists a site's robots by it), or None."""
        return scope.robot_floor(robot)

    def validate(self, data):
        for field in ('manufacturer', 'serial'):
            value = data.get(field)
            if value is not None and (not value.strip() or any(c in value for c in '/+#')):
                raise serializers.ValidationError({field: ['Cannot be empty or contain / + or # (it is part of an MQTT topic).']})
        manufacturer = data.get('manufacturer', getattr(self.instance, 'manufacturer', None))
        serial = data.get('serial', getattr(self.instance, 'serial', None))
        clash = Robot.objects.filter(manufacturer=manufacturer, serial=serial)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError({'serial': ['A robot with this manufacturer and serial is already registered.']})
        return data


class RobotEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = RobotEvent
        fields = ['id', 'robot', 'at', 'kind', 'payload']
