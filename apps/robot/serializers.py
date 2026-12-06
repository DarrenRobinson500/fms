from rest_framework import serializers

from .models import Robot, RobotEvent, RobotModel


THRESHOLDS = ('charge_opportunistic_pct', 'charge_must_pct', 'charge_critical_pct', 'charge_reserve_pct')
ENERGY_FIELDS = ('battery_capacity_wh', 'power_idle_w', 'power_drive_w', 'power_lamp_w', 'charge_power_w', *THRESHOLDS)


class RobotModelSerializer(serializers.ModelSerializer):
    class Meta:
        model = RobotModel
        fields = ['id', 'name', 'footprint_length_m', 'footprint_width_m', 'max_speed_mps', 'payload_kg',
                  'compartments', 'compartments_lock',
                  'min_run_width_m', 'max_gap_m', 'max_step_m', 'max_slope_deg', 'docking_precision_m', 'sensor_range_m',
                  'capabilities', *ENERGY_FIELDS, 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def validate(self, data):
        for field in ('footprint_length_m', 'footprint_width_m', 'max_speed_mps', 'min_run_width_m',
                      'battery_capacity_wh', 'charge_power_w'):
            if field in data and data[field] <= 0:
                raise serializers.ValidationError({field: ['Must be more than zero.']})
        for field in ('payload_kg', 'max_gap_m', 'max_step_m', 'max_slope_deg', 'docking_precision_m', 'sensor_range_m',
                      'power_idle_w', 'power_drive_w', 'power_lamp_w'):
            if field in data and data[field] < 0:
                raise serializers.ValidationError({field: ['Cannot be negative.']})
        if 'compartments' in data and data['compartments'] < 1:
            raise serializers.ValidationError({'compartments': ['At least one.']})
        width = data.get('footprint_width_m', getattr(self.instance, 'footprint_width_m', None))
        run = data.get('min_run_width_m', getattr(self.instance, 'min_run_width_m', None))
        if width and run and run < width:
            raise serializers.ValidationError({'min_run_width_m': ['Cannot be narrower than the robot itself.']})
        pct = {f: data.get(f, getattr(self.instance, f, RobotModel._meta.get_field(f).default)) for f in THRESHOLDS}
        for field, value in pct.items():
            if not 0 <= value <= 100:
                raise serializers.ValidationError({field: ['Must be between 0 and 100.']})
        if not pct['charge_critical_pct'] <= pct['charge_must_pct'] <= pct['charge_opportunistic_pct']:
            raise serializers.ValidationError({'charge_must_pct': [
                'The levels must go critical, then must charge, then opportunistic, from low to high.']})
        return data


class RobotSerializer(serializers.ModelSerializer):
    model_name = serializers.CharField(source='model.name', read_only=True)

    class Meta:
        model = Robot
        fields = ['id', 'name', 'manufacturer', 'serial', 'model', 'model_name', 'is_virtual', 'status',
                  'current_map_version', 'created_at', 'updated_at']
        read_only_fields = ['status', 'current_map_version', 'created_at', 'updated_at']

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
