"""Versions become draft or published (apps.sim.models): every version so far was published and stays so; a
site item's draft (draft_yaml) that differs from what is published becomes its draft version, numbered next;
each published scenario version keeps the world it would have run (its parts as published now), so it runs the
same from here on; and Postgres refuses any change to a published version. In three steps, as Postgres will not
change a table's indexes in the transaction that moved its rows: the new fields (0007), the move (0008), then
the old fields gone and the published versions locked (0009)."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

class Migration(migrations.Migration):

    dependencies = [
        ('sim', '0006_duration_minutes'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Every version so far was published: they stay so.
        migrations.AddField(
            model_name='scenarioversion',
            name='status',
            field=models.CharField(choices=[('draft', 'Draft'), ('published', 'Published')], default='published', max_length=20),
        ),
        migrations.AddField(
            model_name='scenarioversion',
            name='parts',
            field=models.JSONField(blank=True, default=dict, help_text='Published scenarios: which floor and robot models, at which versions: {floor: {name, version, sha256}, robot_models: [...]}.'),
        ),
        migrations.AddField(
            model_name='scenarioversion',
            name='updated_at',
            field=models.DateTimeField(blank=True, help_text='Drafts: when the text was last saved.', null=True),
        ),
        migrations.AddField(
            model_name='scenarioversion',
            name='updated_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='scenarioversion',
            name='world',
            field=models.TextField(blank=True, help_text='Published scenarios: the whole world, with its floor and robot models as they were published then; what every run of it runs.'),
        ),
        migrations.AlterField(
            model_name='scenarioversion',
            name='published_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='scenarioversion',
            name='yaml',
            field=models.TextField(blank=True),
        ),
    ]
