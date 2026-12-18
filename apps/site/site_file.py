"""Site files (step 4 of the scenario editor plan): a whole site as one YAML file, to keep, compare, or carry
to another FMS. Exported from the site's panel on the Sites page (Export); imported there (Import) in two steps,
a plan that shows what would change and an apply that makes exactly those changes.

    # FMS site file
    site: Hospital
    time_zone: Australia/Sydney
    floors:
      - name: Ground
        level: 0
        stations:
          - {name: Pharmacy, kind: pickup, x: 1, y: 1, heading: 0}
        route_graph:           # the floor's current map's route graph, as the Sites page's YAML writes it
          nodes:
            A: [1, 1]
          ...

What an import may do, and no more: add and update the site, floors and stations (matched by name); and,
where a floor's route graph differs from its current map's, make a new draft map version (from the current
one, with the file's graph) for someone to check and publish on the Sites page. It never publishes a map,
never deletes anything (what the file leaves out is kept, and the plan says so), and never touches robots.
Everything it changes is audited, with the reason 'site file'."""
import hashlib
import json

import yaml
from django.db import transaction

from apps.core import audit
from apps.core.permissions import user_has_capability
from apps.map import graph, graph_yaml
from apps.map.models import MapCurrent, MapVersion

from . import scope
from .models import Floor, Site, Station

REASON = 'site file'
SITE_KEYS = {'site', 'time_zone', 'floors'}
FLOOR_KEYS = {'name', 'level', 'stations', 'route_graph'}
STATION_KEYS = {'name', 'kind', 'x', 'y', 'heading', 'active'}


class SiteFileError(ValueError):
    pass


def _n(x):
    x = float(x)
    return int(x) if x.is_integer() else round(x, 4)


def _map_of(floor):
    """The version a floor's route graph is taken from and drafted from: its current one, else its latest."""
    current = MapCurrent.objects.filter(floor=floor).select_related('version').first()
    if current:
        return current.version
    return MapVersion.objects.filter(floor=floor).order_by('-created_at').first()


def export(site):
    """The site as a site file's text."""
    out = [f'# FMS site file: {site.name}. Import it on the Sites page (the site\'s Import): plan, then apply.',
           f'site: {_flow(site.name)}', f'time_zone: {site.time_zone}', 'floors:']
    floors = list(Floor.objects.filter(site=site).order_by('level', 'name'))
    for floor in floors:
        out += [f'  - name: {_flow(floor.name)}', f'    level: {floor.level}']
        stations = list(Station.objects.filter(floor=floor).order_by('name'))
        out.append('    stations:' if stations else '    stations: []')
        for s in stations:
            entry = {'name': s.name, 'kind': s.kind, 'x': _n(s.x_m), 'y': _n(s.y_m), 'heading': _n(s.theta_rad)}
            if not s.is_active:
                entry['active'] = False
            out.append(f'      - {_flow(entry)}')
        version = _map_of(floor)
        if version is not None:
            label = f'v{version.number}' if version.number else f'draft {version.pk}'
            out.append(f'    route_graph:           # from map {label}')
            out += [f'      {line}' for line in graph_yaml.to_yaml(graph.export(version)).splitlines() if line.strip()]
    if not floors:
        out[-1] = 'floors: []'
    return '\n'.join(out) + '\n'


def _flow(value):
    return yaml.safe_dump([value], default_flow_style=True, width=10_000, allow_unicode=True).strip()[1:-1] \
        if not isinstance(value, (list, dict)) else \
        yaml.safe_dump(value, default_flow_style=True, sort_keys=False, width=10_000, allow_unicode=True).strip()


def plan(user, text):
    """{'actions': [...], 'errors': [...], 'token'}: what importing the text would do, worked out by doing it
    and undoing it. Each action: {'what', 'do' (create, update, unchanged, draft, keep or skip), 'detail'}."""
    with transaction.atomic():
        point = transaction.savepoint()
        try:
            result = _import(user, text)
        finally:
            transaction.savepoint_rollback(point)
    return result


def apply(user, text, token):
    """Makes the changes plan() showed, all or nothing. Refused (SiteFileError) if the file has errors, or if
    what it would do is no longer what was planned (token): something changed since; plan again."""
    with transaction.atomic():
        point = transaction.savepoint()
        result = _import(user, text)
        if result['errors'] or result['token'] != token:
            transaction.savepoint_rollback(point)
            if result['errors']:
                raise SiteFileError('The file has problems: plan it again to see them.')
            raise SiteFileError('What this file would do has changed since it was planned: plan it again.')
        transaction.savepoint_commit(point)
    return result


def _token(text, actions):
    return hashlib.sha256((text + json.dumps(actions, sort_keys=True)).encode()).hexdigest()


def _import(user, text):
    actions, errors = [], []

    def act(what, do, detail=''):
        actions.append({'what': what, 'do': do, 'detail': detail})

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return {'actions': [], 'errors': [f'Not valid YAML: {exc}'], 'token': None}
    if not isinstance(data, dict) or not isinstance(data.get('site'), str):
        return {'actions': [], 'errors': ['A site file is a mapping with site: (its name) and floors:.'], 'token': None}
    extra = set(data) - SITE_KEYS
    if extra:
        errors.append(f'{", ".join(sorted(extra))}: not part of a site file (it has {", ".join(sorted(SITE_KEYS))}).')
    floors = data.get('floors') or []
    if not isinstance(floors, list):
        return {'actions': [], 'errors': ['floors is a list.'], 'token': None}

    site = Site.objects.filter(name=data['site']).first()
    if site is None:
        if not scope.everywhere(user):
            errors.append(f'There is no site {data["site"]}, and only someone who works everywhere may add one.')
            return {'actions': actions, 'errors': errors, 'token': None}
        site = Site(name=data['site'], created_by=user)
        if data.get('time_zone'):
            site.time_zone = data['time_zone']
        site.full_clean()
        site.save()
        audit.record(user, 'create', site, None, audit.snapshot(site), reason=REASON)
        act(f'Site {site.name}', 'create')
    else:
        if site.is_simulated:
            errors.append(f'{site.name} is a simulator site: change it through its scenario.')
        if not scope.whole_site(user, site.pk):
            errors.append(f'You do not have the whole of {site.name}, so you may not import it.')
        if errors:
            return {'actions': actions, 'errors': errors, 'token': None}
        if data.get('time_zone') and data['time_zone'] != site.time_zone:
            before = audit.snapshot(site)
            site.time_zone = data['time_zone']
            site.full_clean()
            site.save()
            audit.record_update(user, site, before, audit.snapshot(site), reason=REASON)
            act(f'Site {site.name}', 'update', f'time zone {site.time_zone}')
        else:
            act(f'Site {site.name}', 'unchanged')

    named = set()
    for i, f in enumerate(floors):
        if not isinstance(f, dict) or not isinstance(f.get('name'), str) or set(f) - FLOOR_KEYS:
            errors.append(f'Floor {i + 1}: a floor has name, level, stations and route_graph.')
            continue
        named.add(f['name'])
        floor = _floor(user, site, f, act, errors)
        if floor is None:
            continue
        _stations(user, floor, f.get('stations') or [], act, errors)
        if f.get('route_graph') is not None:
            _route_graph(user, floor, f['route_graph'], act, errors)
    for floor in Floor.objects.filter(site=site).exclude(name__in=named):
        act(f'Floor {floor.name}', 'keep', 'not in the file: kept (an import never deletes)')
    if errors:
        return {'actions': actions, 'errors': errors, 'token': None}
    return {'actions': actions, 'errors': [], 'token': _token(text, actions)}


def _floor(user, site, f, act, errors):
    level = f.get('level', 0)
    if not isinstance(level, int):
        errors.append(f'Floor {f["name"]}: level is a whole number.')
        return None
    floor = Floor.objects.filter(site=site, name=f['name']).first()
    if floor is None:
        if Floor.objects.filter(site=site, level=level).exists():
            errors.append(f'Floor {f["name"]}: {site.name} already has a floor at level {level}.')
            return None
        floor = Floor.objects.create(site=site, name=f['name'], level=level, created_by=user)
        audit.record(user, 'create', floor, None, audit.snapshot(floor), reason=REASON)
        act(f'Floor {floor.name}', 'create', f'level {level}')
    elif floor.level != level:
        if Floor.objects.filter(site=site, level=level).exclude(pk=floor.pk).exists():
            errors.append(f'Floor {f["name"]}: {site.name} already has another floor at level {level}.')
            return None
        before = audit.snapshot(floor)
        floor.level = level
        floor.save()
        audit.record_update(user, floor, before, audit.snapshot(floor), reason=REASON)
        act(f'Floor {floor.name}', 'update', f'level {level}')
    else:
        act(f'Floor {floor.name}', 'unchanged')
    return floor


def _stations(user, floor, stations, act, errors):
    kinds = {k for k, _ in Station.Kind.choices}
    named = set()
    for i, s in enumerate(stations):
        where = f'Floor {floor.name}, station {i + 1}'
        if not isinstance(s, dict) or not {'name', 'kind', 'x', 'y'} <= set(s) or set(s) - STATION_KEYS:
            errors.append(f'{where}: a station is {{name, kind, x, y}}, with heading and active if you like.')
            continue
        if s['kind'] not in kinds:
            errors.append(f'{where}: kind is one of {", ".join(sorted(kinds))}.')
            continue
        if not all(isinstance(s.get(k, 0), (int, float)) and not isinstance(s.get(k, 0), bool) for k in ('x', 'y', 'heading')):
            errors.append(f'{where}: x, y and heading are numbers.')
            continue
        named.add(s['name'])
        values = {'kind': s['kind'], 'x_m': float(s['x']), 'y_m': float(s['y']),
                  'theta_rad': float(s.get('heading', 0)), 'is_active': bool(s.get('active', True))}
        station = Station.objects.filter(floor=floor, name=s['name']).first()
        what = f'Station {s["name"]} on {floor.name}'
        if station is None:
            station = Station.objects.create(floor=floor, name=s['name'], created_by=user, **values)
            audit.record(user, 'create', station, None, audit.snapshot(station), reason=REASON)
            act(what, 'create', f'{s["kind"]} at ({_n(s["x"])}, {_n(s["y"])})')
            continue
        changed = [k for k, v in values.items() if getattr(station, k) != v]
        if not changed:
            act(what, 'unchanged')
            continue
        before = audit.snapshot(station)
        for k in changed:
            setattr(station, k, values[k])
        station.full_clean()
        station.save()
        audit.record_update(user, station, before, audit.snapshot(station), reason=REASON)
        act(what, 'update', ', '.join(changed))
    for station in Station.objects.filter(floor=floor).exclude(name__in=named):
        act(f'Station {station.name} on {floor.name}', 'keep', 'not in the file: kept (an import never deletes)')


def _route_graph(user, floor, data, act, errors):
    what = f'Route graph of {floor.name}'
    source = _map_of(floor)
    if source is None:
        act(what, 'skip', 'the floor has no map yet: reload its map from a ROS map on the Sites page, then import again')
        return
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    found = graph_yaml.check(source, text)
    if found['errors']:
        errors.extend(f'{what}: {p["message"]}' for p in found['errors'])
        return
    if found['graph'] == graph.export(source):
        act(what, 'unchanged')
        return
    if not user_has_capability(user, 'site', 'maps'):
        errors.append(f'{what}: it differs from the map, and making a draft map needs the Site admin function (site.maps).')
        return
    from apps.map import services
    label = f'v{source.number}' if source.number else f'draft {source.pk}'
    draft = services.new_draft(user, source, reason=REASON)
    services.import_graph(user, draft, found['graph'], reason=REASON)
    act(what, 'draft', f'a new draft from map {label} with the file\'s route graph, to check and publish on the Sites page')
