"""Versions, last step (see 0007): the old draft fields go, at most one draft per item, and Postgres refuses
any change to a published version."""
import django.db.models.deletion
from django.db import migrations, models

TRIGGER = """
CREATE FUNCTION sim_scenario_version_refuse_change() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'published' THEN
        RAISE EXCEPTION 'sim_scenario_version % is published and cannot change', OLD.id;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER sim_scenario_version_published_never_changes BEFORE UPDATE OR DELETE ON sim_scenario_version
    FOR EACH ROW EXECUTE FUNCTION sim_scenario_version_refuse_change();
"""

UNTRIGGER = """
DROP TRIGGER sim_scenario_version_published_never_changes ON sim_scenario_version;
DROP FUNCTION sim_scenario_version_refuse_change();
"""



class Migration(migrations.Migration):

    dependencies = [
        ('sim', '0008_versions_data'),
    ]

    operations = [
        migrations.AlterField(
            model_name='scenarioversion',
            name='status',
            field=models.CharField(choices=[('draft', 'Draft'), ('published', 'Published')], default='draft', max_length=20),
        ),
        migrations.RemoveField(
            model_name='simscenario',
            name='draft_updated_at',
        ),
        migrations.RemoveField(
            model_name='simscenario',
            name='draft_updated_by',
        ),
        migrations.RemoveField(
            model_name='simscenario',
            name='draft_yaml',
        ),
        migrations.AddField(
            model_name='simrun',
            name='on_draft',
            field=models.BooleanField(default=False, help_text='The scenario, its floor or a robot model was a draft: world says exactly what ran, but that draft may change.'),
        ),
        migrations.AlterField(
            model_name='simrun',
            name='parts',
            field=models.JSONField(blank=True, default=dict, help_text='The floor and robot models used, with their versions: {scenario, floor: {name, version, sha256, draft}, robot_models: [...]}.'),
        ),
        migrations.AlterField(
            model_name='simrun',
            name='scenario_version',
            field=models.ForeignKey(blank=True, help_text='Site scenarios: the version run (none if it was a draft since discarded: see world).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='runs', to='sim.scenarioversion'),
        ),
        migrations.AlterField(
            model_name='simscenario',
            name='yaml',
            field=models.TextField(blank=True, help_text='The file, or the latest published version (kept here to list and find them quickly; the versions are the record).'),
        ),
        migrations.AddConstraint(
            model_name='scenarioversion',
            constraint=models.UniqueConstraint(condition=models.Q(('status', 'draft')), fields=('scenario',), name='sim_scenario_one_draft'),
        ),
        migrations.AddConstraint(
            model_name='scenarioversion',
            constraint=models.CheckConstraint(condition=models.Q(('status', 'draft'), ('published_at__isnull', False), _connector='OR'), name='sim_scenario_version_published_has_time'),
        ),
        migrations.RunSQL(TRIGGER, UNTRIGGER),
    ]
