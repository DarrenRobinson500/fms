import math

from rest_framework import serializers

from .models import Alert


class AlertSerializer(serializers.ModelSerializer):
    robot_name = serializers.CharField(source='robot.name', default=None, read_only=True)
    acknowledged_by_name = serializers.SerializerMethodField()
    picture = serializers.SerializerMethodField()   # /api/fleet/robot-images/<id>/, or null

    class Meta:
        model = Alert
        fields = ['id', 'kind', 'severity', 'message', 'floor', 'robot', 'robot_name', 'mission', 'detail',
                  'raised_at', 'cleared_at', 'acknowledged_at', 'acknowledged_by_name', 'picture']

    def get_acknowledged_by_name(self, alert):
        user = alert.acknowledged_by
        return (getattr(user, 'email', None) or str(user)) if user else None

    def get_picture(self, alert):
        from .camera import alert_picture
        return alert_picture(alert)


class StopSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')


class PositionSerializer(serializers.Serializer):
    x = serializers.FloatField()
    y = serializers.FloatField()
    theta = serializers.FloatField(min_value=-math.pi, max_value=math.pi)
    reason = serializers.CharField(max_length=500)


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)
