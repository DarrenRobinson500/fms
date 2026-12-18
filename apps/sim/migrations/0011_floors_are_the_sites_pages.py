"""One set of floors (CONVENTIONS 160): a scenario's floor is a floor of the Sites page, so the library's floor
documents (copies of scenarios/floors/, kept for the Floors tab) go. The library floors become real floors when the
library is next read (apps.sim.sync.library_floors). Floors made on the site keep their versions, unused."""
from django.db import migrations


def drop_library_floors(apps, schema_editor):
    SimScenario = apps.get_model('sim', 'SimScenario')
    SimScenario.objects.filter(kind='floor', source='library', versions__isnull=True, runs__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('sim', '0010_one_set_of_robot_models'),
    ]

    operations = [
        migrations.RunPython(drop_library_floors, migrations.RunPython.noop),
    ]
