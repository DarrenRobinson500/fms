"""Scenarios give their length as duration_min (minutes) where they gave duration_s (seconds). Site scenarios'
drafts are rewritten so the editor shows the new key; published versions are left as they were published (they
never change) and still read, the old key taken as seconds (apps.sim.scenario)."""
import re

from django.db import migrations

LINE = re.compile(r'(?m)^duration_s:(\s*)([0-9]+(?:\.[0-9]+)?)')


def minutes(match):
    value = float(match.group(2)) / 60
    return f'duration_min:{match.group(1)}{int(value) if value == int(value) else round(value, 4)}'


def forwards(apps, schema_editor):
    SimScenario = apps.get_model('sim', 'SimScenario')
    for s in SimScenario.objects.filter(kind='scenario', source='site').exclude(draft_yaml=''):
        text = LINE.sub(minutes, s.draft_yaml)
        if text != s.draft_yaml:
            SimScenario.objects.filter(pk=s.pk).update(draft_yaml=text)


class Migration(migrations.Migration):

    dependencies = [
        ('sim', '0005_run_options'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
