from rest_framework import serializers

from .models import SimRun, SimScenario


class SimScenarioSerializer(serializers.ModelSerializer):
    class Meta:
        model = SimScenario
        fields = ['id', 'name', 'description', 'yaml', 'sha256', 'updated_at']


def scenario_location(scenario):
    import yaml

    from apps.site.models import Floor
    try:
        data = yaml.safe_load(scenario.yaml) or {}
        site, floor = data['site'], data['floor']
    except (yaml.YAMLError, KeyError, TypeError):
        return None
    # As setup finds it: the site's floor at the scenario's level, else by name.
    found = (Floor.objects.select_related('site').filter(site__name=site, level=floor.get('level', 0)).first()
             or Floor.objects.select_related('site').filter(site__name=site, name=floor.get('name')).first())
    if found is None:
        return None
    return {'site': found.site.name, 'floor': found.name, 'floor_id': found.pk}


class SimRunSerializer(serializers.ModelSerializer):
    scenario_name = serializers.CharField(source='scenario.name', read_only=True)
    requested_by_name = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()

    class Meta:
        model = SimRun
        fields = ['id', 'scenario', 'scenario_name', 'scenario_sha256', 'seed', 'speed', 'duration_s', 'mode', 'status',
                  'stop_requested', 'requested_by', 'requested_by_name', 'requested_at', 'started_at', 'ended_at',
                  'result', 'location']
        read_only_fields = fields

    def get_location(self, run):
        """Where the run's robots are: the site and floor its scenario sets up (apps.sim.setup), as the operator
        map's floor list names them. None if the scenario has not been set up."""
        seen = self.context.setdefault('locations', {})   # once per scenario in a list
        if run.scenario_id not in seen:
            seen[run.scenario_id] = scenario_location(run.scenario)
        return seen[run.scenario_id]

    def get_requested_by_name(self, run):
        user = run.requested_by
        return (getattr(user, 'display_name', '') or user.get_username()) if user else None


class SimRunRequestSerializer(serializers.Serializer):
    scenario = serializers.SlugRelatedField(slug_field='name', queryset=SimScenario.objects.all())
    seed = serializers.IntegerField(required=False)
    speed = serializers.FloatField(required=False, min_value=0.01, max_value=50)
    duration_s = serializers.FloatField(required=False, min_value=1, max_value=86400)
    mode = serializers.ChoiceField(choices=SimRun.Mode.choices, default=SimRun.Mode.LIVE)
