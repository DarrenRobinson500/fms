"""Scenarios (the Scenarios page) and robot models (the Robot models page) made on the site: created blank or as
a copy, then versions (apps.sim.models). A draft is saved as it is typed and can be used straight away; publishing
freezes it. The library (scenarios/ and its robot_models/) is read-only here and used as if published: copy one to
change it, and download one to add it to the library through the repository.

A scenario's floor is a floor of the Sites page (apps.sim.floors, CONVENTIONS 160). Which floor and robot models
it uses (compose()):
- its draft: the floor's draft map if it has one, else its published map; each robot model's published version;
- a published version: the world it was published with, the published map and models of the time. A published
  scenario may name only a floor with a published map.
Every run stores the whole world it ran and whether any of it was a draft.

check() is what the editor shows as you type: the problems with their lines, warnings, and what the text
describes, drawn (a floor) and summed up (robots and workload)."""
import hashlib
import re
from collections import Counter

from django.db import transaction
from django.utils import timezone

from apps.core import audit

from .models import ScenarioVersion, SimScenario
from .scenario import KEY_PATTERN, PART_LABELS, ScenarioError, diagnose, diagnose_part, line_of, world_text

Kind = SimScenario.Kind
NAME_RE = re.compile(KEY_PATTERN)
RESERVED = {'check'}
LABELS = {Kind.SCENARIO: 'scenario', **PART_LABELS}

TEMPLATES = {
    Kind.SCENARIO: """name: {name}
description: What this scenario shows.
seed: 1
duration_min: 60            # simulated minutes
speed: 10                   # live runs: times real time
site: {site}               # a site of its own for its runs: the simulator never touches a real one
floor: {floor}           # a floor of the Sites page, as Site / Floor: a run copies its map
robots:                     # model: one from the Robot models page, by key
  - {{count: 2, serial: 'R{{:02d}}', model: tug, nodes: [{nodes}]}}
missions:                   # one every every_s until the run ends, between random pairs of the stations
  - {{every_s: 60, stations: [{stations}]}}
""",
    Kind.FLOOR: """name: {title}               # as the FMS shows it
level: 0
map: {{width_m: 20, height_m: 12, resolution_m: 0.1, walls: []}}
nodes:                      # metres, x right and y up
  A: [2, 2]
  B: [18, 2]
  C: [18, 10]
  D: [2, 10]
edges:                      # [from, to, width in metres] or [from, to, width, {{max_speed: 1.0, one_way: true}}]
  - [A, B, 1.5]
  - [B, C, 1.5]
  - [C, D, 1.5]
  - [D, A, 1.5]
stations:                   # kind: pickup, dropoff, charger, parking or swap
  - {{name: Store, node: A, kind: pickup}}
  - {{name: Ward, node: C, kind: dropoff}}
  - {{name: Park, node: D, kind: parking}}
passing: []                 # nodes where a robot can wait to let another by
""",
    Kind.ROBOT_MODEL: """name: Sim {title}            # as the FMS shows it; no two models share a name
footprint_length_m: 1.0
footprint_width_m: 0.6
max_speed_mps: 1.2
min_run_width_m: 0.9
payload_kg: 100
compartments: 1             # loads carried at once, one in each; a run takes that many from one source
compartments_lock: false
capabilities: [transport]
accel_mps2: 0.5
battery: {{capacity_wh: 1000, idle_w: 20, drive_w: 150, lamp_w: 0, charge_w: 500}}
charge: {{opportunistic_pct: 60, must_pct: 25, critical_pct: 15, reserve_pct: 15}}
""",
}


class ScenarioRefused(ValueError):
    """problems: the editor's [{message, line}]."""

    def __init__(self, message, problems=()):
        super().__init__(message)
        self.problems = list(problems)


class DraftConflict(ScenarioRefused):
    """The draft was saved by someone else since this text was loaded."""


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _rename(text, name):
    """A copied scenario's text with its top-level name and site made its own."""
    site = f'Sim {name}'
    for key, value in (('name', name), ('site', site)):
        pattern = re.compile(rf'^{key}:.*$', re.MULTILINE)
        text = pattern.sub(f'{key}: {value}', text, count=1) if pattern.search(text) else f'{key}: {value}\n{text}'
    return text


def _retitle(text, title):
    """A copied robot model's text with a name of its own (two models may not share one)."""
    pattern = re.compile(r'^name:.*$', re.MULTILINE)
    return pattern.sub(f'name: {title}', text, count=1) if pattern.search(text) else f'name: {title}\n{text}'


def find(kind, name):
    return SimScenario.objects.filter(kind=kind, name=name).first()


def draft_of(record):
    """The record's draft version, read now, or None."""
    return record.versions.filter(status=ScenarioVersion.Status.DRAFT).first()


def _next_number(record):
    latest = record.versions.order_by('-number').first()
    return (latest.number if latest else 0) + 1


def _new_draft(user, record, text):
    return ScenarioVersion.objects.create(scenario=record, number=_next_number(record), yaml=text, sha256=sha(text),
                                          updated_at=timezone.now(), updated_by=user)


def text_of(record):
    """What the record says now: its draft, else what is published (or the library's file)."""
    if 'versions' in getattr(record, '_prefetched_objects_cache', {}):
        shown = record.draft or record.latest
    else:
        shown = record.versions.order_by('-number').first()   # a draft is always the newest
    return shown.yaml if shown is not None else record.yaml


@transaction.atomic
def _blank_scenario(name, floor):
    """A new scenario's text: on the floor named (Site / Floor; the library's small_loop if none), its robots
    starting on two of the floor's nodes and missions between two of its stations."""
    from .scenario import diagnose_part
    nodes, stations = 'A, B', 'Pharmacy, Ward 3'
    floor = floor or 'small_loop'
    text = draft_part(Kind.FLOOR, floor)
    spec = diagnose_part(Kind.FLOOR, text)[0] if text else None
    if spec is not None and spec.nodes:
        from .layouts import _flow
        keys = list(spec.nodes)[:2]
        nodes = ', '.join(_flow(k) for k in keys)
        names = [st.name for st in spec.stations if st.kind != 'charger'][:2] or [st.name for st in spec.stations][:2]
        if len(names) == 2:
            stations = ', '.join(_flow(n) for n in names)
    return TEMPLATES[Kind.SCENARIO].format(name=name, site=f'Sim {name}', floor=floor, nodes=nodes, stations=stations)


def create(user, name, copy_from=None, version=None, kind=Kind.SCENARIO, text=None, reason=None, floor=None):
    """A new site scenario or robot model: blank (a working example to change) or a copy of another of the same
    kind's published text (or of one of its versions). A scenario's name and site are its own, and so is a robot
    model's name. text: the draft to start from instead, with the reason to audit. floor: a blank scenario's
    floor (Site / Floor), to try that floor."""
    label = LABELS[kind]
    if not NAME_RE.match(name or '') or name in RESERVED or len(name) > 64:
        raise ScenarioRefused('A name is lower-case letters, digits and _, such as ward_b_layout.')
    if find(kind, name):
        raise ScenarioRefused(f'There is already a {label} called {name}.')
    title = name.replace('_', ' ')
    if text is not None:
        pass
    elif copy_from is None and kind == Kind.SCENARIO:
        text = _blank_scenario(name, floor)
    elif copy_from is None:
        text = TEMPLATES[kind].format(name=name, site=f'Sim {name}', title=title)
    else:
        text = text_of(copy_from)
        if version is not None:
            text = ScenarioVersion.objects.get(scenario=copy_from, number=version).yaml
        if not text:
            raise ScenarioRefused(f'{copy_from.name} has nothing to copy.')
        if kind == Kind.SCENARIO:
            text = _rename(text, name)
        elif kind == Kind.ROBOT_MODEL:
            text = _retitle(text, f'Sim {title}')
    record = SimScenario.objects.create(kind=kind, name=name, source=SimScenario.Source.SITE, created_by=user)
    _new_draft(user, record, text)
    audit.record(user, 'create', record, None, audit.snapshot(record),
                 reason=reason or (f'copy of {copy_from.name}' + (f' v{version}' if version else '') if copy_from else 'new'))
    return record


@transaction.atomic
def save_draft(user, record, text, base=None):
    """Keeps the text as typed, problems and all, in the draft, making one (the next number) if there is none:
    typing into a published version starts a draft. base: the draft's sha256 when the text was loaded or last
    saved; if someone else has saved it since, DraftConflict rather than overwrite their work. Not audited (it
    is saved every pause in typing); publishing is. Returns the draft."""
    record = SimScenario.objects.select_for_update().get(pk=record.pk)   # one draft, however many save at once
    if record.source != SimScenario.Source.SITE:
        raise ScenarioRefused('The library is read-only here: copy it to change it.')
    draft = draft_of(record)
    if draft is None:
        return _new_draft(user, record, text)
    if base and base != draft.sha256 and draft.sha256 != sha(text):
        who = draft.updated_by
        name = (getattr(who, 'display_name', '') or who.get_username()) if who else 'someone'
        raise DraftConflict(f'{name} saved this draft at {timezone.localtime(draft.updated_at):%H:%M:%S}, after you '
                            f'opened it: open it again to see their changes.')
    draft.yaml, draft.sha256, draft.updated_at, draft.updated_by = text, sha(text), timezone.now(), user
    draft.save(update_fields=['yaml', 'sha256', 'updated_at', 'updated_by'])
    return draft


@transaction.atomic
def discard_draft(user, record, reason=''):
    """Removes the draft; what is published stays as it was. Runs of it keep the world they ran."""
    record = SimScenario.objects.select_for_update().get(pk=record.pk)
    draft = draft_of(record)
    if draft is None:
        raise ScenarioRefused(f'{record.name} has no draft.')
    audit.record(user, 'discard_draft', record, {'draft': draft.number, 'sha256': draft.sha256}, None, reason=reason)
    draft.delete()


def _unpublished(text, kind, publishing=True):
    """[{message, line}] for each part a scenario names that has nothing published: any, for publishing it; a
    robot model, for a draft too (runs use only published robot models)."""
    data = _safe(text)
    if kind != Kind.SCENARIO or not isinstance(data, dict):
        return []
    tree = _tree(text)
    out = []
    ref = data.get('floor')
    if isinstance(ref, str):
        from . import floors
        floor = floors.find(ref)
        where = line_of(tree, ('floor',))
        if floor is None:
            out.append({'message': f'There is no floor {ref}: name a floor of the Sites page as Site / Floor.',
                        'line': where})
        elif publishing and floors.published_version(floor) is None:
            out.append({'message': f'{ref} has no published map yet: a draft scenario can run on its draft, but a '
                                   f'published one keeps a published map.', 'line': where})
        elif floors.text(ref, drafts=not publishing) is None:
            out.append({'message': f'{ref} has no map to run on yet: it needs a grid (a scan, or an upload).',
                        'line': where})
    named = [(Kind.ROBOT_MODEL, k, ('robots', i, 'model')) for k, i in _model_keys(data)]
    for part_kind, key, path in named:
        if not isinstance(key, str):
            continue
        part = find(part_kind, key)
        if part is not None and not part.yaml:
            why = 'runs use only published robot models, as real robots do'
            out.append({'message': f'The {LABELS[part_kind]} {key} is only a draft: publish it first ({why}).',
                        'line': line_of(tree, path)})
    return out


@transaction.atomic
def publish(user, record, text=None, reason=''):
    """Publishes the draft (saving text into it first, if given), if check() finds no problem in it. It never
    changes after. A scenario keeps the world it is published with: its floor and robot models at their latest
    published versions now. Returns the version."""
    record = SimScenario.objects.select_for_update().get(pk=record.pk)
    if record.source != SimScenario.Source.SITE:
        raise ScenarioRefused('The library is read-only here: copy it to change it.')
    draft = save_draft(user, record, text) if text is not None else draft_of(record)
    if draft is None:
        raise ScenarioRefused(f'{record.name} has no draft to publish.')
    found = check(draft.yaml, record.name, record.kind, publishing=True)
    if found['errors']:
        raise ScenarioRefused(f'{len(found["errors"])} problem(s) to put right first.', found['errors'])
    if record.kind == Kind.SCENARIO:
        from .scenario import parse
        scenario = parse(draft.yaml, record.name, published_part)
        draft.world, draft.parts = world_text(scenario), _parts(draft.yaml, drafts=False)
    draft.status, draft.reason = ScenarioVersion.Status.PUBLISHED, reason
    draft.published_at, draft.published_by = timezone.now(), user
    draft.save()
    before = audit.snapshot(record)
    record.yaml, record.sha256, record.description = draft.yaml, draft.sha256, found['description']
    record.save()
    audit.record(user, 'publish', record, before, {**audit.snapshot(record), 'version': draft.number},
                 reason=reason)
    if record.kind == Kind.ROBOT_MODEL:
        # The FMS's RobotModel is the latest published version; the next draft starts as a copy of it.
        from .robot_models import ModelRefused, write_row
        try:
            write_row(record.name, draft.yaml, user, reason=f'published v{draft.number}' + (f': {reason}' if reason else ''))
        except ModelRefused as exc:
            raise ScenarioRefused(str(exc)) from exc
        _new_draft(user, record, draft.yaml)
    return draft


def published_part(kind, key):
    """A part's text as published scenarios use it: a floor's published map (apps.sim.floors); a robot model's
    latest published version, or the library's (its file, even before sync() has copied it in)."""
    from .scenario import library_part
    if kind == Kind.FLOOR:
        from . import floors
        return floors.text(key, drafts=False)
    record = SimScenario.objects.filter(kind=kind, name=key).first()
    if record is not None:
        return record.yaml or None
    return library_part(kind, key)


def draft_part(kind, key):
    """A part's text as drafts use it: a floor's draft map if it has one (to try a floor before it goes live),
    else as published_part(). A robot model is always its published version, as real robots use it
    (CONVENTIONS 159)."""
    if kind == Kind.FLOOR:
        from . import floors
        return floors.text(key, drafts=True)
    return published_part(kind, key)


def _parts(text, drafts):
    """{floor: {name, version, sha256, draft}, robot_models: [...]}: which version of each part the text names,
    as a draft (drafts=True) or a published scenario would use it. version is None for the library's."""
    file = _safe(text) or {}

    def which(kind, key):
        if kind == Kind.FLOOR:
            from . import floors
            return floors.part(key, drafts)
        part = find(kind, key)
        latest = part.versions.filter(status=ScenarioVersion.Status.PUBLISHED).order_by('-number').first() if part else None
        return {'name': key, 'version': latest.number if latest else None, 'sha256': part.sha256 if part else None,
                'draft': False}

    return {'floor': which(Kind.FLOOR, file.get('floor')),
            'robot_models': [which(Kind.ROBOT_MODEL, k) for k, _ in _model_keys(file)]}


def on_draft(parts):
    """Whether any of what parts names (the scenario included) was a draft."""
    return any(p.get('draft') for p in [parts.get('scenario') or {}, parts.get('floor') or {},
                                        *(parts.get('robot_models') or [])])


def compose(record, version=None):
    """(Scenario, world text, parts) for a scenario record as it would run now. version: a ScenarioVersion
    (draft or published); by default the latest published, else the draft; the library's file for a library
    scenario. A published version runs the world it was published with; a draft, the drafts of its parts.
    parts says which version of each, the scenario's included, and which were drafts. Raises ScenarioError."""
    from .scenario import parse, parse_world
    if version is None and record.source == SimScenario.Source.SITE:
        version = (record.versions.filter(status=ScenarioVersion.Status.PUBLISHED).order_by('-number').first()
                   or draft_of(record))
        if version is None:
            raise ScenarioError(f'{record.name} has nothing to run.')
    if version is None:
        text, drafts, mine = record.yaml, False, {'name': record.name, 'version': None, 'sha256': record.sha256,
                                                  'draft': False}
    else:
        text, drafts = version.yaml, version.is_draft
        mine = {'name': record.name, 'version': version.number, 'sha256': version.sha256, 'draft': drafts}
    if version is not None and not drafts and version.world:
        scenario = parse_world(version.world, f'{record.name} v{version.number}')
        return scenario, version.world, {'scenario': mine, **version.parts}
    # A draft, the library's, or a version published before versions kept their world (it uses the latest
    # published parts, as every version did then).
    scenario = parse(text, record.name, draft_part if drafts else published_part)
    return scenario, world_text(scenario), {'scenario': mine, **_parts(text, drafts)}


def schemas():
    """JSON schemas of the three kinds, for the editor's suggestions (monaco-yaml): made from the same models
    that check the text, so a suggestion never disagrees with a check. A scenario's floor and robot models are
    offered from those that can be used now."""
    from .scenario import FloorSpec, RobotModelSpec, ScenarioFile
    from . import floors
    from .scenario import PART_DIRS
    usable = {Kind.ROBOT_MODEL: sorted(r.name for r in SimScenario.objects.filter(kind=Kind.ROBOT_MODEL)
                                       if r.yaml),   # runs use published models
              Kind.FLOOR: floors.choices() + sorted(p.stem for p in PART_DIRS['floor'].glob('*.yaml'))}
    scenario = ScenarioFile.model_json_schema()
    props = scenario['properties']
    if usable[Kind.FLOOR]:
        props['floor'] = {**props['floor'], 'enum': usable[Kind.FLOOR],
                          'description': 'The floor it runs on: Site / Floor, from the Sites page (or a library '
                                         'floor by key).'}
    if usable[Kind.ROBOT_MODEL]:
        for definition in ('RobotSpec', 'RobotGroup'):
            fields = scenario.get('$defs', {}).get(definition, {}).get('properties', {})
            if 'model' in fields:
                fields['model'] = {**fields['model'], 'enum': usable[Kind.ROBOT_MODEL],
                                   'description': 'Its robot model: one from the Robot models page.'}
    return {Kind.SCENARIO: scenario, Kind.FLOOR: FloorSpec.model_json_schema(),
            Kind.ROBOT_MODEL: RobotModelSpec.model_json_schema()}


def run_scenario(run):
    """The Scenario a run ran (or will run): the world it stored when it was asked for. A run asked for before
    worlds were stored ran a scenario that had its floor and models written in; failing that, the scenario
    as it would run now."""
    from .scenario import parse_world
    if run.world:
        return parse_world(run.world, f'run {run.pk}')
    version = run.scenario_version
    text = version.yaml if version is not None else run.scenario.yaml
    try:
        return parse_world(text, run.scenario.name)
    except ScenarioError:
        return compose(run.scenario, version)[0]


def _file(text):
    import yaml as pyyaml
    return pyyaml.safe_load(text)


def _tree(text):
    import yaml as pyyaml
    try:
        return pyyaml.compose(text)
    except pyyaml.YAMLError:
        return None


def check(text, name=None, kind=Kind.SCENARIO, publishing=False):
    """{'errors', 'warnings': [{message, line}], 'description', 'preview'}. name: the record's, which a
    scenario's text must keep. preview is None when the text cannot be drawn or summed up. A scenario is
    checked with the parts a draft uses (their drafts), or, publishing, with what a published one may use."""
    if kind != Kind.SCENARIO:
        return _check_part(text, name, kind)
    from .setup import ownership_problems

    unpublished = _unpublished(text, kind, publishing)
    scenario, errors = diagnose(text, published_part if publishing else draft_part)
    errors = [{'message': p['message'], 'line': p['line']} for p in errors]
    if unpublished:   # said plainly, in place of "there is no floor ..."
        lines = {u['line'] for u in unpublished}
        errors = unpublished + [e for e in errors if not (e['line'] in lines and e['message'].startswith('There is no'))]
    warnings = []
    tree = _tree(text)
    if scenario is not None:
        if name and scenario.name != name:
            errors.append({'message': f'The name must stay {name}: to make another scenario, copy this one.',
                           'line': line_of(tree, ('name',))})
        errors.extend({'message': m, 'line': line_of(tree, path)} for m, path in ownership_problems(scenario))
        errors.extend({'message': m, 'line': line_of(tree, ('floor',))} for m in _floor_problems(text, scenario))
        others = [s.name for s in SimScenario.objects.filter(kind=Kind.SCENARIO).exclude(name=scenario.name)
                  if _site_of(s) == scenario.site]
        if others:   # listed under the editor, not marked on the site: line
            warnings.append({'message': f'{", ".join(sorted(others))} also use{"s" if len(others) == 1 else ""} the site '
                                        f'{scenario.site}: their runs would replace each other\'s map.',
                             'line': None})
    if not publishing:
        warnings.extend(_draft_parts(text, tree))
    shown = preview(scenario) if scenario is not None else None
    if shown is not None:   # where its floor is on the Sites page, for the link to it
        from . import floors
        ref = (_safe(text) or {}).get('floor')
        floor = floors.find(ref) if isinstance(ref, str) else None
        shown['floor_ref'] = floors.ref_of(floor) if floor is not None else None
    return {'errors': errors, 'warnings': warnings, 'description': scenario.description if scenario else '',
            'preview': shown}


def _floor_problems(text, scenario):
    """A run copies its floor into the scenario's own site: so the floor may be neither on that site nor on another
    the simulator made for runs."""
    from . import floors
    from .setup import _site_is_ours
    ref = (_safe(text) or {}).get('floor')
    floor = floors.find(ref) if isinstance(ref, str) else None
    if floor is None:
        return []
    if floor.site.name == scenario.site:
        return [f'The floor is on {scenario.site}, the site its runs are copied to: name another site (site:) for '
                f'its runs.']
    if _site_is_ours(floor.site):
        return [f'{floor.site.name} is a site the simulator made for runs: name the floor they were copied from.']
    return []


def _check_part(text, name, kind):
    """check() for a floor or robot model: its own problems, and for a robot model, a name no other model has.
    A floor is drawn; a robot model is summed up."""
    from apps.robot.models import RobotModel
    spec, found = diagnose_part(kind, text)
    errors = [{'message': p['message'], 'line': p['line']} for p in found]
    warnings = []
    tree = _tree(text)
    used_by = sorted(s.name for s in SimScenario.objects.filter(kind=Kind.SCENARIO)
                     if name and name in _parts_of(s).get(kind, ()))
    if spec is not None and kind == Kind.ROBOT_MODEL:
        same = [m.name for m in SimScenario.objects.filter(kind=kind).exclude(name=name)
                if _title(m) == spec.name]
        if same:
            errors.append({'message': f'The robot model {same[0]} is already called {spec.name}: give this one a name '
                                      f'of its own.', 'line': line_of(tree, ('name',))})
        elif RobotModel.objects.filter(name=spec.name).exclude(key=name).exists():
            errors.append({'message': f'Another robot model is already called {spec.name}: give this one a name of '
                                      f'its own.', 'line': line_of(tree, ('name',))})
    if used_by and kind == Kind.FLOOR:
        warnings.append({'message': f'Used by {", ".join(used_by)}: their drafts use this {LABELS[kind]}\'s draft as it '
                                    f'is now; their published versions keep the version they were published with.',
                         'line': None})
    elif used_by:
        warnings.append({'message': f'Used by {", ".join(used_by)}: their runs use this robot model\'s latest published '
                                    f'version; their published versions keep the version they were published with.',
                         'line': None})
    if spec is None:
        return {'errors': errors, 'warnings': warnings, 'description': '', 'preview': None}
    if kind == Kind.FLOOR:
        shown = {'map': _map_of(spec), **_graph_of(spec), 'floor': spec.name, 'level': spec.level}
    else:
        shown = {'model': spec.model_dump(mode='json')}
    return {'errors': errors, 'warnings': warnings, 'description': spec.name, 'preview': shown, 'used_by': used_by}


def _draft_parts(text, tree):
    """Warnings naming each part used as a draft: a draft scenario runs on it, but publishing needs it published."""
    out = []
    parts = _parts(text, drafts=True)
    floor = parts['floor']
    if floor.get('name') and floor.get('draft'):
        out.append({'message': f'Runs on the draft map of {floor["name"]}: runs of this draft use it as it is now; '
                               f'publishing this scenario takes the published map instead.',
                    'line': line_of(tree, ('floor',))})
    return out


def _title(record):
    data = _safe(text_of(record))
    return data.get('name') if isinstance(data, dict) else None


def _parts_of(record):
    """{kind: [keys]} a scenario record names (published, else draft)."""
    data = _safe(text_of(record))
    if not isinstance(data, dict):
        return {}
    floor = data.get('floor')
    return {Kind.FLOOR: [floor] if isinstance(floor, str) else [], Kind.ROBOT_MODEL: [k for k, _ in _model_keys(data)]}


def _model_keys(data):
    """[(key, index in robots:)] for raw scenario data: each robot model its robots name, once, where first named."""
    seen = {}
    robots = data.get('robots') if isinstance(data, dict) else None
    for i, r in enumerate(robots if isinstance(robots, list) else []):
        if isinstance(r, dict) and isinstance(r.get('model'), str):
            seen.setdefault(r['model'], i)
    return list(seen.items())


def _safe(text):
    import yaml as pyyaml
    try:
        return pyyaml.safe_load(text or '')
    except pyyaml.YAMLError:
        return None


def _site_of(record):
    data = _safe(text_of(record))
    return data.get('site') if isinstance(data, dict) else None


def _map_of(floor):
    return {'width_m': floor.map.width_m, 'height_m': floor.map.height_m, 'border': floor.map.border,
            'walls': [list(w) for w in floor.map.walls]}


def _graph_of(floor):
    """The floor in the route-graph shape the map preview draws, leaving out what cannot be drawn."""
    station_at = {s.node: s.name for s in floor.stations}
    nodes = [{'key': k, 'x_m': x, 'y_m': y, 'station': station_at.get(k),
              'kind': 'station' if k in station_at else 'waypoint'} for k, (x, y) in floor.nodes.items()]
    edges = []
    for e in floor.edges:
        try:
            a, b, width, options = type(floor).edge(e)
        except ScenarioError:
            continue
        edges.append({'from': a, 'to': b, 'width_m': width, 'one_way': bool(options.get('one_way')),
                      'max_speed_mps': options.get('max_speed')})
    zones = [{'name': z.name, 'kind': z.kind, 'polygon': {'coordinates': [[list(p) for p in z.polygon]]}}
             for z in floor.zones]
    return {'graph': {'nodes': nodes, 'edges': edges, 'zones': zones}, 'passing': list(floor.passing)}


def preview(scenario):
    """What the scenario describes, for drawing (the floor) and summing up (robots and workload). Tolerates
    references that do not hold: what cannot be drawn is left out."""
    floor = scenario.floor
    try:
        robots = [{'serial': r.serial, 'model': r.model, 'node': r.node} for r in scenario.robot_list()]
    except ScenarioError:
        robots = []
    try:
        missions = scenario.mission_list()
    except ScenarioError:
        missions = []
    span = (missions[-1].at - missions[0].at) if len(missions) > 1 else 0.0
    routes = Counter((m.source, m.destination) for m in missions)
    return {
        'map': _map_of(floor),
        **_graph_of(floor),
        'robots': robots,
        'models': [m.name for m in scenario.robot_models],
        'workload': {'missions': len(missions), 'span_s': span,
                     'per_hour': round(len(missions) / span * 3600, 1) if span else None,
                     'routes': [{'source': s, 'destination': d, 'count': n} for (s, d), n in routes.most_common()]},
        'site': scenario.site, 'floor': floor.name, 'duration_s': scenario.duration_s,
    }
