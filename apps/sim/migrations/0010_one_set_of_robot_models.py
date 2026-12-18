"""One set of robot models (CONVENTIONS 159): every robot model is a document with versions, and its RobotModel row
is the latest published version.

- A RobotModel with no document (one made on the Robot models page) gets one, made from the row, as version 1
  published, with an identical draft after it.
- A robot model made on the site and published gets its RobotModel row if it has none (no run had used it), and a
  draft if it has none: publishing always leaves one now.

The library's models get their rows from their files when the library is next read (sync)."""
import hashlib

import yaml
from django.db import migrations
from django.utils import timezone


def number(value):
    value = float(value)
    return str(int(value)) if value.is_integer() else repr(value)


def text_of(row):
    n = number
    return (
        f'name: {row.name}\n'
        f'footprint_length_m: {n(row.footprint_length_m)}\n'
        f'footprint_width_m: {n(row.footprint_width_m)}\n'
        f'max_speed_mps: {n(row.max_speed_mps)}\n'
        f'min_run_width_m: {n(row.min_run_width_m)}\n'
        f'payload_kg: {n(row.payload_kg)}\n'
        f'compartments: {row.compartments}             # loads carried at once, one in each\n'
        f'compartments_lock: {"true" if row.compartments_lock else "false"}\n'
        f'max_gap_m: {n(row.max_gap_m)}\n'
        f'max_step_m: {n(row.max_step_m)}\n'
        f'max_slope_deg: {n(row.max_slope_deg)}\n'
        f'docking_precision_m: {n(row.docking_precision_m)}\n'
        f'sensor_range_m: {n(row.sensor_range_m)}\n'
        f'capabilities: [{", ".join(row.capabilities or [])}]\n'
        f'accel_mps2: {n(row.accel_mps2)}\n'
        f'turn_rate_rps: {n(row.turn_rate_rps)}\n'
        f'lamp_irradiance_w_m2: {n(row.lamp_irradiance_w_m2)}\n'
        f'battery: {{capacity_wh: {n(row.battery_capacity_wh)}, idle_w: {n(row.power_idle_w)}, '
        f'drive_w: {n(row.power_drive_w)}, lamp_w: {n(row.power_lamp_w)}, charge_w: {n(row.charge_power_w)}}}\n'
        f'charge: {{opportunistic_pct: {n(row.charge_opportunistic_pct)}, must_pct: {n(row.charge_must_pct)}, '
        f'critical_pct: {n(row.charge_critical_pct)}, reserve_pct: {n(row.charge_reserve_pct)}}}\n'
    )


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def row_fields(data):
    """RobotModel fields from a published document's data, with the spec's defaults."""
    battery = data.get('battery') or {}
    charge = data.get('charge') or {}
    return {
        'name': data['name'], 'footprint_length_m': data['footprint_length_m'],
        'footprint_width_m': data['footprint_width_m'], 'max_speed_mps': data['max_speed_mps'],
        'min_run_width_m': data['min_run_width_m'], 'payload_kg': data.get('payload_kg', 0),
        'compartments': data.get('compartments', 1), 'compartments_lock': data.get('compartments_lock', False),
        'max_gap_m': data.get('max_gap_m', 0), 'max_step_m': data.get('max_step_m', 0),
        'max_slope_deg': data.get('max_slope_deg', 0), 'docking_precision_m': data.get('docking_precision_m', 0.01),
        'sensor_range_m': data.get('sensor_range_m', 3.0), 'capabilities': data.get('capabilities', ['transport']),
        'accel_mps2': data.get('accel_mps2', 0.5), 'turn_rate_rps': data.get('turn_rate_rps', 1.0),
        'lamp_irradiance_w_m2': data.get('lamp_irradiance_w_m2', 0),
        'battery_capacity_wh': battery.get('capacity_wh', 1000), 'power_idle_w': battery.get('idle_w', 20),
        'power_drive_w': battery.get('drive_w', 150), 'power_lamp_w': battery.get('lamp_w', 0),
        'charge_power_w': battery.get('charge_w', 500),
        'charge_opportunistic_pct': charge.get('opportunistic_pct', 60), 'charge_must_pct': charge.get('must_pct', 25),
        'charge_critical_pct': charge.get('critical_pct', 15), 'charge_reserve_pct': charge.get('reserve_pct', 15),
    }


def bring_in(apps, schema_editor):
    RobotModel = apps.get_model('robot', 'RobotModel')
    SimScenario = apps.get_model('sim', 'SimScenario')
    ScenarioVersion = apps.get_model('sim', 'ScenarioVersion')
    now = timezone.now()
    documents = set(SimScenario.objects.filter(kind='robot_model').values_list('name', flat=True))
    for row in RobotModel.objects.all():
        if row.key in documents:
            continue
        text = text_of(row)
        record = SimScenario.objects.create(kind='robot_model', name=row.key, source='site', description=row.name,
                                            yaml=text, sha256=sha(text), created_by=row.created_by)
        ScenarioVersion.objects.create(scenario=record, number=1, status='published', yaml=text, sha256=sha(text),
                                       reason='made from the model on the Robot models page', published_at=now)
        ScenarioVersion.objects.create(scenario=record, number=2, status='draft', yaml=text, sha256=sha(text),
                                       updated_at=now)
    for record in SimScenario.objects.filter(kind='robot_model', source='site').exclude(yaml=''):
        versions = ScenarioVersion.objects.filter(scenario=record)
        if not versions.filter(status='draft').exists():
            latest = versions.order_by('-number').first()
            ScenarioVersion.objects.create(scenario=record, number=(latest.number if latest else 0) + 1,
                                           status='draft', yaml=record.yaml, sha256=record.sha256, updated_at=now)
        if not RobotModel.objects.filter(key=record.name).exists():
            fields = row_fields(yaml.safe_load(record.yaml))
            if not RobotModel.objects.filter(name=fields['name']).exists():
                RobotModel.objects.create(key=record.name, **fields)


class Migration(migrations.Migration):

    dependencies = [
        ('sim', '0009_versions_locked'),
        ('robot', '0007_one_set_of_models'),
    ]

    operations = [
        migrations.RunPython(bring_in, migrations.RunPython.noop),
    ]
