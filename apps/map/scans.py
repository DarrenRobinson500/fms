"""Scanning a floor with a robot (ICD Draft 4, Maps: Scanning a floor).

A person starts a scan on a floor's draft version, choosing a robot standing on that floor and a mode: `explore` (the
robot maps the floor by itself) or `drive` (a person drives it with the joystick). In both a person stays with the
robot, which moves only while its joystick is connected to it. The FMS never steers it: it starts and stops the scan
and follows it, and the grid the robot uploads at the end goes into the draft, keeping the draft's route graph.

The web process sends robots nothing itself (apps.fleet.position): what people ask for goes to fleetcore through Redis
(fleet:scans), and fleetcore sends it (ScanFollower):

    startMapping     scanId, mode, maxSpeed_mps, maxDuration_s, and the starting pose x, y, theta if one was marked;
                     for a re-scan, fromMap (the floor's current mapId) and no pose
    resumeExploring  scanId: exploring again after the joystick, a pause or a goal stopped it; not once the battery is at
                     the scan reserve (phase lowBattery) or the time is up (timeUp): the scan is then finished or thrown
                     away
    stopMapping      scanId, keep: save and upload the grid (keep true) or throw the scan away
    exploreToward    scanId, x, y: drive itself to a point tapped on the map so far (in the scan's frame), then
                     carry on exploring (explore) or wait (drive)
    returnToStart    scanId: drive itself back to where the scan started, then wait

The robot plans and drives to a goal itself; the FMS still never steers it, and the joystick takes over at any time.

startMapping and stopMapping are sent again, unchanged, every RESEND_S until the robot answers them, as map pushes
are (apps.map.push); resumeExploring and the goals are sent once each time a person asks, each with a new actionId.
The last goal is kept on the scan (MapScan.goal), so the live view draws it until the robot reports it FINISHED or
FAILED, and shows the robot's reason for a FAILED one. The robot
reports its progress in state (information entry `scan`), which ScanFollower copies onto the scan with the robot's
trail and Wi-Fi signal, and the map so far on topic scanMap, which the bridge keeps in Redis for the live view.

While a robot scans, the dispatcher gives it no work and no map (apps.mission.dispatcher: 'scanning a floor'), from
the moment the scan is asked for, and fleetcore raises no alert when it goes quiet: the person with it supervises it,
and a scan passes through Wi-Fi dead spots on purpose.

A floor with a published map is re-scanned rather than scanned from scratch (ICD Draft 6): the robot must be on that
map and localised, and starts mapping from where it is on it, so its grid is in the map's frame. That grid is not
written into the draft: it is compared with the map (apps.map.compare), and the person accepts or rejects each
difference found; the draft's grid is then the map with the accepted ones. A first scan of such a floor (one rebuilt,
say) is still possible, but must be asked for."""
import json
import logging
import math
import uuid

from django.db import transaction
from django.utils import timezone

from apps.core import audit, fleetlog

from . import compare
from . import grid as grids
from .models import MapScan, MapVersion

logger = logging.getLogger('fleet.map')

RESEND_S = 30.0
MAX_SPEED_MPS = 0.5           # ICD default: a robot in space it does not know yet goes slowly
MAX_DURATION_S = 7200.0       # ICD default
TRAIL_EVERY_M = 1.0           # a trail point every metre the robot moves
TRAIL_MAX = 20000
SILENT_FAIL_S = 600.0         # an open scan the robot has said nothing about for this long past its time is failed
POSE_GRAPH_MAX = 50 * 1024 * 1024
NO_RESUME = {'lowBattery': 'its battery is low', 'timeUp': 'the scan has reached its time limit'}   # phase -> why
GOALS = {'toward': 'exploreToward', 'start': 'returnToStart'}   # what the live view asks for -> the ICD's action


class ScanError(ValueError):
    """A scan cannot be started or changed; the message says why, for the person asking."""


def _key(robot):
    from apps.robot.live import robot_key
    return robot_key(robot.manufacturer, robot.serial)


def _command(scan, do, **params):
    from apps.robot.live import SCANS, sync_client
    sync_client().rpush(SCANS, json.dumps({'scan_id': scan.scan_id, 'robot': _key(scan.robot), 'do': do,
                                           'params': params}, sort_keys=True))


def start_params(scan):
    """startMapping's actionParameters, as sent (and sent again unchanged)."""
    params = {'scanId': scan.scan_id, 'mode': scan.mode, 'maxSpeed_mps': MAX_SPEED_MPS, 'maxDuration_s': MAX_DURATION_S}
    if scan.from_map_id:
        params['fromMap'] = scan.from_map.vda_map_id
    elif scan.start_x_m is not None:
        params.update(x=round(scan.start_x_m, 3), y=round(scan.start_y_m, 3), theta=round(scan.start_theta_rad, 4))
    return params


def snapshot(scan):
    data = audit.snapshot(scan)
    data.pop('trail', None)
    for field in ('pose_graph', 'grid_png', 'differences'):
        data.pop(field, None)
    return data


def current_map(floor_id):
    """The floor's published map version, or None."""
    from .models import MapCurrent
    current = MapCurrent.objects.filter(floor_id=floor_id).select_related('version').first()
    return current.version if current else None


def rescan_blocker(version, robot=None, live=None):
    """Why this draft (and robot, if given) cannot take a re-scan now, or None. The draft's grid must still be the
    published map's, since accepted differences are written onto that map; the robot must be on that map and
    localised, as the ICD has it."""
    current = current_map(version.floor_id)
    if current is None:
        return 'this floor has no published map yet: scan it from scratch'
    if version.grid_sha256 != current.grid_sha256:
        return (f'this draft\'s grid is no longer map version {current.number}\'s: make a new draft from it to '
                f're-scan')
    if robot is None:
        return None
    if robot.current_map_version_id != current.pk or (live is not None and live.get('map_id') != current.vda_map_id):
        return f'not on map {current.vda_map_id}'
    if live is not None and live.get('position_initialized') is False:
        return 'not localised'
    return None


# What people do (the web process).

def start(user, version, robot, mode, pose=None, reason='', rescan=None):
    """Starts a scan for a draft. pose: (x, y, theta) where the robot stands, marked on the floor plan, or None.
    rescan: re-scan from the floor's published map, or scan from scratch; left out, a re-scan where the floor has a
    published map and no pose was marked."""
    from apps.mission.models import WITH_ROBOT, Mission
    from apps.robot.live import read_live
    from apps.robot.models import Robot
    if version.is_published:
        raise ScanError('Only a draft can take a scan: make a draft first.')
    if mode not in MapScan.Mode.values:
        raise ScanError(f'The mode is explore or drive, not {mode}.')
    if robot.status != Robot.Status.ACTIVE:
        raise ScanError(f'{robot.name} is in maintenance.')
    if robot.current_map_version_id and robot.current_map_version.floor_id != version.floor_id:
        raise ScanError(f'{robot.name} is on another floor ({robot.current_map_version.floor}).')
    live = read_live([_key(robot)])[_key(robot)]
    if not live.get('online'):
        raise ScanError(f'{robot.name} is offline.')
    if live.get('operating_mode') not in (None, 'AUTOMATIC'):
        raise ScanError(f'{robot.name} is in {live["operating_mode"].lower()} mode.')
    if live.get('nodes_left') or live.get('driving'):
        raise ScanError(f'{robot.name} is busy: wait until it has finished its order.')
    if Mission.objects.filter(robot=robot, status__in=WITH_ROBOT).exists():
        raise ScanError(f'{robot.name} has a mission: wait until it is done, or choose another robot.')
    if pose is not None:
        x, y, theta = (float(v) for v in pose)
        if not all(math.isfinite(v) for v in (x, y, theta)):
            raise ScanError('The starting pose must be numbers.')
        pose = (x, y, math.atan2(math.sin(theta), math.cos(theta)))
    if rescan is None:   # a marked starting pose is a first scan's
        rescan = pose is None and current_map(version.floor_id) is not None
    from_map = None
    if rescan:
        if pose is not None:
            raise ScanError('A re-scan starts from where the robot is on the map: it takes no starting pose.')
        why = rescan_blocker(version)
        if why:
            raise ScanError(f'No re-scan: {why}.')
        why = rescan_blocker(version, robot, live)
        if why:
            raise ScanError(f'{robot.name} cannot re-scan: {why}.')
        from_map = current_map(version.floor_id)
    with transaction.atomic():
        version = MapVersion.objects.select_for_update().get(pk=version.pk)
        if MapScan.objects.filter(floor_id=version.floor_id, status__in=MapScan.OPEN).exists():
            raise ScanError('A robot is already scanning this floor.')
        if MapScan.objects.filter(robot=robot, status__in=MapScan.OPEN).exists():
            raise ScanError(f'{robot.name} is already scanning.')
        scan = MapScan.objects.create(
            scan_id=uuid.uuid4().hex, floor_id=version.floor_id, version=version, robot=robot, mode=mode, from_map=from_map,
            start_x_m=pose[0] if pose else None, start_y_m=pose[1] if pose else None,
            start_theta_rad=pose[2] if pose else None, started_by=user, started_at=timezone.now())
        from .services import touch
        touch(user, version)
        audit.record(user, 'start_scan', scan, None, snapshot(scan), reason=reason)
        transaction.on_commit(lambda: _command(scan, 'start', **start_params(scan)))
    fleetlog.log(logger, logging.INFO, 'scan asked for', robot=_key(robot), scan=scan.scan_id, mode=mode,
                 floor=version.floor_id, from_map=from_map.vda_map_id if from_map else None)
    return scan


def resume(user, scan):
    """Exploring again, after the joystick or a pause stopped it."""
    if scan.status != MapScan.Status.RUNNING:
        raise ScanError('Only a scan under way can resume exploring.')
    if scan.mode != MapScan.Mode.EXPLORE:
        raise ScanError('This robot is driven with the joystick: there is no exploring to resume.')
    if scan.phase in NO_RESUME:
        raise ScanError(f'{scan.robot.name} cannot explore any more: {NO_RESUME[scan.phase]}. Finish the scan to keep '
                        f'the map so far, or throw it away.')
    with transaction.atomic():
        scan = MapScan.objects.select_for_update().select_related('robot').get(pk=scan.pk)
        if scan.goal:   # the robot drops a goal for resumeExploring (FAILED): not one to show any more
            scan.goal = {}
            scan.save(update_fields=['goal'])
        audit.record(user, 'resume_scan', scan, None, {'scan_id': scan.scan_id})
        transaction.on_commit(lambda: _command(scan, 'resume'))
    return scan


def goal(user, scan, kind, x=None, y=None):
    """A goal from the live view (ICD Draft 6): kind 'toward', explore over there (x, y: a point on the map so far, in
    the scan's frame, which the live view draws the map so far in), or 'start', back to where the scan started. The
    robot plans and drives there itself, in either mode; a new goal replaces the last."""
    if kind not in GOALS:
        raise ScanError(f'A goal is toward a point or back to the start, not {kind}.')
    params = {}
    if kind == 'toward':
        try:
            x, y = float(x), float(y)
        except (TypeError, ValueError):
            x = y = math.nan
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ScanError('The point must be numbers.')
        params = {'x': round(x, 3), 'y': round(y, 3)}
    with transaction.atomic():
        scan = MapScan.objects.select_for_update().select_related('robot').get(pk=scan.pk)
        if scan.status != MapScan.Status.RUNNING:
            raise ScanError('Only a scan under way takes a goal.')
        if scan.phase in NO_RESUME:
            raise ScanError(f'{scan.robot.name} will not drive itself any more: {NO_RESUME[scan.phase]}. Drive it with '
                            f'the joystick, then finish the scan to keep the map so far, or throw it away.')
        before = {'goal': scan.goal or None}
        action_id = f'scan-{scan.scan_id}-goal-{uuid.uuid4().hex[:8]}'
        scan.goal = {'action_id': action_id, 'type': GOALS[kind], **params, 'asked_at': timezone.now().isoformat()}
        scan.save(update_fields=['goal'])
        audit.record(user, 'scan_goal', scan, before, {'goal': scan.goal})
        transaction.on_commit(lambda: _command(scan, 'goal', action_id=action_id, type=GOALS[kind], **params))
    return scan


def start_point(scan):
    """Where the scan started, in its frame, as returnToStart takes the robot: the starting pose marked on the plan,
    or the first point of its trail (a re-scan, or no pose marked); None before the robot has reported one."""
    if scan.start_x_m is not None:
        return {'x': scan.start_x_m, 'y': scan.start_y_m, 'theta': scan.start_theta_rad}
    if scan.trail:
        return {'x': scan.trail[0][1], 'y': scan.trail[0][2], 'theta': None}
    return None


def stop(user, scan, keep, reason=''):
    """Finish (keep: the robot saves and uploads its grid) or throw the scan away."""
    with transaction.atomic():
        scan = MapScan.objects.select_for_update().get(pk=scan.pk)
        if not scan.is_open:
            raise ScanError(f'This scan is already {scan.get_status_display().lower()}.')
        if keep and scan.status == MapScan.Status.STARTING:
            raise ScanError('The robot has not started scanning yet: there is nothing to keep. Throw it away instead.')
        before = snapshot(scan)
        scan.stopped_by = user if getattr(user, 'is_authenticated', False) else None
        if keep:
            scan.status = MapScan.Status.SAVING
        else:
            scan.status, scan.ended_at, scan.why = MapScan.Status.DISCARDED, timezone.now(), reason or 'thrown away'
        scan.save()
        audit.record(user, 'finish_scan' if keep else 'discard_scan', scan, *audit.changes(before, snapshot(scan)),
                     reason=reason)
        transaction.on_commit(lambda: _command(scan, 'stop', keep=bool(keep)))
    return scan


def receive_grid(user, scan_id, yaml_text, image_bytes, pose_graph=b''):
    """The robot's upload at the end of a scan (POST /api/map/scans/<scanId>/grid/): the grid goes into the scan's
    draft, which keeps its route graph. The same grid sent again (a retry) changes nothing."""
    from . import services
    with transaction.atomic():
        scan = MapScan.objects.select_for_update().select_related('version', 'robot').filter(scan_id=scan_id).first()
        if scan is None:
            raise ScanError('No such scan.')
        normalised = grids.normalise(yaml_text, image_bytes)
        arrived = scan.grid_meta.get('sha256') if scan.from_map_id else scan.version.grid_sha256
        if scan.status == MapScan.Status.DONE and arrived == normalised['sha256']:
            return scan   # a retry of an upload that arrived
        if scan.status not in (MapScan.Status.RUNNING, MapScan.Status.SAVING):
            raise ScanError(f'This scan is {scan.get_status_display().lower()}: its grid is not wanted.')
        if scan.version.is_published:
            raise ScanError('The draft for this scan has been published since.')
        if len(pose_graph or b'') > POSE_GRAPH_MAX:
            raise ScanError(f'The pose graph is over {POSE_GRAPH_MAX // (1024 * 1024)} MB.')
        before = snapshot(scan)
        if scan.from_map_id:
            _compare(scan, normalised)
        else:
            who = scan.started_by.email if scan.started_by else 'someone'
            why = f'Scanned by {scan.robot.name}, started by {who}'
            if not scan.version.reason:   # the versions list says where its grid came from
                scan.version.reason = why
            services.replace_grid(user, scan.version, yaml_text, image_bytes, why)
        scan.status, scan.ended_at, scan.pose_graph = MapScan.Status.DONE, timezone.now(), pose_graph or b''
        scan.save()
        audit.record(user, 'scan_grid', scan, *audit.changes(before, snapshot(scan)))
    fleetlog.log(logger, logging.INFO, 'scan grid received', robot=_key(scan.robot), scan=scan.scan_id,
                 version=scan.version_id, differences=len(scan.differences) if scan.from_map_id else None)
    return scan


GRID_FIELDS = ('resolution_m', 'origin_x_m', 'origin_y_m', 'origin_theta_rad', 'width_cells', 'height_cells')


def _meta(source):
    return {f: (source[f] if isinstance(source, dict) else getattr(source, f)) for f in GRID_FIELDS}


def _version_cells(version):
    with version.grid_image.open('rb') as f:
        return compare.read_png(f.read())


def _compare(scan, normalised):
    """A re-scan's grid, kept on the scan and compared with the map it started from."""
    base = scan.from_map
    nodes = {n.key: (n.x_m, n.y_m) for n in base.nodes.all()}
    edges = [(e.from_node.key, e.to_node.key) for e in base.edges.select_related('from_node', 'to_node')]
    differences, summary = compare.compare(_version_cells(base), _meta(base), compare.read_png(normalised['png']),
                                           _meta(normalised), nodes, edges)
    scan.grid_png = normalised['png']
    scan.grid_meta = {**_meta(normalised), 'sha256': normalised['sha256']}
    scan.differences = differences
    scan.comparison = {**summary, 'written_sha256': base.grid_sha256}


def decide(user, scan, ids, decision, reason=''):
    """Accept, reject or reopen (pending) some of a re-scan's differences; the draft's grid becomes the map it
    started from with the accepted ones."""
    from . import services
    if decision not in ('accepted', 'rejected', 'pending'):
        raise ScanError('A difference is accepted, rejected or pending.')
    with transaction.atomic():
        scan = (MapScan.objects.select_for_update(of=('self',)).select_related('version', 'from_map', 'robot')
                .get(pk=scan.pk))
        if not scan.from_map_id or scan.status != MapScan.Status.DONE:
            raise ScanError('Only a finished re-scan has differences to decide.')
        version = MapVersion.objects.select_for_update().get(pk=scan.version_id)
        if version.is_published:
            raise ScanError('Its draft has been published since: make a new draft and re-scan.')
        if version.grid_sha256 != scan.comparison.get('written_sha256'):
            raise ScanError('The draft\'s grid has been changed since this re-scan: its differences no longer apply.')
        known = {d['id'] for d in scan.differences}
        ids = set(ids)
        if not ids or ids - known:
            raise ScanError('No such difference.')
        before = {d['id']: d['decision'] for d in scan.differences if d['id'] in ids}
        for d in scan.differences:
            if d['id'] in ids:
                d['decision'] = decision
        cells = compare.apply(_version_cells(scan.from_map), scan.differences)
        png = compare.png_bytes(cells)
        accepted = sum(d['decision'] == 'accepted' for d in scan.differences)
        services.replace_grid(user, version, compare.grid_yaml(_meta(scan.from_map), f'map version '
                              f'{scan.from_map.number} with {accepted} difference(s) from scan {scan.scan_id[:8]}'),
                              png, reason or f'Re-scan by {scan.robot.name}: {accepted} difference(s) accepted')
        version.refresh_from_db()
        scan.comparison = {**scan.comparison, 'written_sha256': version.grid_sha256}
        scan.save(update_fields=['differences', 'comparison'])
        audit.record(user, 'decide_scan_differences', scan, {'decisions': before},
                     {'decisions': {i: decision for i in ids}}, reason=reason)
    return scan


def live_view(scan):
    """What the scan's live view shows: the robot's live state and the map so far, if it is this scan's."""
    from apps.robot.live import read_live, read_scan_map
    key = _key(scan.robot)
    live = read_live([key])[key]
    shown = {k: live.get(k) for k in ('online', 'silent_for_s', 'operating_mode', 'battery', 'x', 'y', 'theta',
                                       'paused', 'wifi_rssi_dbm', 'driving')}
    progress = live.get('scan') if (live.get('scan') or {}).get('scan_id') == scan.scan_id else None
    scan_map = read_scan_map(key) if scan.is_open or scan.status == MapScan.Status.DONE else None
    if scan_map and scan_map.get('scanId') != scan.scan_id:
        scan_map = None
    if scan_map:
        from apps.core import clock
        scan_map['age_s'] = round(clock.now() - scan_map.pop('received_at', clock.now()), 1)
    goal = None
    if scan.goal:   # its status as recorded by fleetcore once answered, or as the robot reports it now
        goal = dict(scan.goal)
        if 'status' not in goal:
            goal['status'] = (live.get('actions') or {}).get(goal['action_id']) or 'SENT'
        if goal['type'] == 'returnToStart':
            goal.update(start_point(scan) or {})
    return {'robot': shown, 'progress': progress, 'map': scan_map, 'goal': goal}


# What fleetcore does.

def _action(kind, action_id, **params):
    from apps.mission import orders
    return orders.instant(orders.action(kind, action_id, 'NONE', **params))


class ScanFollower:
    """fleetcore's part: sends what people asked for, sends it again until the robot answers, and follows each open
    scan from the robot's state. step() runs on fleetcore's database thread, once a second."""

    def __init__(self):
        self.sent = {}       # action id -> (robot key, body, when last sent): sent again until answered
        self.resumes = {}    # scan_id -> how many resumes were sent (each gets a new actionId)
        self.scanning = set()

    def step(self, commands, live, now):
        """commands: what people asked for, from fleet:scans. live: {robot key: live state}. Returns the messages to
        send, [(key, 'instantActions', body)]. self.scanning: the robots with an open scan."""
        out = []
        for command in commands:
            self._command(command, now, out)
        scans = list(MapScan.objects.filter(status__in=MapScan.OPEN).select_related('robot'))
        self.scanning = {_key(s.robot) for s in scans}
        for scan in scans:
            self._follow(scan, live.get(_key(scan.robot)) or {}, now, out)
        self._resend(live, now, out)
        return out

    def _send(self, key, action_id, body, now, out):
        self.sent[action_id] = (key, body, now)
        out.append((key, 'instantActions', body))

    def _command(self, command, now, out):
        key, scan_id, do, params = command['robot'], command['scan_id'], command['do'], command.get('params') or {}
        if do == 'start':
            aid = f'scan-{scan_id}-start'
            self._send(key, aid, _action('startMapping', aid, **params), now, out)
        elif do == 'resume':
            n = self.resumes[scan_id] = self.resumes.get(scan_id, 0) + 1
            aid = f'scan-{scan_id}-resume-{n}'
            out.append((key, 'instantActions', _action('resumeExploring', aid, scanId=scan_id)))   # once: a person asked
        elif do == 'goal':   # once: a person asked; the web process chose its actionId, kept on the scan
            xy = {k: params[k] for k in ('x', 'y') if k in params}
            out.append((key, 'instantActions', _action(params['type'], params['action_id'], scanId=scan_id, **xy)))
        elif do == 'stop':
            aid = f'scan-{scan_id}-stop'
            self._send(key, aid, _action('stopMapping', aid, scanId=scan_id, keep=bool(params.get('keep'))), now, out)
        fleetlog.log(logger, logging.INFO, f'scan {do} sent', robot=key, scan=scan_id)

    def _resend(self, live, now, out):
        """Each start and stop again, unchanged, every RESEND_S until the robot has answered it (any status)."""
        for aid, (key, body, at) in list(self.sent.items()):
            if (live.get(key) or {}).get('actions', {}).get(aid):
                del self.sent[aid]
            elif now - at >= RESEND_S:
                if not (live.get(key) or {}).get('online'):
                    continue   # it gets it when it is back
                self.sent[aid] = (key, body, now)
                out.append((key, 'instantActions', body))
            elif at > now:   # a clock that went back
                self.sent[aid] = (key, body, now)

    def _follow(self, scan, state, now, out):
        actions = state.get('actions') or {}
        started = actions.get(f'scan-{scan.scan_id}-start')
        stopped = actions.get(f'scan-{scan.scan_id}-stop')
        reasons = state.get('action_reasons') or {}
        changed = {}
        if scan.status == MapScan.Status.STARTING and started in ('RUNNING', 'FINISHED'):
            changed['status'] = MapScan.Status.RUNNING
        if started == 'FAILED' or (scan.status == MapScan.Status.SAVING and stopped == 'FAILED'):
            aid = f'scan-{scan.scan_id}-{"start" if started == "FAILED" else "stop"}'
            changed.update(status=MapScan.Status.FAILED, ended_at=timezone.now(),
                           why=reasons.get(aid) or ('the robot could not start the scan' if scan.status == 'starting'
                                                    else 'the robot ended the scan without saving it'))
        goal = scan.goal or {}
        answer = actions.get(goal.get('action_id'))
        if answer in ('FINISHED', 'FAILED') and 'status' not in goal:   # kept: the robot keeps only its latest actions
            changed['goal'] = {**goal, 'status': answer, **({'why': reasons[goal['action_id']]}
                                                             if answer == 'FAILED' and reasons.get(goal['action_id'])
                                                             else {})}
        progress = state.get('scan') or {}
        if progress.get('scan_id') == scan.scan_id:
            for field in ('phase', 'area_m2', 'distance_m', 'frontiers'):
                value = progress.get(field)
                if field == 'frontiers' and value is not None:
                    value = int(value)
                if value is not None and getattr(scan, field) != value:
                    changed[field] = value
            self._trail(scan, state, changed)
        elif (scan.status == MapScan.Status.RUNNING and not changed and state.get('online')
              and (timezone.now() - scan.started_at).total_seconds() > MAX_DURATION_S + SILENT_FAIL_S):
            changed.update(status=MapScan.Status.FAILED, ended_at=timezone.now(), why='the robot stopped reporting the scan')
        if changed:
            failed = changed.get('status') == MapScan.Status.FAILED
            before = snapshot(scan) if 'status' in changed else None
            for field, value in changed.items():
                setattr(scan, field, value)
            scan.save(update_fields=list(changed))
            if before is not None:
                audit.record(None, 'scan_status', scan, *audit.changes(before, snapshot(scan)))
                fleetlog.log(logger, logging.WARNING if failed else logging.INFO, f'scan {scan.status}',
                             robot=_key(scan.robot), scan=scan.scan_id, why=scan.why or None)
            if failed:
                from apps.fleet import alerts
                from apps.fleet.models import Alert
                alerts.raise_alert(f'scan:{scan.scan_id}', Alert.Kind.FAULT, Alert.Severity.WARNING,
                                   f'The scan of {scan.floor} by {scan.robot.name} failed: {scan.why}',
                                   robot=scan.robot, at=now)

    def _trail(self, scan, state, changed):
        x, y = state.get('x'), state.get('y')
        if x is None or y is None or len(scan.trail) >= TRAIL_MAX:
            return
        last = scan.trail[-1] if scan.trail else None
        if last and math.hypot(x - last[1], y - last[2]) < TRAIL_EVERY_M:
            return
        t = round((timezone.now() - scan.started_at).total_seconds(), 1)
        changed['trail'] = scan.trail + [[t, round(x, 2), round(y, 2), state.get('wifi_rssi_dbm')]]
