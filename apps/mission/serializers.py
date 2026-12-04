from rest_framework import serializers

from apps.site.models import Station

from .models import Mission, StatusLog, Task


class TaskSerializer(serializers.ModelSerializer):
    class Meta:
        model = Task
        fields = ['sequence', 'kind', 'parameters', 'status', 'started_at', 'ended_at']


class StatusLogSerializer(serializers.ModelSerializer):
    by_name = serializers.SerializerMethodField()
    robot_name = serializers.CharField(source='robot.name', default=None)

    class Meta:
        model = StatusLog
        fields = ['from_status', 'to_status', 'at', 'by_name', 'robot_name', 'reason']

    def get_by_name(self, row):
        return (getattr(row.by, 'display_name', '') or row.by.get_username()) if row.by else None


class MissionSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source='source.name', default=None)
    destination_name = serializers.CharField(source='destination.name', default=None)
    robot_name = serializers.CharField(source='robot.name', default=None)
    requested_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Mission
        fields = ['id', 'kind', 'priority', 'status', 'floor', 'source', 'source_name', 'destination',
                  'destination_name', 'payload_type', 'mass_kg', 'handling', 'earliest_pickup', 'latest_delivery',
                  'window_hard', 'duration_s', 'note', 'requested_by', 'requested_by_name', 'requested_via',
                  'requested_at', 'rejection_code', 'rejection', 'robot', 'robot_name', 'order_id', 'assigned_at',
                  'ended_at', 'estimate', 'cancel_requested', 'irradiated_s']
        read_only_fields = fields

    def get_requested_by_name(self, mission):
        user = mission.requested_by
        return (getattr(user, 'display_name', '') or user.get_username()) if user else None


class MissionDetailSerializer(MissionSerializer):
    tasks = TaskSerializer(many=True, read_only=True)
    log = StatusLogSerializer(many=True, read_only=True)

    class Meta(MissionSerializer.Meta):
        fields = MissionSerializer.Meta.fields + ['tasks', 'log']
        read_only_fields = fields


class MissionRequestSerializer(serializers.Serializer):
    """What a client may send. Stations that do not exist are left for intake to reject with its reason."""
    kind = serializers.ChoiceField(choices=Mission.Kind.choices)
    priority = serializers.ChoiceField(choices=Mission.Priority.choices, default=Mission.Priority.NORMAL)
    source = serializers.IntegerField(required=False, allow_null=True)
    destination = serializers.IntegerField()
    payload_type = serializers.CharField(required=False, allow_blank=True, max_length=100, default='')
    mass_kg = serializers.FloatField(required=False, min_value=0, default=0)
    handling = serializers.ChoiceField(choices=Mission.Handling.choices, default=Mission.Handling.STANDARD)
    earliest_pickup = serializers.DateTimeField(required=False, allow_null=True)
    latest_delivery = serializers.DateTimeField(required=False, allow_null=True)
    window_hard = serializers.BooleanField(default=False)
    duration_s = serializers.FloatField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, default='')

    def station(self, pk):
        return Station.objects.select_related('floor').filter(pk=pk).first() if pk is not None else None


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class PrioritySerializer(serializers.Serializer):
    priority = serializers.ChoiceField(choices=Mission.Priority.choices)
    reason = serializers.CharField(max_length=500)
