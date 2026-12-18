"""Changing maps: new drafts, publishing and rollback. Each function runs in one transaction with its audit
record, and the views call these rather than changing versions themselves."""
import hashlib
import json

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core import audit
from apps.core.models import AuditLog
from apps.site.models import Floor

from . import checks, graph, grid
from .models import FloorPlan, MapCurrent, MapEdge, MapNode, MapScan, MapVersion, MapZone


class MapError(ValueError):
    """A change that cannot be made; `findings` carries check results when those are the reason."""

    def __init__(self, message, findings=None):
        super().__init__(message)
        self.findings = findings


def version_snapshot(version):
    data = audit.snapshot(version)
    data['nodes'], data['edges'], data['zones'] = version.nodes.count(), version.edges.count(), version.zones.count()
    return data


def touch(user, version):
    """Marks a person as having changed a draft (FMS-SAF-10 needs to know)."""
    if getattr(user, 'is_authenticated', False):
        version.editors.add(user)


def _set_grid(version, normalised, yaml_text):
    version.grid_image.save(f'floor{version.floor_id}-{normalised["sha256"][:12]}.png',
                            ContentFile(normalised['png']), save=False)
    version.grid_yaml = yaml_text
    version.grid_sha256 = normalised['sha256']
    for field in ('resolution_m', 'origin_x_m', 'origin_y_m', 'origin_theta_rad', 'width_cells', 'height_cells'):
        setattr(version, field, normalised[field])


def create_from_grid(user, floor, yaml_text, image_bytes, reason=''):
    """A new draft for the floor from an uploaded ROS map (FMS-MAP-02). If the floor already has a current
    version, its route graph and zones are copied in, so a re-scan keeps the graph."""
    normalised = grid.normalise(yaml_text, image_bytes)
    with transaction.atomic():
        _drop_untouched_drafts(user, floor.pk)
        current = MapCurrent.objects.filter(floor=floor).select_related('version').first()
        version = MapVersion(floor=floor, reason=reason, created_by=user,
                             based_on=current.version if current else None)
        _set_grid(version, normalised, yaml_text)
        version.save()
        if current:
            _copy_graph(current.version, version)
        touch(user, version)
        audit.record(user, 'create', version, None, version_snapshot(version), reason=reason)
    return version


def create_from_copy(user, floor, source, reason=''):
    """A new draft for the floor with a copy of another version's grid, cell for cell, its corner at (0, 0): how
    a simulator run copies the floor it runs on into a site of its own (CONVENTIONS 160). The route graph is the
    caller's to write, moved by the same origin."""
    source.grid_image.open('rb')
    try:
        png = source.grid_image.read()
    finally:
        source.grid_image.close()
    normalised = {'png': png, 'sha256': source.grid_sha256, 'resolution_m': source.resolution_m, 'origin_x_m': 0.0,
                  'origin_y_m': 0.0, 'origin_theta_rad': 0.0, 'width_cells': source.width_cells,
                  'height_cells': source.height_cells}
    yaml_text = (f'image: copy.png\nresolution: {source.resolution_m}\norigin: [0.0, 0.0, 0.0]\n'
                 f'# copied from map version {source.pk}\n')
    with transaction.atomic():
        _drop_untouched_drafts(user, floor.pk)
        current = MapCurrent.objects.filter(floor=floor).select_related('version').first()
        version = MapVersion(floor=floor, reason=reason, created_by=user, based_on=current.version if current else None)
        _set_grid(version, normalised, yaml_text)
        version.save()
        touch(user, version)
        audit.record(user, 'create', version, None, version_snapshot(version), reason=reason)
    return version


def create_without_grid(user, floor, reason=''):
    """An empty draft for a floor no robot has scanned yet, so its route graph can be started (over a floor plan,
    say). The checks refuse to publish it until it has a grid. Only for a floor with nothing published: after
    that a draft starts from a published version."""
    with transaction.atomic():
        if MapCurrent.objects.filter(floor=floor).exists():
            raise MapError('This floor has a published map: make a draft from that instead.')
        version = MapVersion.objects.create(floor=floor, reason=reason, created_by=user)
        touch(user, version)
        audit.record(user, 'create', version, None, version_snapshot(version), reason=reason)
    return version


def replace_grid(user, version, yaml_text, image_bytes, reason=''):
    normalised = grid.normalise(yaml_text, image_bytes)
    with transaction.atomic():
        before = version_snapshot(version)
        _set_grid(version, normalised, yaml_text)
        version.save()
        touch(user, version)
        audit.record(user, 'replace_grid', version, *audit.changes(before, version_snapshot(version)), reason=reason)
    return version


def _copy_graph(source, target):
    made = {}
    for n in source.nodes.all():
        made[n.pk] = MapNode.objects.create(version=target, key=n.key, x_m=n.x_m, y_m=n.y_m, kind=n.kind,
                                            station_id=n.station_id)
    for e in source.edges.all():
        MapEdge.objects.create(version=target, from_node=made[e.from_node_id], to_node=made[e.to_node_id],
                               length_m=e.length_m, max_speed_mps=e.max_speed_mps, width_m=e.width_m, one_way=e.one_way)
    for z in source.zones.all():
        MapZone.objects.create(version=target, name=z.name, kind=z.kind, polygon=z.polygon, parameters=z.parameters)


def _same_content(a, b):
    fields = ('grid_sha256', 'resolution_m', 'origin_x_m', 'origin_y_m', 'origin_theta_rad')
    return all(getattr(a, f) == getattr(b, f) for f in fields) and graph.export(a) == graph.export(b)


def is_changed(draft):
    """Whether a draft differs from the version it was copied from: the draft that follows each publish is a copy
    until someone changes it."""
    return draft.based_on_id is None or not _same_content(draft, draft.based_on)


def _drop_untouched_drafts(user, floor_id, keep=None):
    """Removes the floor's drafts that are still just a copy of the version they came from, with no reason given:
    those made by publishing (_follow_with_draft) that nobody has changed. Left behind, one would be a copy of an
    old map, and publishing it would undo what was published since. keep: a version not to remove."""
    drafts = MapVersion.objects.filter(floor_id=floor_id, status=MapVersion.Status.DRAFT, reason='',
                                       based_on__isnull=False).exclude(pk=getattr(keep, 'pk', None)).exclude(
        scans__status__in=MapScan.OPEN)   # a robot is scanning for it
    for draft in drafts.select_for_update(of=('self',)):
        if not draft.drafts.exists() and _same_content(draft, draft.based_on):
            delete_draft(user, draft, 'an unchanged copy, replaced')


def _follow_with_draft(user, version):
    """After `version` becomes the floor's current one: a draft identical to it, to make the next changes in. A
    draft somebody has changed is kept instead, as it is."""
    _drop_untouched_drafts(user, version.floor_id)
    if not MapVersion.objects.filter(floor_id=version.floor_id, status=MapVersion.Status.DRAFT).exists():
        new_draft(user, version)


def new_draft(user, source, reason=''):
    """A draft copied from any version (usually the current one): same grid, graph and zones."""
    with transaction.atomic():
        _drop_untouched_drafts(user, source.floor_id, keep=source)
        version = MapVersion(floor_id=source.floor_id, based_on=source, reason=reason, created_by=user,
                             grid_yaml=source.grid_yaml, grid_sha256=source.grid_sha256,
                             resolution_m=source.resolution_m, origin_x_m=source.origin_x_m,
                             origin_y_m=source.origin_y_m, origin_theta_rad=source.origin_theta_rad,
                             width_cells=source.width_cells, height_cells=source.height_cells)
        version.grid_image.name = source.grid_image.name  # published grids never change, so the file is shared
        version.save()
        _copy_graph(source, version)
        audit.record(user, 'create', version, None, version_snapshot(version), reason=reason)
    return version


ALIGNMENT = ('m_per_px', 'x_m', 'y_m', 'theta_rad')


def plan_snapshot(plan):
    """For the audit log: everything but the picture's bytes (its sha256 says which picture it was)."""
    data = audit.snapshot(plan)
    del data['data']
    return data


def set_plan(user, floor, data, name=''):
    """Gives the floor this picture as its plan, in place of any it had. A different picture has to be lined up
    again. Raises apps.docs.pictures.NotAPicture."""
    from apps.docs.pictures import web_image
    data, content_type, width, height = web_image(data, name)
    digest = hashlib.sha256(data).hexdigest()
    with transaction.atomic():
        Floor.objects.select_for_update().get(pk=floor.pk)   # one change to a floor's plan at a time
        plan = FloorPlan.objects.filter(floor=floor).first()
        before = plan_snapshot(plan) if plan else None
        if plan is None:
            plan = FloorPlan(floor=floor)
        elif plan.sha256 != digest:
            for field in ALIGNMENT:
                setattr(plan, field, None)
        plan.data, plan.content_type, plan.name, plan.sha256 = data, content_type, (name or '')[:255], digest
        plan.width_px, plan.height_px, plan.uploaded_by = width, height, user
        plan.save()
        if before is None:
            audit.record(user, 'create', plan, None, plan_snapshot(plan))
        else:
            audit.record_update(user, plan, before, plan_snapshot(plan))
    return plan


def align_plan(user, plan, alignment):
    with transaction.atomic():
        before = plan_snapshot(plan)
        for field in ALIGNMENT:
            setattr(plan, field, alignment[field])
        plan.save(update_fields=[*ALIGNMENT, 'updated_at'])
        audit.record_update(user, plan, before, plan_snapshot(plan))
    return plan


def remove_plan(user, plan):
    with transaction.atomic():
        audit.record(user, 'delete', plan, plan_snapshot(plan), None)
        plan.delete()


def import_graph(user, version, document, reason=''):
    with transaction.atomic():
        before = version_snapshot(version)
        counts = graph.replace(version, document)
        touch(user, version)
        audit.record(user, 'import_graph', version, before, version_snapshot(version), reason=reason)
    return counts


def _zones_key(version):
    return sorted(json.dumps([z.name, z.kind, z.polygon, z.parameters], sort_keys=True) for z in version.zones.all())


def zones_changed(version):
    """Whether the version's zones differ from those robots use now (no current version: any zone is new)."""
    current = MapCurrent.objects.filter(floor_id=version.floor_id).select_related('version').first()
    return _zones_key(version) != (_zones_key(current.version) if current else [])


def hash_text(grid_sha256, resolution_m, origin, robot_graph):
    """The JSON text mapHash is the SHA-256 of (ICD, The map package): Python's json.dumps with sorted keys
    and its default spacing (', ' and ': '), ASCII only (other characters as \\uXXXX), floats as repr.
    grid_sha256 is the SHA-256 (hex) of the package's PNG bytes. docs/icd/map-hash-vectors.json has worked
    examples."""
    return json.dumps({'grid_sha256': grid_sha256, 'resolution_m': resolution_m, 'origin': list(origin),
                       'graph': robot_graph}, sort_keys=True)


def content_hash(version):
    body = hash_text(version.grid_sha256, version.resolution_m,
                     [version.origin_x_m, version.origin_y_m, version.origin_theta_rad], graph.for_robots(version))
    return hashlib.sha256(body.encode()).hexdigest()


def publish(user, version, *, acknowledge_warnings=False, reason=''):
    """Publishes a draft and makes it the floor's current version (FMS-MAP-01). A new draft identical to it follows.

    Refused while the checks find errors, and while they find warnings nobody has acknowledged. A version
    whose zones differ from the current ones must be published by someone who did not edit it (FMS-SAF-10:
    zone changes need a second approver)."""
    with transaction.atomic():
        Floor.objects.select_for_update().get(pk=version.floor_id)  # one publish or rollback per floor at a time
        version = MapVersion.objects.select_for_update().get(pk=version.pk)
        if version.is_published:
            raise MapError('This version is already published.')
        if version.scans.filter(status__in=MapScan.OPEN).exists():
            raise MapError('A robot is scanning for this draft: finish or throw away the scan first.')
        findings = checks.run(version)
        counts = checks.summary(findings)
        if counts['error']:
            raise MapError(f'The checks found {counts["error"]} error(s); fix them before publishing.', findings)
        if counts['warning'] and not acknowledge_warnings:
            raise MapError(f'The checks found {counts["warning"]} warning(s); read them and acknowledge them '
                           f'to publish.', findings)
        if zones_changed(version) and version.editors.filter(pk=getattr(user, 'pk', None)).exists():
            raise MapError('This version changes zones, so someone who did not edit it must publish it.')
        current = MapCurrent.objects.filter(floor_id=version.floor_id).first()
        previous = current.version_id if current else None
        now = timezone.now()
        version.number = (MapVersion.objects.filter(floor_id=version.floor_id).aggregate(n=Max('number'))['n'] or 0) + 1
        version.status = MapVersion.Status.PUBLISHED
        version.published_by, version.published_at = user, now
        version.stations = graph.stations_export(version)   # before the hash: robots receive them as hashed
        version.content_sha256 = content_hash(version)
        if reason:
            version.reason = reason
        version.save()
        if current:
            current.version, current.since, current.set_by = version, now, user
            current.sequence += 1
            current.save()
        else:
            MapCurrent.objects.create(floor_id=version.floor_id, version=version, since=now, set_by=user)
        audit.record(user, 'publish', version,
                     {'status': 'draft', 'current_version': previous},
                     {'status': 'published', 'number': version.number, 'current_version': version.pk,
                      'content_sha256': version.content_sha256, 'warnings_acknowledged': counts['warning']},
                     reason=reason or version.reason)
        _follow_with_draft(user, version)
    return version


# Zones whose area restricts robots: a rollback that leaves any part of one uncovered loosens the rules.
RESTRICTING = (MapZone.Kind.KEEP_OUT, MapZone.Kind.UV_PROHIBITED, MapZone.Kind.NO_STOP, MapZone.Kind.ONE_WAY,
               MapZone.Kind.NO_CAMERA)
COVER_TOLERANCE_M2 = 0.01   # a sliver this small, from rounding, is not a loosening


def loosened(current, target):
    """What making target current instead of current would loosen, in words ('' if nothing): a restricting zone
    removed or shrunk (one-way: also its direction changed), a slow zone's speed raised or area shrunk, or the
    UV-permitted area grown. Tightening is not reported."""
    from shapely.geometry import shape
    from shapely.ops import unary_union

    def zones(version, kind):
        return [z for z in version.zones.all() if z.kind == kind]

    def area(zs):
        return unary_union([shape(z.polygon) for z in zs]) if zs else None

    found = []
    for kind in RESTRICTING:
        before, after = zones(current, kind), zones(target, kind)
        if kind == MapZone.Kind.ONE_WAY:
            for z in before:   # the same way through the same place, or the rule is not the same rule
                if not any(t.parameters == z.parameters and shape(t.polygon).buffer(1e-6).covers(shape(z.polygon))
                           for t in after):
                    found.append(f'one-way zone {z.name} removed or changed')
            continue
        lost = area(before)
        if lost is not None:
            kept = area(after)
            if kept is not None:
                lost = lost.difference(kept)
            if lost.area > COVER_TOLERANCE_M2:
                found.append(f'{MapZone.Kind(kind).label.lower()} area reduced by {lost.area:.1f} m²')
    for z in zones(current, MapZone.Kind.SLOW):
        limit = z.parameters.get('max_speed_mps')
        cover = area([t for t in zones(target, MapZone.Kind.SLOW)
                      if limit is None or (t.parameters.get('max_speed_mps') or 1e9) <= limit])
        left = shape(z.polygon) if cover is None else shape(z.polygon).difference(cover)
        if left.area > COVER_TOLERANCE_M2:
            found.append(f'slow zone {z.name} removed, shrunk or made faster')
    allowed_before, allowed_after = area(zones(current, MapZone.Kind.UV_PERMITTED)), area(zones(target, MapZone.Kind.UV_PERMITTED))
    if allowed_after is not None:
        grown = allowed_after if allowed_before is None else allowed_after.difference(allowed_before)
        if grown.area > COVER_TOLERANCE_M2:
            found.append(f'UV-permitted area grown by {grown.area:.1f} m²')
    return '; '.join(found)


class SecondPersonNeeded(MapError):
    """A rollback that loosens zones, recorded as asked for: someone else must confirm it."""


def rollback(user, floor, version, reason):
    """Makes an earlier published version the floor's current one again (FMS-MAP-04). No published version is
    changed, only the pointer; the floor's draft, if nobody has changed it, becomes a copy of this version.

    A rollback that loosens zones (loosened) needs a second person, as publishing a zone change does
    (FMS-SAF-10): the first person's rollback is recorded as asked for (audit action rollback_requested) and
    refused; someone else rolling back the same floor to the same version, while the floor's map has not
    moved since, confirms it. A rollback that only tightens, or leaves zones alone, goes through at once."""
    if not reason or not reason.strip():
        raise MapError('Say why the map is being rolled back.')
    asked = None
    with transaction.atomic():
        Floor.objects.select_for_update().get(pk=floor.pk)
        if version.floor_id != floor.pk:
            raise MapError('That version is for another floor.')
        if not version.is_published:
            raise MapError('Only a published version can be rolled back to.')
        current = MapCurrent.objects.select_for_update().filter(floor=floor).first()
        if current is None:
            raise MapError('This floor has no current map to roll back from.')
        if current.version_id == version.pk:
            raise MapError('That version is already the current one.')
        looser = loosened(current.version, version)
        if looser:
            requests = AuditLog.objects.filter(action='rollback_requested', object_type='map.mapcurrent',
                                               object_id=str(current.pk), at__gte=current.since,
                                               after__version=version.pk)
            if not requests.exclude(user=user).exclude(user__isnull=True).exists():
                asked = looser
        if asked is None:
            previous = current.version_id
            current.version, current.since, current.set_by = version, timezone.now(), user
            current.sequence += 1
            current.save()
            audit.record(user, 'rollback', current, {'version': previous}, {'version': version.pk}, reason=reason)
            _follow_with_draft(user, version)
    if asked is not None:
        with transaction.atomic():
            audit.record(user, 'rollback_requested', current, {'version': current.version_id},
                         {'version': version.pk, 'loosens': asked}, reason=reason)
        raise SecondPersonNeeded(f'This rollback loosens zones ({asked}), so a second person must confirm it: '
                                 f'someone else rolls back to the same version. Your request is recorded.')
    return current


def delete_draft(user, version, reason=''):
    if version.scans.filter(status__in=MapScan.OPEN).exists():
        raise MapError('A robot is scanning for this draft: finish or throw away the scan first.')
    with transaction.atomic():
        before = version_snapshot(version)
        audit.record(user, 'delete', version, before, None, reason=reason)
        version.delete()
