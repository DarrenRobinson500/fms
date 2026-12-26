"""The virtual robot (FMS spec 16.2, tier T1 kinematic): the robot's side of the ICD, emulated well enough
for scheduling, traffic, charging and fault tests.

It speaks VDA 5050 2.x as a physical robot does: it takes orders and instant actions, and reports state
(every second and whenever something changes), visualization (twice a second, for the watchdog) and
change candidates (custom topic mapChanges). The engine (engine.py) steps it with a fixed time step and
carries its messages; the robot knows nothing of MQTT or of the FMS.

Behaviour, kept simple and deterministic (every random draw comes from the robot's own seeded generator):
- Motion: turns on the spot towards the next node, then drives straight at up to the lower of its own and
  the edge's top speed, accelerating and braking at its model's rate so it stops on the last released node
  (or one with a blocking action). It never drives past what is released (FMS-TRF-01).
- Safety layer: stops at once for a fatal error, an e-stop, a pause, lost localisation or an obstacle
  ahead. If fmsHeartbeat stops for over 3 s it turns its lamp off at once, finishes the edge it is on, and
  waits at the next node until heartbeats return (FMS-TRF-07, build spec rule 3).
- Battery: idle draw, plus drive power in proportion to speed, plus the lamp; charges when docked at a
  charger with startCharging. Empty is a fatal error.
- Docking: finePositioning takes 8 s and ends within the model's docking precision.
- Lamp: startIrradiation (duration_s) runs only while every interlock holds: heartbeats current, no e-stop, no
  person detected, the lamp healthy, not paused, AUTOMATIC, and the battery above the ICD's lamp reserve. The
  moment one fails the lamp goes off and the irradiation is over (the action FAILED, with why in
  resultDescription): it never comes back on by itself.
- Faults injected by the scenario: comms_loss, bumper, localisation_lost, estop, lamp_failure, person,
  stuck, battery, navigation_down.
- Change candidates: an obstacle within sensor range is reported once a second (FMS spec 5.1), with its
  radius; a hazard as kind hazard.
- Scanning (ICD Draft 4): startMapping puts it in TEACHIN and it explores the scenario's floor, seeing its walls
  (apps.sim.scanning); stopMapping ends it, handing its grid to the run to upload when kept.
"""
import base64
import math
import random

from apps.mission.energy import LAMP_RESERVE_PCT

HEARTBEAT_LOST_AFTER_S = 3.0
STATE_EVERY_S = 1.0
VISUALIZATION_EVERY_S = 0.5
CANDIDATE_EVERY_S = 1.0
ARRIVE_M = 0.005
ACTION_SECONDS = {'pick': 5.0, 'drop': 5.0, 'finePositioning': 8.0}
ROBOT_CLEARANCE_M = 0.3
STEER_RAD = 0.27   # about 15 degrees: a bend it steers through on the move (moving into its lane, keeping left);
                   # at a sharper one it stops and turns on the spot


def wrap(angle):
    return (angle + math.pi) % (2 * math.pi) - math.pi


def heading(angle):
    """For a message: rounded to 4 places and still within VDA 5050's [-pi, pi] (round(-pi, 4) is not)."""
    return max(-3.1415, min(3.1415, round(wrap(angle), 4)))


class VirtualRobot:

    def __init__(self, serial, model, node, position, map_id, rng: random.Random, manufacturer='fleetsim',
                 battery_pct=100.0, world=None, map_key=None):
        self.serial = serial
        self.manufacturer = manufacturer
        self.model = model
        self.map_id = map_id
        # Maps (build spec rule 6): the FMS's public key, the newest sequence taken, a package downloaded.
        self.map_key = map_key
        self.map_sequence = 0
        self.map_downloaded = None   # (mapId, sequence)
        self.rng = rng
        self.world = world
        self.x, self.y = position
        self.theta = 0.0
        self.v = 0.0
        self.omega = 0.0
        self.energy_wh = model.battery.capacity_wh * battery_pct / 100
        self.charging = False
        self.docked = False
        self.last_node_id = node
        self.last_node_seq = 0
        # Order.
        self.order_id = ''
        self.order_update_id = 0
        self.nodes = []      # the order's nodes in sequence; self.next_i is the next to reach
        self.edges = {}      # sequenceId -> edge (a route may use the same edge twice, released or not)
        self.next_i = 0
        self.pending = []    # node actions still to run at the current node, in order
        self.running = None  # (action, ends_at)
        self.action_states = {}
        # Safety and faults.
        self.last_heartbeat = None
        self.paused = False
        self.e_stop = 'NONE'
        self.mode = 'AUTOMATIC'   # operatingMode: MANUAL or SERVICE while a person has it (take_over)
        self.faults = {}     # kind -> until (sim seconds) or None for until cleared
        self.lamp_action = None   # the startIrradiation under way
        self.lamp_until = None
        self.lamp_on = False
        self.scan = None          # apps.sim.scanning.SimScan while scanning a floor
        self.uploads = []         # scans to upload (scanUpload, for the run)
        self.pictures = []        # camera pictures to upload (imageUpload, for the run; ICD Draft 6, Camera)
        self.localised = True
        self.blocked_by = None
        # Messages.
        self.headers = {}
        self.next_state_at = 0.0
        self.next_vis_at = 0.0
        self.dirty = True
        self.errors_extra = []
        self.candidates_reported = {}
        # Ground truth (S10): what really happened, from the simulator's own physics rather than from what the
        # FMS was told, so the FMS's KPIs can be checked against it. drops: [(sim time, actionId)] as each
        # drop action finished; faults: how many times a FATAL error began.
        self.loads = {}      # compartment -> loadId: what it carries (CONVENTIONS 116)
        self.truth = {'distance_m': 0.0, 'charging_s': 0.0, 'fatal_s': 0.0, 'faults': 0, 'drops': []}
        self._was_fatal = False

    # Inbound.

    def receive(self, kind, body, now):
        if kind == 'instantActions':
            for action in body.get('actions', []):
                self._instant(action, now)
        elif kind == 'order':
            self._order(body, now)
        self.dirty = True

    def _order(self, body, now):
        nodes = sorted(body['nodes'], key=lambda n: n['sequenceId'])
        edges = {e['sequenceId']: e for e in body.get('edges', [])}
        if body['orderId'] == self.order_id:
            if body['orderUpdateId'] <= self.order_update_id:
                return  # a repeat: ignore (VDA 5050)
            # An update: it starts at the last released node of the base and replaces the horizon.
            base_end = max((n for n in self.nodes if n['released']), key=lambda n: n['sequenceId'], default=None)
            if base_end is None or nodes[0]['nodeId'] != base_end['nodeId'] or nodes[0]['sequenceId'] != base_end['sequenceId']:
                self._error('orderUpdateError', 'WARNING', 'the update does not start at the end of the base')
                return
            keep = [n for n in self.nodes if n['sequenceId'] < nodes[0]['sequenceId']]
            self.nodes = keep + nodes
            self.edges.update(edges)
            self.order_update_id = body['orderUpdateId']
            return
        if self.mode != 'AUTOMATIC':
            self._error('orderError', 'WARNING', f'order {body["orderId"]} refused: in {self.mode} mode')
            return
        if self.order_active():
            self._error('orderError', 'WARNING', f'order {body["orderId"]} refused: still running {self.order_id}')
            return
        first = nodes[0]
        pos = first.get('nodePosition')
        near = pos is not None and math.hypot(pos['x'] - self.x, pos['y'] - self.y) <= (
            pos.get('allowedDeviationXY') or 0.5)
        if first['nodeId'] != self.last_node_id and not near:
            self._error('noRouteError', 'WARNING', f'order {body["orderId"]} does not start where the robot is')
            return
        self.order_id, self.order_update_id = body['orderId'], body['orderUpdateId']
        self.nodes, self.edges = nodes, edges
        self.next_i = 1
        # A state an earlier order left under an id this one reuses is dropped (a mission sent again after a
        # fault keeps its pick and drop ids): the old FAILED is not this order's.
        for holder in nodes + list(edges.values()):
            for action in holder.get('actions', []):
                self.action_states.pop(action['actionId'], None)
        self.errors_extra = [e for e in self.errors_extra if e['errorType'] not in ('orderError', 'noRouteError')]
        self._arrive(first, now)

    def _instant(self, action, now):
        kind, aid = action['actionType'], action['actionId']
        params = {p['key']: p['value'] for p in action.get('actionParameters', [])}
        if kind == 'fmsHeartbeat':
            self.last_heartbeat = now
            self.action_states = {k: v for k, v in self.action_states.items() if v['actionType'] != 'fmsHeartbeat'}
            self._action_state(aid, kind, 'FINISHED')
            return
        if kind == 'cancelOrder':
            if self.running:
                self._action_state(self.running[0]['actionId'], self.running[0]['actionType'], 'FAILED')
            # VDA 5050: every action of the cancelled order not yet done is FAILED, as real robots report it.
            for a in self.pending + [a for n in self.nodes[self.next_i:] for a in n.get('actions', [])]:
                self._action_state(a['actionId'], a['actionType'], 'FAILED')
            self.nodes, self.edges, self.next_i, self.pending, self.running = [], {}, 0, [], None
        elif kind == 'startPause':
            self.paused = True
        elif kind == 'stopPause':
            self.paused = False
        elif kind == 'startIrradiation':
            self._start_lamp(aid, params, now)
            return
        elif kind in ('startMapping', 'resumeExploring', 'stopMapping', 'exploreToward', 'returnToStart'):
            self._scan_action(kind, aid, params, now)
            return
        elif kind == 'captureImage':
            self._picture(aid, params, now)
            return
        elif kind in ('stopIrradiation', 'startCharging', 'stopCharging', 'initPosition',
                      'downloadMap', 'enableMap'):
            ok = self._do(kind, params, now)
            self._action_state(aid, kind, 'FINISHED' if ok else 'FAILED')
            return
        self._action_state(aid, kind, 'FINISHED')

    def _do(self, kind, params, now):
        """Actions that take no time. False if the robot cannot do it."""
        if kind == 'stopIrradiation':
            self._lamp_off('FAILED', 'lamps off: the lamps were switched off by a stop request')
            return True
        if kind == 'startCharging':
            if not (self.docked and self.world and self.world.is_charger(self.last_node_id)):
                self._error('chargingNotPossible', 'WARNING', 'not docked at a charger')
                return False
            self.charging = True
            return True
        if kind == 'stopCharging':
            self.charging = False
            return True
        if kind == 'initPosition':
            if 'localisation_lost' in self.faults:
                return False
            self.localised = True
            return True
        if kind == 'downloadMap':
            return self._download_map(params)
        if kind == 'enableMap':
            busy = self.next_i < len(self.nodes) or self.running or self.pending or self.v != 0
            if busy:
                self._error('mapEnableRefused', 'WARNING', 'a map is changed only when the robot is idle')
                return False
            if not self.map_downloaded or self.map_downloaded[0] != params.get('mapId'):
                self._error('mapEnableRefused', 'WARNING', f'map {params.get("mapId")} has not been downloaded')
                return False
            self.map_id, self.map_sequence = self.map_downloaded
            self.map_downloaded = None
            self.errors_extra = [e for e in self.errors_extra if not e['errorType'].startswith('map')]
            self.dirty = True
            return True
        return False

    def _download_map(self, params):
        """Takes a map package only if the FMS signed it and its sequence is newer than the last taken (the
        package itself is not fetched: the simulator drives on its scenario's floor)."""
        from apps.map.signing import verify
        try:
            sequence = int(params.get('sequence'))
        except (TypeError, ValueError):
            sequence = -1
        if not self.map_key or not verify(self.map_key, params.get('mapId'), params.get('sequence'),
                                          params.get('mapHash'), params.get('signature') or ''):
            self._error('mapDownloadRefused', 'WARNING', 'the map package is not signed by the FMS')
            return False
        if sequence <= self.map_sequence:
            self._error('mapDownloadRefused', 'WARNING', f'map sequence {sequence} is not newer than {self.map_sequence}')
            return False
        self.map_downloaded = (params['mapId'], sequence)
        return True

    def _picture(self, aid, params, now):
        """A simulated camera picture: a plain drawing saying who took it, where and when, as a JPEG, uploaded by
        the run as a robot would (HTTPS). The simulated camera finds no people, so there is nothing to blur."""
        if 'camera_fault' in self.faults:
            self._action_state(aid, 'captureImage', 'FAILED', 'camera fault')
            return
        x, y, theta = self.x, self.y, heading(self.theta)
        jpeg = simulated_picture(self.serial, x, y, theta, now, int(params.get('maxWidth') or 1280))
        # As text, like a scan's grid: the engine writes every message into its trace as JSON.
        self.pictures.append({'imageId': params.get('imageId'), 'jpeg_base64': base64.b64encode(jpeg).decode(),
                              'x': x, 'y': y, 'theta': theta})
        self._action_state(aid, 'captureImage', 'FINISHED')

    def _scan_action(self, kind, aid, params, now):
        """Scanning a floor (ICD Draft 4): start, resume exploring, stop (keeping the grid or not), and the goals
        (ICD Draft 6: exploreToward, returnToStart)."""
        if aid in self.action_states:
            return   # sent again: already taken
        if kind == 'startMapping':
            why = None
            if self.scan is not None:
                why = 'already scanning'
            elif self.mode != 'AUTOMATIC':
                why = f'in {self.mode} mode'
            elif self.order_active() or self.v != 0:
                why = 'not idle: it has an order'
            elif self.world is None:
                why = 'no floor to scan'
            elif params.get('mode') not in ('explore', 'drive'):
                why = f'mode {params.get("mode")} is not explore or drive'
            elif params.get('fromMap') and params['fromMap'] != self.map_id:
                why = f'not on map {params["fromMap"]}: a re-scan starts from the map the robot is on'
            if why:
                self._action_state(aid, kind, 'FAILED', why)
                return
            from .scanning import MAX_DURATION_S, SimScan
            self.scan = SimScan(self, str(params.get('scanId')), params['mode'], aid, now,
                                float(params.get('maxSpeed_mps') or 0.5),
                                float(params.get('maxDuration_s') or MAX_DURATION_S))
            self.mode = 'TEACHIN'
            self._action_state(aid, kind, 'RUNNING')
            return
        scan = self.scan
        if scan is None or str(params.get('scanId')) != scan.scan_id:
            self._action_state(aid, kind, 'FAILED', 'no such scan under way')
            return
        if kind == 'resumeExploring':
            if scan.mode != 'explore':
                self._action_state(aid, kind, 'FAILED', 'driven with the joystick: nothing to resume')
                return
            from .scanning import STOPPED
            if scan.phase in STOPPED:
                self._action_state(aid, kind, 'FAILED', STOPPED[scan.phase])
                return
            scan.drop_goal('replaced by resumeExploring')
            if scan.phase in ('held', 'waiting', 'travelling'):
                scan.phase, scan.route, self.dirty = 'exploring', [], True
            self._action_state(aid, kind, 'FINISHED')
            return
        if kind in ('exploreToward', 'returnToStart'):
            try:
                x, y = (float(params['x']), float(params['y'])) if kind == 'exploreToward' else (None, None)
            except (KeyError, TypeError, ValueError):
                self._action_state(aid, kind, 'FAILED', 'x and y must be numbers')
                return
            why = scan.go(aid, kind, x, y)
            if why:
                self._action_state(aid, kind, 'FAILED', why)
            return
        scan.drop_goal('the scan was stopped')
        keep = params.get('keep') in (True, 'true', 'True')
        if keep:
            self.uploads.append(scan.upload())
            self._action_state(scan.start_action, 'startMapping', 'FINISHED')
        else:
            self._action_state(scan.start_action, 'startMapping', 'FAILED', 'the scan was thrown away')
        self._action_state(aid, kind, 'FINISHED')
        self.scan, self.mode, self.v, self.omega = None, 'AUTOMATIC', 0.0, 0.0

    # Faults.

    def take_over(self, mode):
        """A person takes the robot over (MANUAL, SERVICE) or hands it back (AUTOMATIC). On a takeover it drops its
        order as the ICD has it (amr CONVENTIONS 21): it stops, and every action not done is FAILED; it keeps the
        order's id. Orders are refused until it is back in AUTOMATIC."""
        if mode != 'AUTOMATIC' and self.mode == 'AUTOMATIC':
            self._drop_order()
        if mode == 'AUTOMATIC':
            self.errors_extra = [e for e in self.errors_extra if e['errorType'] != 'orderError']
        self.mode = mode
        self.dirty = True

    def _drop_order(self):
        if self.running:
            self._action_state(self.running[0]['actionId'], self.running[0]['actionType'], 'FAILED')
        for a in self.pending + [a for n in self.nodes[self.next_i:] for a in n.get('actions', [])]:
            self._action_state(a['actionId'], a['actionType'], 'FAILED')
        self.nodes, self.edges, self.next_i, self.pending, self.running = [], {}, 0, [], None
        self.v = self.omega = 0.0

    def inject(self, kind, now, duration=None, params=None):
        if kind == 'battery':
            self.energy_wh = self.model.battery.capacity_wh * float((params or {}).get('pct', 5)) / 100
        else:
            self.faults[kind] = now + duration if duration is not None else None
            if kind == 'localisation_lost':
                self.localised = False
            if kind == 'estop':
                self.e_stop = 'MANUAL'
            if kind == 'navigation_down':
                self._drop_order()
        self.dirty = True

    def _clear_faults(self, now):
        for kind, until in list(self.faults.items()):
            if until is not None and now >= until:
                del self.faults[kind]
                if kind == 'localisation_lost':
                    self.localised = True
                if kind == 'estop':
                    self.e_stop = 'NONE'
                self.dirty = True

    @property
    def link_up(self):
        return 'comms_loss' not in self.faults

    # Stepping.

    def order_active(self):
        return bool(self.pending or self.running or (self.nodes and self.next_i < len(self.nodes)
                                                     and self.nodes[self.next_i]['released']))

    def heartbeat_ok(self, now):
        return self.last_heartbeat is not None and now - self.last_heartbeat <= HEARTBEAT_LOST_AFTER_S

    def must_stop_now(self):
        return bool(self.fatal_errors() or self.e_stop != 'NONE' or self.paused or not self.localised
                    or 'stuck' in self.faults or self.blocked_by)

    def fatal_errors(self):
        return [e for e in self.errors() if e['errorLevel'] == 'FATAL']

    def step(self, dt, now, others=()):
        self._clear_faults(now)
        if self.lamp_until is not None and now >= self.lamp_until:
            self._lamp_off('FINISHED')
        self._update_lamp(now)
        self._run_actions(now)
        x, y = self.x, self.y   # after docking's small correction, which is not driving
        if self.scan is not None:   # its scan moves it, not orders; link loss does not hold it (ICD Draft 4)
            self.scan.step(dt, now, held=bool(self.fatal_errors() or self.e_stop != 'NONE' or self.paused))
        else:
            self._move(dt, now, others)
        self._battery(dt)
        truth = self.truth
        truth['distance_m'] += math.hypot(self.x - x, self.y - y)
        if self.charging:
            truth['charging_s'] += dt
        fatal = bool(self.fatal_errors())
        if fatal:
            truth['fatal_s'] += dt
            if not self._was_fatal:
                truth['faults'] += 1
        self._was_fatal = fatal

    def _update_lamp(self, now):
        if self.lamp_on:
            # An interlock ends the irradiation: it never comes back on by itself; the FMS must ask again.
            why = self._lamp_interlock(now)
            if why:
                self._lamp_off('FAILED', f'lamps off: {why}')

    def _lamp_interlock(self, now):
        """Why the lamps may not be on now (ICD, Safety and UV-C interlocks), or None. Not checked here: a
        uv_prohibited zone, as the simulator's robots do not read their map's zones; the FMS does."""
        battery = 100 * self.energy_wh / self.model.battery.capacity_wh
        checks = ((self.heartbeat_ok(now), 'no FMS heartbeat for 3 s'),
                  (self.e_stop == 'NONE', 'the e-stop is pressed'),
                  ('person' not in self.faults, 'a person is detected near the robot'),
                  ('lamp_failure' not in self.faults, 'the lamp has failed (lampFailure)'),
                  (not self.paused, 'the robot is paused'),
                  (self.mode == 'AUTOMATIC', 'a person has taken the robot over (not AUTOMATIC)'),
                  (battery > LAMP_RESERVE_PCT, f'the battery is at {battery:.1f} %, not above the lamp reserve of '
                                               f'{LAMP_RESERVE_PCT:g} %'))
        return next((why for ok, why in checks if not ok), None)

    def _start_lamp(self, aid, params, now):
        """startIrradiation as the ICD has it: RUNNING while the lamps are on, then FINISHED; FAILED, with why, if
        refused or cut short."""
        duration = params.get('duration_s')
        if self.model.lamp_irradiance_w_m2 <= 0:
            why = 'this robot has no lamp'
        elif not isinstance(duration, (int, float)) or duration < 1.0:
            why = 'the lamp time is missing or shorter than 1 s'
        elif self.lamp_on:
            why = f'the lamps are already on for another cycle ({self.lamp_action})'
        else:
            why = self._lamp_interlock(now)
        if why:
            return self._action_state(aid, 'startIrradiation', 'FAILED', f'refused: {why}')
        self.lamp_on, self.lamp_action, self.lamp_until = True, aid, now + duration
        self._action_state(aid, 'startIrradiation', 'RUNNING')

    def _lamp_off(self, status, why=None):
        if self.lamp_on:
            self._action_state(self.lamp_action, 'startIrradiation', status, why)
        self.lamp_on, self.lamp_action, self.lamp_until = False, None, None
        self.dirty = True

    def _free_compartment(self):
        return next(str(i) for i in range(1, self.model.compartments + 2) if str(i) not in self.loads)

    def _run_actions(self, now):
        if self.running:
            action, ends = self.running
            if now >= ends:
                self.running = None
                if action['actionType'] == 'finePositioning':
                    self.docked = True
                    error = self.rng.gauss(0, self.model.docking_precision_m / 2)
                    self.x += error * math.cos(self.theta)
                    self.y += error * math.sin(self.theta)
                params = {p['key']: p['value'] for p in action.get('actionParameters', [])}
                if action['actionType'] == 'pick':
                    self.loads[params.get('lhd') or self._free_compartment()] = params.get('loadId') or action['actionId']
                if action['actionType'] == 'drop':
                    self.truth['drops'].append((ends, action['actionId']))
                    lhd = params.get('lhd') or next(iter(self.loads), None)
                    self.loads.pop(lhd, None)
                self._action_state(action['actionId'], action['actionType'], 'FINISHED')
            return
        while self.pending and not self.must_stop_now():
            action = self.pending.pop(0)
            kind = action['actionType']
            params = {p['key']: p['value'] for p in action.get('actionParameters', [])}
            seconds = ACTION_SECONDS.get(kind)
            if kind == 'pick' and params.get('lhd') and (params['lhd'] in self.loads
                                                         or len(self.loads) >= self.model.compartments):
                # Nowhere to put it: the compartment asked for is full, or all of them are. (Without a compartment
                # named, as for a one-compartment robot, a load is taken whatever: a cancelled mission's load is
                # taken off by hand.)
                self._action_state(action['actionId'], kind, 'FAILED')
                continue
            if kind == 'wait':
                seconds = float(params.get('duration_s', 1))
            if seconds:
                self.running = (action, now + seconds)
                self._action_state(action['actionId'], kind, 'RUNNING')
                return
            if kind == 'startIrradiation':
                self._start_lamp(action['actionId'], params, now)
                continue
            ok = self._do(kind, params, now)
            self._action_state(action['actionId'], kind, 'FINISHED' if ok else 'FAILED')

    def _target(self):
        if self.pending or self.running or not self.nodes or self.next_i >= len(self.nodes):
            return None
        node = self.nodes[self.next_i]
        edge = self.edges.get(node['sequenceId'] - 1)
        if not node['released'] or (edge is not None and not edge['released']) or node.get('nodePosition') is None:
            return None
        return node, edge

    def _is_stop_point(self, now):
        """Must the robot stop at its next node?"""
        i = self.next_i
        node = self.nodes[i]
        if node.get('actions') and any(a['blockingType'] != 'NONE' for a in node['actions']):
            return True
        if not self.heartbeat_ok(now):
            return True  # FMS-TRF-07: finish this edge, stop at the next node
        if i + 1 >= len(self.nodes) or not self.nodes[i + 1]['released']:
            return True
        # It turns on the spot, so it stops at any node where the route changes direction.
        here, after = node.get('nodePosition'), self.nodes[i + 1].get('nodePosition')
        if here is None or after is None:
            return True
        onward = math.atan2(after['y'] - here['y'], after['x'] - here['x'])
        return abs(wrap(onward - self.theta)) > STEER_RAD

    def _move(self, dt, now, others):
        a = self.model.accel_mps2
        self.omega = 0.0
        target = self._target()
        if self.must_stop_now() or target is None or (not self.heartbeat_ok(now) and self.v == 0):
            self.v = max(0.0, self.v - 2 * a * dt)   # protective stop: brake hard
            self._advance(self.v * dt)
            self._check_blocked(target, others)
            return
        node, edge = target
        tx, ty = node['nodePosition']['x'], node['nodePosition']['y']
        dist = math.hypot(tx - self.x, ty - self.y)
        if dist > ARRIVE_M:
            want = math.atan2(ty - self.y, tx - self.x)
            turn = wrap(want - self.theta)
            if abs(turn) > STEER_RAD or (abs(turn) > 0.02 and self.v == 0):
                self.v = 0.0                          # it arrives stopped where it must turn
                self.omega = math.copysign(self.model.turn_rate_rps, turn)
                step = min(abs(turn), self.model.turn_rate_rps * dt)
                self.theta = wrap(self.theta + math.copysign(step, turn))
                return
            self.theta = want
        top = self.model.max_speed_mps
        if edge is not None and edge.get('maxSpeed'):
            top = min(top, edge['maxSpeed'])
        stop_there = self._is_stop_point(now)
        if stop_there:
            top = min(top, math.sqrt(2 * a * dist))
        self.v = min(self.v + a * dt, top)
        self._check_blocked(target, others)
        if self.blocked_by:
            self.v = 0.0
            return
        move = self.v * dt
        if move >= dist:
            self.x, self.y = tx, ty
            self.next_i += 1
            if stop_there:
                self.v = 0.0
            self._arrive(node, now)
        else:
            self._advance(move)
        if self.v > 0:
            self.docked = False
            self.charging = False

    def _advance(self, distance):
        self.x += distance * math.cos(self.theta)
        self.y += distance * math.sin(self.theta)

    def _check_blocked(self, target, others):
        """An obstacle or another robot just ahead stops the robot (local planning, T1 fidelity)."""
        was = self.blocked_by
        self.blocked_by = None
        if target is not None and self.world:
            ahead = (self.x + math.cos(self.theta) * 0.6, self.y + math.sin(self.theta) * 0.6)
            for name, ox, oy, radius in self.world.obstacles_at():
                if math.hypot(ahead[0] - ox, ahead[1] - oy) <= radius + self.model.footprint_width_m / 2:
                    self.blocked_by = f'obstacle {name}'
            for other in others:
                if other is self:
                    continue
                gap = math.hypot(ahead[0] - other.x, ahead[1] - other.y)
                if gap <= (self.model.footprint_length_m + other.model.footprint_length_m) / 2 + ROBOT_CLEARANCE_M - 0.6:
                    if other.blocked_by == f'robot {self.serial}' and self.serial < other.serial:
                        continue   # each blocks the other (a merge): the lower serial has right of way
                    self.blocked_by = f'robot {other.serial}'
        if was != self.blocked_by:
            self.dirty = True

    def _arrive(self, node, now):
        self.last_node_id, self.last_node_seq = node['nodeId'], node['sequenceId']
        self.pending = list(node.get('actions', []))
        for action in self.pending:
            self._action_state(action['actionId'], action['actionType'], 'WAITING')
        self.dirty = True

    def _battery(self, dt):
        b = self.model.battery
        draw = b.idle_w + b.drive_w * (self.v / self.model.max_speed_mps) + (b.lamp_w if self.lamp_on else 0)
        gain = b.charge_w if self.charging else 0.0
        before = self.energy_wh
        self.energy_wh = min(b.capacity_wh, max(0.0, self.energy_wh + (gain - draw) * dt / 3600))
        if before > 0 >= self.energy_wh:
            self.dirty = True
        if self.charging and self.energy_wh >= b.capacity_wh:
            self.charging = False
            self.dirty = True

    # Outbound.

    def _action_state(self, action_id, kind, status, why=None):
        self.action_states[action_id] = {'actionId': action_id, 'actionType': kind, 'actionStatus': status}
        if why:
            self.action_states[action_id]['resultDescription'] = why
        if len(self.action_states) > 20:
            for key in list(self.action_states)[:len(self.action_states) - 20]:
                del self.action_states[key]
        if kind != 'fmsHeartbeat':
            self.dirty = True

    def _error(self, kind, level, description):
        self.errors_extra = [e for e in self.errors_extra if e['errorType'] != kind]
        self.errors_extra.append({'errorType': kind, 'errorLevel': level, 'errorDescription': description})
        self.dirty = True

    def errors(self):
        out = list(self.errors_extra)
        fault_errors = {'bumper': ('bumperContact', 'FATAL'), 'lamp_failure': ('lampFailure', 'FATAL'),
                        'localisation_lost': ('localisationLost', 'FATAL'), 'stuck': ('stuck', 'WARNING'),
                        'navigation_down': ('navigationDown', 'FATAL')}
        for kind, (error, level) in fault_errors.items():
            if kind in self.faults:
                out.append({'errorType': error, 'errorLevel': level})
        if self.energy_wh <= 0:
            out.append({'errorType': 'batteryEmpty', 'errorLevel': 'FATAL'})
        if self.blocked_by:
            out.append({'errorType': 'pathBlocked', 'errorLevel': 'WARNING', 'errorDescription': self.blocked_by})
        return out

    def _header(self, kind, now):
        from apps.bridge.vda5050 import vda_time
        from datetime import datetime, timezone
        self.headers[kind] = self.headers.get(kind, -1) + 1
        return {'headerId': self.headers[kind], 'version': '2.0.0', 'manufacturer': self.manufacturer,
                'serialNumber': self.serial,
                'timestamp': vda_time(datetime.fromtimestamp(now, timezone.utc))}

    def _position(self):
        score = 0.0 if not self.localised else min(1.0, max(0.0, 0.9 + self.rng.uniform(-0.05, 0.05)))
        return {'x': round(self.x, 4), 'y': round(self.y, 4), 'theta': heading(self.theta), 'mapId': self.map_id,
                'positionInitialized': self.localised, 'localizationScore': round(score, 3)}

    def state(self, now):
        remaining = self.nodes[self.next_i:] if self.nodes else []
        edges = []
        for node in remaining:
            edge = self.edges.get(node['sequenceId'] - 1)
            if edge:
                edges.append({'edgeId': edge['edgeId'], 'sequenceId': edge['sequenceId'], 'released': edge['released']})
        info = [{'infoType': 'lampState', 'infoLevel': 'INFO',
                 'infoReferences': [{'referenceKey': 'lamp', 'referenceValue': 'ON' if self.lamp_on else 'OFF'}]}]
        if self.scan is not None:
            info.append(self.scan.info())
        if self.model.lamp_irradiance_w_m2 > 0:
            reading = self.model.lamp_irradiance_w_m2 * (1 + self.rng.uniform(-0.02, 0.02)) if self.lamp_on else 0.0
            info.append({'infoType': 'uvIrradiance', 'infoLevel': 'INFO',
                         'infoReferences': [{'referenceKey': 'irradiance_w_m2', 'referenceValue': f'{reading:.2f}'}]})
        return {
            **self._header('state', now),
            'orderId': self.order_id, 'orderUpdateId': self.order_update_id,
            'lastNodeId': self.last_node_id, 'lastNodeSequenceId': self.last_node_seq,
            'driving': self.v > 0.001 or self.omega != 0, 'paused': self.paused,
            'operatingMode': self.mode,
            'nodeStates': [{'nodeId': n['nodeId'], 'sequenceId': n['sequenceId'], 'released': n['released']}
                           for n in remaining],
            'edgeStates': edges,
            'agvPosition': self._position(),
            'velocity': {'vx': round(self.v, 4), 'vy': 0.0, 'omega': round(self.omega, 4)},
            'actionStates': list(self.action_states.values()),
            'batteryState': {'batteryCharge': round(100 * self.energy_wh / self.model.battery.capacity_wh, 2),
                             'charging': self.charging},
            'errors': self.errors(),
            'information': info,
            'safetyState': {'eStop': self.e_stop, 'fieldViolation': bool(self.blocked_by)},
        }

    def visualization(self, now):
        return {**self._header('visualization', now), 'agvPosition': self._position(),
                'velocity': {'vx': round(self.v, 4), 'vy': 0.0, 'omega': round(self.omega, 4)}}

    def candidates(self, now):
        """Obstacles within sensor range, each reported at most once a second."""
        if not self.world:
            return None
        found = []
        for name, ox, oy, radius in self.world.obstacles_at():
            if math.hypot(ox - self.x, oy - self.y) > self.model.sensor_range_m:
                continue
            if now - self.candidates_reported.get(name, -1e9) < CANDIDATE_EVERY_S:
                continue
            self.candidates_reported[name] = now
            from apps.bridge.vda5050 import vda_time
            from datetime import datetime, timezone
            noise = self.model.docking_precision_m * 5
            found.append({'candidateId': f'{self.serial}-{name}-{int(now)}',
                          'observedAt': vda_time(datetime.fromtimestamp(now, timezone.utc)), 'mapId': self.map_id,
                          'geometry': {'type': 'Point', 'coordinates': [round(ox + self.rng.gauss(0, noise), 3),
                                                                        round(oy + self.rng.gauss(0, noise), 3)]},
                          'extentM': radius,
                          'kind': 'hazard' if name in self.world.hazards else 'obstacle',
                          'confidence': round(self.rng.uniform(0.6, 0.95), 3)})
        if not found:
            return None
        return {**self._header('mapChanges', now), 'candidates': found}

    def outbound(self, now):
        """The messages due now: [(topic kind, body)]."""
        if not self.link_up:
            return []
        out = []
        if self.dirty or now >= self.next_state_at:
            out.append(('state', self.state(now)))
            self.next_state_at = now + STATE_EVERY_S
            self.dirty = False
        if now >= self.next_vis_at:
            out.append(('visualization', self.visualization(now)))
            self.next_vis_at = now + VISUALIZATION_EVERY_S
        changes = self.candidates(now)
        if changes:
            out.append(('mapChanges', changes))
        if self.scan is not None:
            grid = self.scan.scan_map(now)
            if grid:
                out.append(('scanMap', {**self._header('scanMap', now), 'scanId': self.scan.scan_id, 'grid': grid,
                                        'agvPosition': self._position()}))
        while self.uploads:   # not MQTT: the run uploads it as a robot would (HTTPS), apps.sim.runner
            out.append(('scanUpload', self.uploads.pop(0)))
        while self.pictures:
            out.append(('imageUpload', self.pictures.pop(0)))
        return out


def simulated_picture(serial, x, y, theta, now, max_width=1280):
    """A JPEG standing in for a simulated robot's camera picture: a corridor drawn in perspective, and who took it,
    where and when. Small: a few KB."""
    import io
    from datetime import datetime, timezone as tz

    from PIL import Image, ImageDraw
    w = max(160, min(int(max_width), 640))
    h = w * 9 // 16
    img = Image.new('RGB', (w, h), (203, 213, 225))
    d = ImageDraw.Draw(img)
    d.polygon([(0, h), (w, h), (w * 0.62, h * 0.55), (w * 0.38, h * 0.55)], fill=(148, 163, 184))   # floor
    d.polygon([(0, 0), (w * 0.38, h * 0.3), (w * 0.38, h * 0.55), (0, h)], fill=(226, 232, 240))     # left wall
    d.polygon([(w, 0), (w * 0.62, h * 0.3), (w * 0.62, h * 0.55), (w, h)], fill=(226, 232, 240))    # right wall
    when = datetime.fromtimestamp(now, tz.utc).strftime('%H:%M:%S UTC')
    d.rectangle([0, 0, w, 22], fill=(15, 23, 42))
    d.text((6, 5), f'Simulated camera  {serial}  ({x:.1f}, {y:.1f})  {when}', fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=70)
    return buf.getvalue()
