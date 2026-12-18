"""Keeps SimScenario in step with the library: the files in scenarios/ and its robot_models/ folder (the files are
the source: FMS-DEV-05). A library robot model is also the FMS's RobotModel with its key (CONVENTIONS 159), written
from its file. The library's floors (scenarios/floors/) are made into real floors of the Sites page the first time
(apps.sim.floors, CONVENTIONS 160), and are that page's from then on."""
from .models import SimScenario
from .robot_models import ModelRefused, write_row
from .scenario import ScenarioError, available, diagnose_part, library_part, parse

KINDS = (SimScenario.Kind.ROBOT_MODEL, SimScenario.Kind.SCENARIO)   # parts first
FOLDERS = {SimScenario.Kind.SCENARIO: 'scenarios/', SimScenario.Kind.FLOOR: 'scenarios/floors/',
           SimScenario.Kind.ROBOT_MODEL: 'scenarios/robot_models/'}


def library_floors():
    """Makes each library floor not yet on the Sites page. Returns {'scenarios/floors/key.yaml': problem}."""
    from .floors import library_floor
    problems = {}
    for key, text, _ in available(SimScenario.Kind.FLOOR):
        if library_floor(key) is None:
            spec, found = diagnose_part(SimScenario.Kind.FLOOR, text)
            problems[f'{FOLDERS[SimScenario.Kind.FLOOR]}{key}.yaml'] = ('; '.join(p['message'] for p in found)
                                                                        or 'it does not load')
    return problems


def sync():
    """Adds and updates the library from the files. Returns {'folder/key.yaml': problem} for files that do not
    load. Anything made on the site is never touched: a file with its name is reported instead."""
    problems = library_floors()
    model_names = {}   # robot model name -> key: no two models may share a name (it is the FMS's RobotModel)
    for kind in KINDS:
        taken = set(SimScenario.objects.filter(kind=kind, source=SimScenario.Source.SITE).values_list('name', flat=True))
        for key, text, sha in available(kind):
            where = f'{FOLDERS[kind]}{key}.yaml'
            if key in taken:
                problems[where] = f'something made on this site is already called {key}; rename the file.'
                continue
            description = ''
            if kind == SimScenario.Kind.SCENARIO:
                try:
                    scenario = parse(text, where, library_part)
                except ScenarioError as exc:
                    problems[where] = str(exc)
                    continue
                if scenario.name != key:
                    problems[where] = f'it says its name is {scenario.name}; the two must match.'
                    continue
                description = scenario.description
            else:
                spec, found = diagnose_part(kind, text)
                if spec is None or found:
                    problems[where] = '; '.join(p['message'] for p in found)
                    continue
                description = spec.name
                if kind == SimScenario.Kind.ROBOT_MODEL:
                    if spec.name in model_names:
                        problems[where] = f'{model_names[spec.name]} is also called {spec.name}; names must differ.'
                        continue
                    model_names[spec.name] = key
            if kind == SimScenario.Kind.ROBOT_MODEL:
                try:
                    write_row(key, text, reason=f'robot model library ({where})')
                except ModelRefused as exc:
                    problems[where] = str(exc)
                    continue
            SimScenario.objects.update_or_create(kind=kind, name=key, defaults={
                'description': description, 'yaml': text, 'sha256': sha, 'source': SimScenario.Source.LIBRARY})
    return problems
