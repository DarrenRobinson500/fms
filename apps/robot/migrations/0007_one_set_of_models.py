"""One set of robot models (CONVENTIONS 159): each RobotModel gets the key of its document, and the fields only the
simulator had (acceleration, turn rate, lamp irradiance). A model the simulator made from a library file (or one
made on the site) takes that document's key, found by its name; any other takes a key made from its name."""
import re

from django.db import migrations, models

STRIP = re.compile(r'[^a-z0-9]+')


def key_of(name):
    return STRIP.sub('_', name.lower()).strip('_')[:64] or 'model'


def give_keys(apps, schema_editor):
    RobotModel = apps.get_model('robot', 'RobotModel')
    SimScenario = apps.get_model('sim', 'SimScenario')
    documents = {d.description: d.name for d in SimScenario.objects.filter(kind='robot_model') if d.description}
    taken = set(SimScenario.objects.filter(kind='robot_model').values_list('name', flat=True))
    used = set()
    for row in RobotModel.objects.order_by('pk'):
        key = documents.get(row.name)
        if key is None or key in used:
            base = key = key_of(row.name)
            n = 1
            while key in taken or key in used:
                n += 1
                key = f'{base}_{n}'
        used.add(key)
        row.key = key
        row.save(update_fields=['key'])


class Migration(migrations.Migration):

    dependencies = [
        ('robot', '0006_compartments'),
        ('sim', '0009_versions_locked'),
    ]

    operations = [
        migrations.AddField(
            model_name='robotmodel',
            name='key',
            field=models.CharField(max_length=64, null=True),
        ),
        migrations.AddField(
            model_name='robotmodel',
            name='accel_mps2',
            field=models.FloatField(default=0.5, help_text='How quickly it speeds up and slows down.'),
        ),
        migrations.AddField(
            model_name='robotmodel',
            name='turn_rate_rps',
            field=models.FloatField(default=1.0, help_text='How fast it turns on the spot, in radians a second.'),
        ),
        migrations.AddField(
            model_name='robotmodel',
            name='lamp_irradiance_w_m2',
            field=models.FloatField(default=0, help_text='UV lamp irradiance at 1 m, in watts a square metre.'),
        ),
        migrations.RunPython(give_keys, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='robotmodel',
            name='key',
            field=models.CharField(help_text='What scenarios name it by: lower-case letters, digits and _. The key of its document.', max_length=64, unique=True),
        ),
    ]
