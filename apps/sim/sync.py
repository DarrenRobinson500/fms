"""Keeps SimScenario in step with the files in scenarios/ (the files are the source: FMS-DEV-05)."""
from .models import SimScenario
from .scenario import ScenarioError, available, parse


def sync():
    """Adds and updates scenarios from the files. Returns {name: problem} for files that do not load."""
    problems = {}
    for name, text, sha in available():
        try:
            scenario = parse(text, f'{name}.yaml')
        except ScenarioError as exc:
            problems[name] = str(exc)
            continue
        if scenario.name != name:
            problems[name] = f'{name}.yaml says its name is {scenario.name}; the two must match.'
            continue
        SimScenario.objects.update_or_create(name=name, defaults={'description': scenario.description,
                                                                  'yaml': text, 'sha256': sha})
    return problems
