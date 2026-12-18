"""Operators and site admins may see what a robot's camera sees (DOC-0014: "Admin and operators may look"):
the capability granted to those functions where they already exist. New ones get it from seed_core."""
from django.db import migrations

FUNCTIONS = ('OPERATOR', 'SITE_ADMIN')


def grant(apps, schema_editor):
    Function = apps.get_model('core', 'Function')
    FunctionCapability = apps.get_model('core', 'FunctionCapability')
    for fn in Function.objects.filter(code__in=FUNCTIONS):
        FunctionCapability.objects.get_or_create(function=fn, app='operator', resource='robot_camera')


def revoke(apps, schema_editor):
    apps.get_model('core', 'FunctionCapability').objects.filter(
        function__code__in=FUNCTIONS, app='operator', resource='robot_camera').delete()


class Migration(migrations.Migration):
    dependencies = [('core', '0010_docs_permissions')]
    operations = [migrations.RunPython(grant, revoke)]
