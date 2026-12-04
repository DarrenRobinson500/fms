"""S2 adds three site permissions (robot_models, maps, map_publish). seed_core gives them to new
databases; this gives them to the functions of databases seeded before S2, as seed_core would have.
An administrator may since have changed those functions, so only functions still with their seeded code
are given them, and nothing is taken away."""
from django.db import migrations

GRANTS = {
    'SITE_ADMIN': ['robot_models', 'maps', 'map_publish'],
    'OPERATOR': ['map_publish'],
}


def grant(apps, schema_editor):
    Function = apps.get_model('core', 'Function')
    FunctionCapability = apps.get_model('core', 'FunctionCapability')
    AuditLog = apps.get_model('core', 'AuditLog')
    for code, resources in GRANTS.items():
        fn = Function.objects.filter(code=code).first()
        if fn is None:
            continue
        added = []
        for resource in resources:
            _, created = FunctionCapability.objects.get_or_create(function=fn, app='site', resource=resource)
            if created:
                added.append(f'site.{resource}')
        if added:
            AuditLog.objects.create(user=None, action='update', object_type='core.function', object_id=str(fn.pk),
                                    object_repr=fn.name, before={}, after={'capabilities_added': added},
                                    reason='migration core.0003_map_permissions (S2)')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0002_functions_and_audit_log'),
    ]

    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
