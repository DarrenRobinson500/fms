"""S7 adds operator.fleet_stop (Fleet operator, Site admin, Infection control, Maintenance) and
operator.fleet_resume (Fleet operator, Site admin), FMS-SAF-08. seed_core gives them to new databases; this
gives them to databases seeded before S7, as seed_core would have. Only functions still with their seeded
code are given them, and nothing is taken away."""
from django.db import migrations

GRANTS = {
    'OPERATOR': ['operator.fleet_stop', 'operator.fleet_resume'],
    'SITE_ADMIN': ['operator.fleet_stop', 'operator.fleet_resume'],
    'INFECTION_CONTROL': ['operator.fleet_stop'],
    'MAINTENANCE': ['operator.fleet_stop'],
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
        for grant_ in resources:
            app, resource = grant_.split('.')
            _, created = FunctionCapability.objects.get_or_create(function=fn, app=app, resource=resource)
            if created:
                added.append(grant_)
        if added:
            AuditLog.objects.create(user=None, action='update', object_type='core.function', object_id=str(fn.pk),
                                    object_repr=fn.name, before={}, after={'capabilities_added': added},
                                    reason='migration core.0008_fleet_permissions (S7)')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0007_traffic_permission'),
    ]

    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
