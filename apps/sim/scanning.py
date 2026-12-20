"""A simulated robot scanning its floor (ICD Draft 4, Maps: Scanning a floor), so the FMS's side can be tried and
tested without Gazebo.

The robot's lidar is the walls of the scenario's floor: every second it casts rays from where it is, up to
SCAN_RANGE_M, over that floor's map (the Sites page grid it was copied from; for an older world, the grid drawn from
its walls, apps.sim.setup.render_grid), and keeps what each ray saw: free up to
the first wall, the wall itself. Cells it has not seen are unknown, as in a real map. The scan's frame is the
scenario's, so a starting pose sent with startMapping is taken but changes nothing: the simulated robot already
knows where it is. A re-scan (fromMap, ICD Draft 6) is the same: it keeps reporting that mapId throughout, and is
refused if the robot is not on that map.

`explore` stands in for frontier exploration: the robot visits the floor's route graph nodes, nearest first along
the graph, until it has been near every one it can reach (`frontiers` counts those left); then it holds, `explored`,
and waits for stopMapping. In `drive` nobody holds a joystick in a simulation, so it stays where it is.

At maxDuration_s it stops, `timeUp`, and at SCAN_RESERVE_PCT of its battery it stops, `lowBattery` (ICD Draft 6); in
both it keeps its grid and waits for stopMapping. A low battery is the one reported when both are so.

A goal from the FMS (ICD Draft 6) drives it, `travelling`, along the graph to the node nearest the goal, then
straight on to the goal if no wall is in the way. exploreToward: arriving within GOAL_NEAR_M of the point is FINISHED,
and it then explores on (explore) or waits (drive); otherwise FAILED, no way there. returnToStart: back to where the
scan started, facing as it started, then `waiting`. A new goal, resumeExploring or stopMapping replaces a goal
(FAILED), as do the time limit and the battery reserve. Unlike a real robot it does not plan through unknown space
only as far as it has mapped: the graph is all it knows how to drive.

At stopMapping with keep the robot hands its grid to the simulator run as a scanUpload message (the run uploads it
as a robot would, apps.sim.runner); startMapping is then FINISHED."""
import base64
import heapq
import io
import math

import numpy as np
from PIL import Image

from apps.map.grid import FREE, OCCUPIED, UNKNOWN

SCAN_RANGE_M = 8.0          # a mapping lidar sees further than the obstacle sensing the simulator models
REVEAL_EVERY_S = 1.0
MAP_EVERY_S = 5.0           # scanMap, as the ICD has it
MAP_CELL_M = 0.1            # scanMap no finer than this
RAYS = 240
NEAR_NODE_M = 1.0
MAX_DURATION_S = 7200.0     # ICD default, when startMapping gives none
SCAN_RESERVE_PCT = 15.0     # ICD, Scanning a floor, Battery: at or below it a scan stops
GOAL_NEAR_M = 1.0          # ICD: a point it cannot reach, it goes as close as it can, within 1 m
STOPPED = {'lowBattery': 'the battery is at the scan reserve', 'timeUp': 'the scan has reached maxDuration_s'}


def truth_grid(floor):
    """The floor's walls as cells (row 0 at the top), and its resolution: the grid of the Sites page map it was
    read from (CONVENTIONS 160), unknown cells taken as free; or, for an older world, drawn from its walls."""
    if floor.map_version:
        from apps.map.models import MapVersion
        version = MapVersion.objects.filter(pk=floor.map_version).first()
        if version is not None and version.width_cells:
            version.grid_image.open('rb')
            try:
                data = version.grid_image.read()
            finally:
                version.grid_image.close()
            with Image.open(io.BytesIO(data)) as img:
                cells = np.asarray(img.convert('L'), dtype=np.uint8)
            return np.where(cells < 128, OCCUPIED, FREE).astype(np.uint8), version.resolution_m
    from apps.sim.setup import render_grid
    _, pgm = render_grid(floor)
    with Image.open(io.BytesIO(pgm)) as img:
        cells = np.asarray(img.convert('L'), dtype=np.uint8)
    return np.where(cells < 128, OCCUPIED, FREE).astype(np.uint8), floor.map.resolution_m


def png_b64(cells):
    buf = io.BytesIO()
    Image.fromarray(cells, mode='L').save(buf, format='PNG', optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


class SimScan:

    def __init__(self, robot, scan_id, mode, start_action, now, max_speed, max_duration=MAX_DURATION_S):
        world = robot.world
        self.robot, self.scan_id, self.mode, self.start_action = robot, scan_id, mode, start_action
        self.truth, self.res = world.truth()
        self.seen = np.zeros(self.truth.shape, dtype=bool)
        self.max_speed = max(0.05, min(max_speed, robot.model.max_speed_mps))
        self.phase = 'exploring' if mode == 'explore' else 'driving'
        self.start_pose = (robot.x, robot.y, robot.theta)
        self.goal = None         # {action_id, kind, x, y, theta (returnToStart)} while travelling to one
        self.ends_at = now + max_duration
        self.visited = set()
        self.route = []          # (x, y) still to drive to
        self.distance_m = 0.0
        self.next_reveal = now
        self.next_map = now
        self.adjacent = world.adjacent()
        self.nodes = world.floor.nodes
        self._reveal()
        self._visit()

    # What it has seen.

    def _cell(self, x, y):
        h, w = self.truth.shape
        col, from_bottom = int(x / self.res), int(y / self.res)
        if 0 <= col < w and 0 <= from_bottom < h:
            return h - 1 - from_bottom, col
        return None

    def _reveal(self):
        x0, y0 = self.robot.x, self.robot.y
        step = self.res / 2
        for i in range(RAYS):
            a = 2 * math.pi * i / RAYS
            dx, dy = math.cos(a) * step, math.sin(a) * step
            for k in range(int(SCAN_RANGE_M / step)):
                rc = self._cell(x0 + dx * k, y0 + dy * k)
                if rc is None:
                    break
                self.seen[rc] = True
                if self.truth[rc] == OCCUPIED:
                    break

    def cells(self):
        return np.where(self.seen, self.truth, UNKNOWN).astype(np.uint8)

    def area_m2(self):
        return float(np.count_nonzero(self.seen & (self.truth == FREE))) * self.res * self.res

    def frontiers(self):
        return len(self._reachable() - self.visited)

    # Exploring.

    def _nearest_node(self):
        return min(self.nodes, key=lambda k: math.hypot(self.nodes[k][0] - self.robot.x, self.nodes[k][1] - self.robot.y))

    def _visit(self):
        for key, (x, y) in self.nodes.items():
            if math.hypot(x - self.robot.x, y - self.robot.y) <= NEAR_NODE_M:
                self.visited.add(key)

    def _reachable(self):
        start = self._nearest_node()
        seen, todo = {start}, [start]
        while todo:
            for nxt, _ in self.adjacent.get(todo.pop(), ()):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    def _plan(self, to=None):
        """The way, along the graph, to the nearest node not yet visited, or to node `to`; [] when there is none."""
        start = self._nearest_node()
        dist, came, heap = {start: 0.0}, {}, [(0.0, start)]
        while heap:
            d, key = heapq.heappop(heap)
            if d > dist.get(key, math.inf):
                continue
            if (key == to) if to is not None else (key not in self.visited):
                path = [key]
                while path[-1] in came:
                    path.append(came[path[-1]])
                return [self.nodes[k] for k in reversed(path)]
            for nxt, length in self.adjacent.get(key, ()):
                if d + length < dist.get(nxt, math.inf):
                    dist[nxt], came[nxt] = d + length, key
                    heapq.heappush(heap, (d + length, nxt))
        return []

    # Goals (ICD Draft 6).

    def _clear(self, a, b):
        """No wall on the straight line from a to b."""
        steps = max(1, int(math.dist(a, b) / (self.res / 2)))
        for k in range(steps + 1):
            rc = self._cell(a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps)
            if rc is not None and self.truth[rc] == OCCUPIED:
                return False
        return True

    def go(self, action_id, kind, x=None, y=None):
        """A goal: exploreToward (x, y) or returnToStart. Replaces any goal under way. Returns why not, or None."""
        if self.phase in STOPPED:
            return STOPPED[self.phase]
        self.drop_goal(f'replaced by {kind}')
        theta = None
        if kind == 'returnToStart':
            x, y, theta = self.start_pose
        to = min(self.nodes, key=lambda k: math.hypot(self.nodes[k][0] - x, self.nodes[k][1] - y))
        route = self._plan(to) or [self.nodes[to]]
        if self._clear(route[-1], (x, y)):
            route.append((x, y))
        elif kind == 'returnToStart' or math.dist(route[-1], (x, y)) > GOAL_NEAR_M:
            return 'no way there'
        self.goal = {'action_id': action_id, 'kind': kind, 'x': x, 'y': y, 'theta': theta}
        self.route, self.phase, self.robot.dirty = route, 'travelling', True
        self.robot._action_state(action_id, kind, 'RUNNING')
        return None

    def drop_goal(self, why):
        """The goal under way, if any, is FAILED: something replaced it."""
        if self.goal:
            self.robot._action_state(self.goal['action_id'], self.goal['kind'], 'FAILED', why)
            self.goal = None

    def _arrive(self):
        goal, self.goal = self.goal, None
        self.robot._action_state(goal['action_id'], goal['kind'], 'FINISHED')
        self.phase = 'exploring' if self.mode == 'explore' and goal['kind'] == 'exploreToward' else 'waiting'
        self.robot.dirty = True

    def step(self, dt, now, held):
        """One simulator step. held: the robot must not move (a pause, an e-stop, a fatal error)."""
        r = self.robot
        r.v = r.omega = 0.0
        self._limits(now)
        if self.phase == 'travelling' and not held:
            if self.route:
                self._drive(dt)
            elif self.goal['theta'] is None or self._turn(self.goal['theta'], dt):
                self._arrive()
        if self.phase == 'exploring' and not held:
            if not self.route:
                self.route = self._plan()
                if not self.route:
                    self.phase = 'explored'
                    r.dirty = True
            if self.route:
                self._drive(dt)
        if now >= self.next_reveal:
            self.next_reveal = now + REVEAL_EVERY_S
            self._reveal()

    def _limits(self, now):
        r = self.robot
        if 100 * r.energy_wh / r.model.battery.capacity_wh <= SCAN_RESERVE_PCT:
            phase = 'lowBattery'
        elif now >= self.ends_at and self.phase != 'lowBattery':
            phase = 'timeUp'
        else:
            return
        if self.phase != phase:
            self.drop_goal(STOPPED[phase])
            self.phase, self.route, r.dirty = phase, [], True

    def _drive(self, dt):
        r = self.robot
        tx, ty = self.route[0]
        dist = math.hypot(tx - r.x, ty - r.y)
        if dist <= 0.01:
            self.route.pop(0)
            self._visit()
            return
        if not self._turn(math.atan2(ty - r.y, tx - r.x), dt):
            return
        move = min(dist, self.max_speed * dt)
        r.x += math.cos(r.theta) * move
        r.y += math.sin(r.theta) * move
        r.v = self.max_speed
        self.distance_m += move
        self._visit()

    def _turn(self, want, dt):
        """Turns towards heading `want`; True once facing it."""
        r = self.robot
        turn = (want - r.theta + math.pi) % (2 * math.pi) - math.pi
        if abs(turn) <= 0.02:
            return True
        step = min(abs(turn), r.model.turn_rate_rps * dt)
        r.theta = (r.theta + math.copysign(step, turn) + math.pi) % (2 * math.pi) - math.pi
        r.omega = math.copysign(r.model.turn_rate_rps, turn)
        return False

    # Messages.

    def info(self):
        refs = {'scanId': self.scan_id, 'phase': self.phase, 'area_m2': f'{self.area_m2():.1f}',
                'distance_m': f'{self.distance_m:.1f}', 'frontiers': str(self.frontiers())}
        return {'infoType': 'scan', 'infoLevel': 'INFO',
                'infoReferences': [{'referenceKey': k, 'referenceValue': v} for k, v in refs.items()]}

    def scan_map(self, now):
        """The map so far, if one is due: (grid, resolution) at no finer than MAP_CELL_M a cell."""
        if now < self.next_map:
            return None
        self.next_map = now + MAP_EVERY_S
        cells, res = self.cells(), self.res
        factor = max(1, math.ceil(MAP_CELL_M / res - 1e-9))
        if factor > 1:   # a cell is occupied if any it covers is, else free if any is, else unknown
            h, w = (cells.shape[0] // factor) * factor, (cells.shape[1] // factor) * factor
            blocks = cells[cells.shape[0] - h:, :w].reshape(h // factor, factor, w // factor, factor)
            occupied = (blocks == OCCUPIED).any(axis=(1, 3))
            free = (blocks == FREE).any(axis=(1, 3))
            cells = np.where(occupied, OCCUPIED, np.where(free, FREE, UNKNOWN)).astype(np.uint8)
            res = res * factor
        return {'png_base64': png_b64(cells), 'resolution_m': res, 'origin': [0.0, 0.0, 0.0]}

    def upload(self):
        """What the robot uploads: the ROS map_server pair, as a real robot's map_saver writes it."""
        yaml_text = (f'image: scan.png\nresolution: {self.res}\norigin: [0.0, 0.0, 0.0]\n'
                     f'negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\nmode: trinary\n')
        return {'scanId': self.scan_id, 'yaml': yaml_text, 'image_base64': png_b64(self.cells())}
