"""Versions: the move (see 0007)."""
from django.db import migrations


def sha(text):
    import hashlib
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def drafts_and_worlds(apps, schema_editor):
    from apps.sim.scenario import ScenarioError, library_part, parse, world_text
    SimScenario = apps.get_model('sim', 'SimScenario')
    ScenarioVersion = apps.get_model('sim', 'ScenarioVersion')
    for record in SimScenario.objects.filter(source='site'):
        latest = ScenarioVersion.objects.filter(scenario=record).order_by('-number').first()
        if record.draft_yaml and record.draft_yaml != record.yaml:
            ScenarioVersion.objects.create(scenario=record, number=(latest.number if latest else 0) + 1,
                                           status='draft', yaml=record.draft_yaml, sha256=sha(record.draft_yaml),
                                           updated_at=record.draft_updated_at, updated_by_id=record.draft_updated_by_id)

    def published(kind, key):
        part = SimScenario.objects.filter(kind=kind, name=key).first()
        return (part.yaml or None) if part is not None else library_part(kind, key)

    def which(kind, key):
        part = SimScenario.objects.filter(kind=kind, name=key).first()
        latest = (ScenarioVersion.objects.filter(scenario=part, status='published').order_by('-number').first()
                  if part else None)
        return {'name': key, 'version': latest.number if latest else None, 'sha256': part.sha256 if part else None,
                'draft': False}

    for version in ScenarioVersion.objects.filter(status='published', scenario__kind='scenario'):
        try:
            scenario = parse(version.yaml, version.scenario.name, published)
        except ScenarioError:   # its parts no longer load: it runs as before, with the latest published parts
            continue
        import yaml
        data = yaml.safe_load(version.yaml)
        version.world = world_text(scenario)
        version.parts = {'floor': which('floor', data['floor']),
                         # Scenarios written after 2026-12-05 have no robot_models list: their robots name them.
                         'robot_models': [which('robot_model', k) for k in data.get('robot_models')
                                          or dict.fromkeys(r['model'] for r in data['robots'])]}
        version.save(update_fields=['world', 'parts'])


class Migration(migrations.Migration):

    dependencies = [
        ('sim', '0007_versions_draft_and_published'),
    ]

    operations = [
        migrations.RunPython(drafts_and_worlds, migrations.RunPython.noop),
    ]
