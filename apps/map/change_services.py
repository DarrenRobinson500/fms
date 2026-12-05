"""Deciding on map changes (FMS-MCH-02, 03): what a person does with what fleetcore found (apps.map.changes).

Approving a proposed (static) change builds a new version from the floor's current one, with the change made:
- an obstacle: its cells marked occupied in the grid; an edge it leaves too narrow for every robot model is
  removed, and one it narrows less is given the width left (so models that fit still use it);
- free space: its cells marked free (the route graph is left alone: new edges are a person's to draw);
then publishes it through the ordinary publish, with its checks (warnings must be acknowledged by the
approver, errors refuse it). Missions still queued are checked against the new map, and those it makes
impossible are rejected with the reason. Robots get the new map when each is idle (apps.map.push).

Rejecting leaves the map as it is: what was seen stays in the dynamic layer, narrowing or closing its edges,
until a robot sees the place clear. Clearing (any open change, and the only way a hazard ends) lifts it
at once: a person says it is gone. Every decision is audited (build spec rule 8)."""
import io
import math

import numpy as np
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from PIL import Image

from apps.core import audit
from apps.fleet import alerts

from . import grid as grids
from . import services
from .models import MapChange, MapCurrent, MapEdge

MAP_REJECTION_CODES = ('not_on_map', 'unreachable', 'uv_prohibited')


class ChangeError(ValueError):
    def __init__(self, message, findings=None):
        super().__init__(message)
        self.findings = findings


def _snapshot(change):
    return {'status': change.status, 'klass': change.klass, 'x_m': round(change.x_m, 3), 'y_m': round(change.y_m, 3),
            'radius_m': round(change.radius_m, 3), 'edges': change.edges, 'passes': change.passes,
            'robots': change.robots, 'published': change.published_id}


def _locked(change):
    return MapChange.objects.select_for_update().get(pk=change.pk)


def _paint(version, change, value):
    """Marks the change's disc in a draft's grid (value: grids.OCCUPIED or grids.FREE)."""
    g = grids.Grid.of(version)
    if g is None:
        return 0
    cells = g.cells.copy()
    r = change.radius_m
    painted = 0
    steps = max(1, math.ceil(2 * r / (g.resolution / 2)))
    for i in range(steps + 1):
        for j in range(steps + 1):
            x = change.x_m - r + 2 * r * i / steps
            y = change.y_m - r + 2 * r * j / steps
            if math.hypot(x - change.x_m, y - change.y_m) > r:
                continue
            rc = g.cell(x, y)
            if rc is not None and cells[rc] != value:
                cells[rc] = value
                painted += 1
    if painted:
        buf = io.BytesIO()
        Image.fromarray(np.asarray(cells, dtype=np.uint8), mode='L').save(buf, format='PNG', optimize=True)
        png = buf.getvalue()
        import hashlib
        sha = hashlib.sha256(png).hexdigest()
        version.grid_image.save(f'floor{version.floor_id}-{sha[:12]}.png', ContentFile(png), save=False)
        version.grid_sha256 = sha
        version.save()
    return painted


def _apply(draft, change):
    """Makes the change in a draft. Returns what was done, for the audit record."""
    done = {'cells': 0, 'removed': [], 'narrowed': []}
    if change.kind == MapChange.Kind.OBSTACLE:
        from apps.robot.models import RobotModel
        done['cells'] = _paint(draft, change, grids.OCCUPIED)
        narrowest = min(RobotModel.objects.values_list('min_run_width_m', flat=True), default=0.0)
        left = {(a, b): w for a, b, w in change.edges}
        for e in MapEdge.objects.filter(version=draft).select_related('from_node', 'to_node'):
            pair = tuple(sorted((e.from_node.key, e.to_node.key)))
            if pair not in left:
                continue
            if left[pair] < narrowest or left[pair] <= 0:
                e.delete()
                done['removed'].append(list(pair))
            elif left[pair] < e.width_m:
                e.width_m = left[pair]
                e.save()
                done['narrowed'].append([*pair, left[pair]])
    elif change.kind == MapChange.Kind.FREE_SPACE:
        done['cells'] = _paint(draft, change, grids.FREE)
    return done


def approve(user, change, *, acknowledge_warnings=False, reason=''):
    """Approves a proposed change into a new published version. Returns (the version, ids of queued missions
    it made impossible, now rejected). ChangeError if it is not proposed or the new version's checks refuse it
    (with their findings); nothing is kept then."""
    with transaction.atomic():
        change = _locked(change)
        if change.status != MapChange.Status.PROPOSED:
            raise ChangeError(f'Only a proposed change can be approved; this one is {change.get_status_display().lower()}.')
        current = MapCurrent.objects.select_related('version').filter(floor_id=change.floor_id).first()
        if current is None:
            raise ChangeError('Its floor has no current map.')
        before = _snapshot(change)
        why = reason.strip() or f'Map change {change.pk}: {change.get_kind_display().lower()} at ' \
                                f'({change.x_m:.1f}, {change.y_m:.1f}), seen on {change.passes} passes by ' \
                                f'{len(change.robots)} robots'
        draft = services.new_draft(user, current.version, reason=why)
        done = _apply(draft, change)
        services.touch(user, draft)
        try:
            version = services.publish(user, draft, acknowledge_warnings=acknowledge_warnings, reason=why)
        except services.MapError as exc:   # leaving the block undoes the draft too
            raise ChangeError(str(exc), exc.findings)
        change.status, change.published = MapChange.Status.APPROVED, version
        change.decided_by, change.decided_at, change.reason = user, timezone.now(), why
        change.save()
        audit.record(user, 'approve', change, before, {**_snapshot(change), 'made': done}, reason=why)
        alerts.clear_alert(f'map_change:{change.pk}')
        rejected = revalidate(version)
    return version, rejected


def revalidate(version):
    """Checks the floor's queued missions against a new version (FMS-MCH-03): one it makes impossible (a
    station no longer on the map, or no longer reachable) is rejected with the reason. Returns their ids."""
    from apps.mission.intake import Rejected, transition, validate
    from apps.mission.models import Mission, Status
    from apps.mission import routing
    routing.forget()
    now = timezone.now()
    out = []
    for mission in Mission.objects.select_for_update().filter(floor_id=version.floor_id, status=Status.QUEUED,
                                                               robot__isnull=True):
        try:
            validate(mission, now)
        except Rejected as exc:
            if exc.code not in MAP_REJECTION_CODES:
                continue   # the queue or a time window, not the map: dispatch judges those as it goes
            mission.rejection_code, mission.rejection = exc.code, f'map v{version.number}: {exc}'
            transition(mission, Status.REJECTED, reason=mission.rejection, at=now)
            mission.ended_at = now
            mission.save()
            out.append(mission.pk)
    return out


def reject(user, change, reason):
    if not reason or not reason.strip():
        raise ChangeError('Say why the change is rejected.')
    with transaction.atomic():
        change = _locked(change)
        if change.status != MapChange.Status.PROPOSED:
            raise ChangeError(f'Only a proposed change can be rejected; this one is {change.get_status_display().lower()}.')
        before = _snapshot(change)
        change.status, change.decided_by, change.decided_at, change.reason = \
            MapChange.Status.REJECTED, user, timezone.now(), reason.strip()
        change.save()
        audit.record(user, 'reject', change, before, _snapshot(change), reason=reason)
        alerts.clear_alert(f'map_change:{change.pk}')
    return change


def clear(user, change, reason):
    """A person says what was seen is gone (a hazard cleaned up, a trolley moved): lifts its block now."""
    if not reason or not reason.strip():
        raise ChangeError('Say what was done, or why it is cleared.')
    with transaction.atomic():
        change = _locked(change)
        if not change.is_open:
            raise ChangeError(f'This change is already {change.get_status_display().lower()}.')
        before = _snapshot(change)
        change.status, change.decided_by, change.decided_at, change.reason = \
            MapChange.Status.CLEARED, user, timezone.now(), reason.strip()
        change.save()
        audit.record(user, 'clear', change, before, _snapshot(change), reason=reason)
        alerts.clear_alert(f'map_change:{change.pk}')
    return change

