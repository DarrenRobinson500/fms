"""Documents (D-1) adds the docs app, opened by every function, and docs.documents (creating documents and
editing drafts), held by every function but Requester. seed_core gives them to new databases; this gives them
to databases seeded before, as seed_core would have. Only functions still with their seeded code are given
them, and nothing is taken away."""
from django.db import migrations, models

APPS = ['REQUESTER', 'OPERATOR', 'INFECTION_CONTROL', 'SITE_ADMIN', 'MAINTENANCE']
DOCUMENTS = ['OPERATOR', 'INFECTION_CONTROL', 'SITE_ADMIN', 'MAINTENANCE']
CHOICES = [('operator', 'Operator'), ('site', 'Site setup'), ('people', 'People'), ('docs', 'Documents')]


def grant(apps, schema_editor):
    Function = apps.get_model('core', 'Function')
    FunctionAppAccess = apps.get_model('core', 'FunctionAppAccess')
    FunctionCapability = apps.get_model('core', 'FunctionCapability')
    AuditLog = apps.get_model('core', 'AuditLog')
    for code in APPS:
        fn = Function.objects.filter(code=code).first()
        if fn is None:
            continue
        added = {}
        if FunctionAppAccess.objects.get_or_create(function=fn, app='docs')[1]:
            added['app_access_added'] = ['docs']
        if code in DOCUMENTS and FunctionCapability.objects.get_or_create(function=fn, app='docs',
                                                                          resource='documents')[1]:
            added['capabilities_added'] = ['docs.documents']
        if added:
            AuditLog.objects.create(user=None, action='update', object_type='core.function', object_id=str(fn.pk),
                                    object_repr=fn.name, before={}, after=added,
                                    reason='migration core.0010_docs_permissions (Documents D-1)')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0009_staff_scope'),
    ]

    operations = [
        migrations.AlterField(model_name='functionappaccess', name='app',
                              field=models.CharField(choices=CHOICES, max_length=50)),
        migrations.AlterField(model_name='functioncapability', name='app',
                              field=models.CharField(choices=CHOICES, max_length=50)),
        migrations.RunPython(grant, migrations.RunPython.noop),
    ]
