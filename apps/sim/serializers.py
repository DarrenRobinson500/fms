from rest_framework import serializers

from .models import SimRun, SimScenario


class SimScenarioSerializer(serializers.ModelSerializer):
    class Meta:
        model = SimScenario
        fields = ['id', 'name', 'description', 'yaml', 'sha256', 'updated_at']


class SimRunSerializer(serializers.ModelSerializer):
    scenario_name = serializers.CharField(source='scenario.name', read_only=True)
    requested_by_name = serializers.SerializerMethodField()

    class Meta:
        model = SimRun
        fields = ['id', 'scenario', 'scenario_name', 'scenario_sha256', 'seed', 'speed', 'duration_s', 'mode', 'status',
                  'stop_requested', 'requested_by', 'requested_by_name', 'requested_at', 'started_at', 'ended_at',
                  'result']
        read_only_fields = fields

    def get_requested_by_name(self, run):
        user = run.requested_by
        return (getattr(user, 'display_name', '') or user.get_username()) if user else None


class SimRunRequestSerializer(serializers.Serializer):
    scenario = serializers.SlugRelatedField(slug_field='name', queryset=SimScenario.objects.all())
    seed = serializers.IntegerField(required=False)
    speed = serializers.FloatField(required=False, min_value=0.01, max_value=50)
    duration_s = serializers.FloatField(required=False, min_value=1, max_value=86400)
    mode = serializers.ChoiceField(choices=SimRun.Mode.choices, default=SimRun.Mode.LIVE)
