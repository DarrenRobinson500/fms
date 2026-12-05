from rest_framework import serializers

from .models import ScenarioVersion, SimRun, SimScenario


class SimScenarioSerializer(serializers.ModelSerializer):
    """version: the latest published number; draft: the draft's number (both None where there is none, and for
    the library). Prefetch versions to list many."""
    version = serializers.SerializerMethodField()
    draft = serializers.SerializerMethodField()

    class Meta:
        model = SimScenario
        fields = ['id', 'kind', 'name', 'source', 'description', 'yaml', 'sha256', 'updated_at', 'runnable', 'version',
                  'draft']

    def get_version(self, s):
        latest = s.latest
        return latest.number if latest else None

    def get_draft(self, s):
        draft = s.draft
        return draft.number if draft else None


def _name(user):
    return (getattr(user, 'display_name', '') or user.get_username()) if user else None


class ScenarioVersionSerializer(serializers.ModelSerializer):
    published_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ScenarioVersion
        fields = ['number', 'status', 'sha256', 'reason', 'parts', 'updated_at', 'published_at', 'published_by_name']

    def get_published_by_name(self, v):
        return _name(v.published_by)


class SimScenarioDetailSerializer(SimScenarioSerializer):
    """With the versions and the text to edit, for the Scenarios page. draft_yaml is the draft's text, or, with
    no draft, the latest published (typing into it starts the next draft); draft_sha256 goes back with each save,
    so a save over someone else's is refused."""
    versions = ScenarioVersionSerializer(many=True, read_only=True)
    draft_yaml = serializers.SerializerMethodField()
    draft_sha256 = serializers.SerializerMethodField()
    draft_updated_at = serializers.SerializerMethodField()
    draft_updated_by_name = serializers.SerializerMethodField()

    class Meta(SimScenarioSerializer.Meta):
        fields = SimScenarioSerializer.Meta.fields + ['draft_yaml', 'draft_sha256', 'draft_updated_at',
                                                      'draft_updated_by_name', 'versions']

    def get_draft_yaml(self, s):
        return s.draft.yaml if s.draft else s.yaml

    def get_draft_sha256(self, s):
        return s.draft.sha256 if s.draft else None

    def get_draft_updated_at(self, s):
        return s.draft.updated_at if s.draft else None

    def get_draft_updated_by_name(self, s):
        return _name(s.draft.updated_by) if s.draft else None


def run_location(run):
    """{site, floor, floor_id} where the run's robots are: the site and floor its world sets up (apps.sim.setup),
    as the operator map's floor list names them. None if not set up, or if the world cannot be read."""
    from apps.site.models import Floor

    from .scenario import ScenarioError
    from .scenario_services import run_scenario
    try:
        scenario = run_scenario(run)
    except ScenarioError:
        return None
    site, floor = scenario.site, scenario.floor
    # As setup finds it: the site's floor at the scenario's level, else by name.
    found = (Floor.objects.select_related('site').filter(site__name=site, level=floor.level).first()
             or Floor.objects.select_related('site').filter(site__name=site, name=floor.name).first())
    if found is None:
        return None
    return {'site': found.site.name, 'floor': found.name, 'floor_id': found.pk}


class SimRunSerializer(serializers.ModelSerializer):
    scenario_name = serializers.CharField(source='scenario.name', read_only=True)
    requested_by_name = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    summary = serializers.SerializerMethodField()

    class Meta:
        model = SimRun
        fields = ['id', 'scenario', 'scenario_name', 'scenario_sha256', 'seed', 'speed', 'duration_s', 'mode', 'status',
                  'stop_requested', 'requested_by', 'requested_by_name', 'requested_at', 'started_at', 'ended_at',
                  'result', 'location', 'summary', 'options', 'parts', 'on_draft']
        read_only_fields = fields

    def get_location(self, run):
        """Where the run's robots are: the site and floor its scenario sets up (apps.sim.setup), as the operator
        map's floor list names them. None if the scenario has not been set up."""
        seen = self.context.setdefault('locations', {})   # once per world in a list
        key = (run.scenario_id, run.scenario_version_id, run.world)
        if key not in seen:
            seen[key] = run_location(run)
        return seen[key]

    def get_summary(self, run):
        """Robots, time simulated, missions closed and time lost to congestion (apps.sim.report)."""
        from .report import summary
        return summary(run)

    def get_requested_by_name(self, run):
        user = run.requested_by
        return (getattr(user, 'display_name', '') or user.get_username()) if user else None


class SimRunRequestSerializer(serializers.Serializer):
    scenario = serializers.SlugRelatedField(slug_field='name', queryset=SimScenario.objects.filter(kind='scenario'))
    version = serializers.CharField(required=False, help_text='"draft", or a version number; by default the latest '
                                                              'published version, else the draft.')
    seed = serializers.IntegerField(required=False)
    speed = serializers.FloatField(required=False, min_value=0.01, max_value=50)
    duration_s = serializers.FloatField(required=False, min_value=1, max_value=86400)
    mode = serializers.ChoiceField(choices=SimRun.Mode.choices, default=SimRun.Mode.LIVE)
    robots = serializers.IntegerField(required=False, min_value=1, help_text='Use only the first n robots.')
    rate = serializers.FloatField(required=False, min_value=0.1, max_value=10,
                                  help_text='Generated missions this many times as often.')
