from rest_framework import serializers

from .models import RobotModel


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
