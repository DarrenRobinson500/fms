"""One set of floors (CONVENTIONS 160): a scenario runs on a floor of the Sites page, named `floor: Site / Floor`.

A run never changes that floor (91): its setup copies the map version it runs on, grid cell for cell and route
graph, stations and zones, into the scenario's own site (apps.sim.setup). Which version: a published scenario's,
the floor's published map as it was when the scenario was published; a draft scenario's, the floor's draft if it
has one (so a floor can be tried before it goes live), else its published map.

The library's floors (scenarios/floors/<key>.yaml) are real floors too: the first time one is named, it is made
from its file, on a site of its own ("Library <key>"; the four week floors share "Library week"), with its map
drawn from the file's walls and published. From then on it is a floor like any other, changed on the Sites page;
the file is only where it came from. `floor: <key>` names a library floor, so the library's scenarios and the
worlds of runs before 2026-12-17 still read.
"""
import re

from django.db import transaction

from apps.core import audit
from apps.map import graph as route_graph
from apps.map import services as map_services
from apps.map.models import MapCurrent, MapVersion
from apps.site.models import Floor, Site, Station

SEPARATOR = ' / '
LIBRARY_PREFIX = 'Library '
LIBRARY_REASON = 'library floor'


def split(ref):
    """(site name, floor name) for 'Site / Floor', or None."""
    if not isinstance(ref, str) or SEPARATOR not in ref:
        return None
    site, floor = ref.rsplit(SEPARATOR, 1)
    return (site.strip(), floor.strip()) if site.strip() and floor.strip() else None


def ref_of(floor):
    return f'{floor.site.name}{SEPARATOR}{floor.name}'


def library_site_name(key):
    """The site a library floor is made on: one for each floor, the floors of one building together."""
    return LIBRARY_PREFIX + re.sub(r'_level\d+$', '', key)


def _library_spec(key):
    from .scenario import diagnose_part, library_part
    text = library_part('floor', key)
    if text is None:
        return None
    spec, problems = diagnose_part('floor', text)
    return spec if spec is not None and not problems else None


def library_edge_speed():
    """What an edge with no max_speed in a library floor file runs at: there it meant the robot model's top speed,
    so the fastest of the library's models (the FMS takes the slower of edge and model)."""
    from .scenario import PART_DIRS, diagnose_part
    speeds = []
    for path in sorted(PART_DIRS['robot_model'].glob('*.yaml')):
        spec, _ = diagnose_part('robot_model', path.read_text(encoding='utf-8'))
        if spec is not None:
            speeds.append(spec.max_speed_mps)
    return max(speeds, default=1.0)


@transaction.atomic
def library_floor(key):
    """The library floor `key` as a real floor, made from its file the first time: its site, the floor, its
    stations, and its map published. None if there is no such file, or it does not load."""
    spec = _library_spec(key)
    if spec is None:
        return None
    site_name = library_site_name(key)
    floor = Floor.objects.select_related('site').filter(site__name=site_name, name=spec.name).first()
    if floor is not None:
        return floor
    from .setup import _graph_document, render_grid
    site = Site.objects.select_for_update().filter(name=site_name).first()
    if site is None:
        site = Site.objects.create(name=site_name)
        audit.record(None, 'create', site, None, audit.snapshot(site), reason=f'{LIBRARY_REASON} {key}')
    floor = Floor.objects.create(site=site, name=spec.name, level=spec.level)
    audit.record(None, 'create', floor, None, audit.snapshot(floor), reason=f'{LIBRARY_REASON} {key}')
    for s in spec.stations:
        x, y = spec.nodes[s.node]
        station = Station.objects.create(floor=floor, name=s.name, kind=s.kind, x_m=x, y_m=y)
        audit.record(None, 'create', station, None, audit.snapshot(station), reason=f'{LIBRARY_REASON} {key}')
    reason = f'{LIBRARY_REASON} {key}: made from scenarios/floors/{key}.yaml'
    yaml_text, pgm = render_grid(spec)
    version = map_services.create_from_grid(None, floor, yaml_text, pgm, reason=reason)
    route_graph.replace(version, _graph_document(spec, library_edge_speed()))
    map_services.publish(None, version, acknowledge_warnings=True, reason=reason)
    return Floor.objects.select_related('site').get(pk=floor.pk)


def find(ref):
    """The Floor a scenario names: 'Site / Floor', or a library floor's key (made the first time). None if none."""
    named = split(ref)
    if named is not None:
        return Floor.objects.select_related('site').filter(site__name=named[0], name=named[1]).first()
    if isinstance(ref, str) and re.fullmatch(r'[a-z0-9_]+', ref):
        return library_floor(ref)
    return None


def published_version(floor):
    current = MapCurrent.objects.filter(floor=floor).select_related('version').first()
    return current.version if current else None


def draft_version(floor):
    """The floor's draft with a grid (a run needs one) that someone has changed, the newest if there are several,
    or None: the copy that follows each publish is the published map, not a draft to try."""
    drafts = (MapVersion.objects.filter(floor=floor, status=MapVersion.Status.DRAFT, width_cells__gt=0)
              .select_related('based_on').order_by('-created_at'))
    return next((d for d in drafts if map_services.is_changed(d)), None)


def version_of(ref, drafts):
    """(Floor, MapVersion) a scenario naming ref runs on: with drafts, the floor's draft if it has one. Either may
    be None."""
    floor = find(ref)
    if floor is None:
        return None, None
    version = (draft_version(floor) if drafts else None) or published_version(floor)
    return floor, version


def text(ref, drafts=False):
    """The floor as a scenario's world holds it (scenarios/floors/ format, its corner at (0, 0)), with the map
    version it came from (map_version:), or None if there is no such floor or nothing to run on."""
    from .layouts import floor_from_map
    _, version = version_of(ref, drafts)
    if version is None or not version.width_cells:
        return None
    return floor_from_map(version) + f'map_version: {version.pk}\n'


def part(ref, drafts):
    """parts' floor entry: {name, site, floor, version, map_version, sha256, draft}."""
    floor, version = version_of(ref, drafts)
    if version is None:
        return {'name': ref, 'version': None, 'map_version': None, 'sha256': None, 'draft': False}
    return {'name': ref, 'site': floor.site.name, 'floor': floor.name, 'version': version.number,
            'map_version': version.pk, 'sha256': version.content_sha256 or version.grid_sha256,
            'draft': version.status == MapVersion.Status.DRAFT}


def choices():
    """Every floor a scenario may name, as 'Site / Floor': those with a map, the simulator's own sites left out."""
    floors = (Floor.objects.select_related('site').filter(site__is_simulated=False, map_versions__width_cells__gt=0)
              .distinct().order_by('site__name', 'level'))
    return [ref_of(f) for f in floors]
