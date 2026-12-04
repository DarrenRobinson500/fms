"""S6 adds operator.traffic (releasing an offline robot's reservations, FMS-TRF-07). seed_core gives it to new
databases; this gives it to the Fleet operator and Site admin functions of databases seeded before S6, as
seed_core would have. Only functions still with their seeded code are given it, and nothing is taken away."""
from django.db import migrations

GRANTS = {
    'OPERATOR': ['operator.traffic'],
    'SITE_ADMIN': ['operator.traffic'],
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
                                    reason='migration core.0007_traffic_permission (S6)')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0006_mission_permissions'),
    ]

    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
