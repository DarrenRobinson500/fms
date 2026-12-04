from rest_framework import serializers

from .models import Robot, RobotEvent, RobotModel


class RobotModelSerializer(serializers.ModelSerializer):
    class Meta:
        model = RobotModel
        fields = ['id', 'name', 'footprint_length_m', 'footprint_width_m', 'max_speed_mps', 'payload_kg',
                  'min_run_width_m', 'max_gap_m', 'max_step_m', 'max_slope_deg', 'docking_precision_m',
                  'capabilities', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def validate(self, data):
        for field in ('footprint_length_m', 'footprint_width_m', 'max_speed_mps', 'min_run_width_m'):
            if field in data and data[field] <= 0:
                raise serializers.ValidationError({field: ['Must be more than zero.']})
        for field in ('payload_kg', 'max_gap_m', 'max_step_m', 'max_slope_deg', 'docking_precision_m'):
            if field in data and data[field] < 0:
                raise serializers.ValidationError({field: ['Cannot be negative.']})
        width = data.get('footprint_width_m', getattr(self.instance, 'footprint_width_m', None))
        run = data.get('min_run_width_m', getattr(self.instance, 'min_run_width_m', None))
        if width and run and run < width:
            raise serializers.ValidationError({'min_run_width_m': ['Cannot be narrower than the robot itself.']})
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
