"""One set of robot models (CONVENTIONS 159): each is a versioned document (a SimScenario of kind robot_model, its
name the model's key) and the FMS's RobotModel row with that key is its latest published version. Real robots use
the row; scenarios name the document's key, and a run reads the published version, never writing the row.

The row is written only here: when a version is published, when the library's file is read (sync), and by the quick
change of charge levels, which publishes a version of its own."""
import re

from django.db import transaction

from apps.core import audit
from apps.robot.models import RobotModel

KEY_STRIP = re.compile(r'[^a-z0-9]+')
CHARGE_FIELDS = ('opportunistic_pct', 'must_pct', 'critical_pct', 'reserve_pct')


class ModelRefused(ValueError):
    pass


def key_of(name):
    """A key made from a name: 'AMR prototype (sim)' is amr_prototype_sim."""
    return KEY_STRIP.sub('_', name.lower()).strip('_')[:64] or 'model'


def row_values(spec):
    """The RobotModel fields a RobotModelSpec gives, all but the key."""
    b, c = spec.battery, spec.charge
    return {
        'name': spec.name, 'footprint_length_m': spec.footprint_length_m, 'footprint_width_m': spec.footprint_width_m,
        'max_speed_mps': spec.max_speed_mps, 'payload_kg': spec.payload_kg, 'compartments': spec.compartments,
        'compartments_lock': spec.compartments_lock, 'min_run_width_m': spec.min_run_width_m,
        'max_gap_m': spec.max_gap_m, 'max_step_m': spec.max_step_m, 'max_slope_deg': spec.max_slope_deg,
        'docking_precision_m': spec.docking_precision_m, 'sensor_range_m': spec.sensor_range_m,
        'capabilities': list(spec.capabilities), 'accel_mps2': spec.accel_mps2, 'turn_rate_rps': spec.turn_rate_rps,
        'lamp_irradiance_w_m2': spec.lamp_irradiance_w_m2,
        # The FMS predicts energy from what the model says it draws (FMS-NRG-01).
        'battery_capacity_wh': b.capacity_wh, 'power_idle_w': b.idle_w, 'power_drive_w': b.drive_w,
        'power_lamp_w': b.lamp_w, 'charge_power_w': b.charge_w,
        'charge_opportunistic_pct': c.opportunistic_pct, 'charge_must_pct': c.must_pct,
        'charge_critical_pct': c.critical_pct, 'charge_reserve_pct': c.reserve_pct,
    }


def number(value):
    """A number as YAML would show it plainly: 1.0 is 1, 0.6 stays 0.6."""
    value = float(value)
    return str(int(value)) if value.is_integer() else repr(value)


def spec_text(row):
    """A robot model's document text, from a RobotModel row (for a model that had none)."""
    n = number
    caps = ', '.join(row.capabilities or [])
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
        f'capabilities: [{caps}]\n'
        f'accel_mps2: {n(row.accel_mps2)}\n'
        f'turn_rate_rps: {n(row.turn_rate_rps)}\n'
        f'lamp_irradiance_w_m2: {n(row.lamp_irradiance_w_m2)}\n'
        f'battery: {{capacity_wh: {n(row.battery_capacity_wh)}, idle_w: {n(row.power_idle_w)}, '
        f'drive_w: {n(row.power_drive_w)}, lamp_w: {n(row.power_lamp_w)}, charge_w: {n(row.charge_power_w)}}}\n'
        f'charge: {{opportunistic_pct: {n(row.charge_opportunistic_pct)}, must_pct: {n(row.charge_must_pct)}, '
        f'critical_pct: {n(row.charge_critical_pct)}, reserve_pct: {n(row.charge_reserve_pct)}}}\n'
    )


def spec_of(text):
    """The RobotModelSpec of a document's text. Raises ModelRefused if it has problems."""
    from .models import SimScenario
    from .scenario import diagnose_part
    spec, found = diagnose_part(SimScenario.Kind.ROBOT_MODEL, text)
    if spec is None or found:
        raise ModelRefused('; '.join(p['message'] for p in found) or 'The robot model cannot be read.')
    return spec


@transaction.atomic
def write_row(key, text, user=None, reason=''):
    """Makes or updates the RobotModel with this key from a published text, audited; nothing if it already says
    the same. Returns the row. Raises ModelRefused if another model has the name."""
    spec = spec_of(text)
    values = row_values(spec)
    if RobotModel.objects.filter(name=spec.name).exclude(key=key).exists():
        raise ModelRefused(f'Another robot model is already called {spec.name}: give this one a name of its own.')
    row = RobotModel.objects.select_for_update().filter(key=key).first()
    if row is None:
        row = RobotModel.objects.create(key=key, created_by=user, **values)
        audit.record(user, 'create', row, None, audit.snapshot(row), reason=reason)
        return row
    if all(getattr(row, f) == v for f, v in values.items()):
        return row
    before = audit.snapshot(row)
    for field, value in values.items():
        setattr(row, field, value)
    row.full_clean()
    row.save()
    audit.record_update(user, row, before, audit.snapshot(row), reason=reason)
    return row


def with_charge(text, levels):
    """The text with its charge: line (and any lines indented under it) replaced by the levels given."""
    line = 'charge: {' + ', '.join(f'{k}: {number(levels[k])}' for k in CHARGE_FIELDS) + '}'
    lines = text.splitlines()
    start = next((i for i, raw in enumerate(lines) if re.match(r'charge\s*:', raw)), None)
    if start is None:
        return text.rstrip('\n') + '\n' + line + '\n'
    end = start + 1
    while end < len(lines) and (lines[end].startswith((' ', '\t')) or not lines[end].strip()):
        end += 1
    return '\n'.join(lines[:start] + [line] + lines[end:]) + '\n'


@transaction.atomic
def set_charge_levels(user, record, levels, reason=''):
    """The quick change of a model's charge levels: a version of its own is published with only the levels changed,
    and a draft with other changes keeps them, with the new levels. Returns the version published."""
    from .models import SimScenario
    from .scenario import ChargeLevels
    from .scenario_services import ScenarioRefused, draft_of, publish, save_draft
    try:
        ChargeLevels(**{k: levels[k] for k in CHARGE_FIELDS})
    except (KeyError, TypeError, ValueError) as exc:
        raise ScenarioRefused(f'The charge levels must be numbers from 0 to 100, critical <= must <= opportunistic '
                              f'({exc.__class__.__name__}).') from exc
    record = SimScenario.objects.select_for_update().get(pk=record.pk)
    if record.source != SimScenario.Source.SITE:
        raise ScenarioRefused('The library is read-only here: copy it to change it.')
    if not record.yaml:
        raise ScenarioRefused(f'{record.name} has not been published yet: publish it first.')
    draft = draft_of(record)
    edited = draft is not None and draft.yaml != record.yaml
    other_changes = draft.yaml if edited else None
    version = publish(user, record, text=with_charge(record.yaml, levels), reason=reason or 'charge levels')
    if other_changes is not None:
        save_draft(user, record, with_charge(other_changes, levels))
    return version
