"""Setting a robot's position from the live map (ICD Draft 3, Recovery): a robot that cannot localise by itself
is shown where it is by an operator, and fleetcore sends it VDA 5050 initPosition.

The web process sends robots only stops (apps.fleet.stop), so the request goes to fleetcore through Redis
(fleet:positions), as a resume does. The pose is on the robot's floor's current map; lastNodeId is the node
within 1 m of it, if there is one. The robot reports initPosition FAILED if it cannot localise there."""
import json
import math

from apps.core import audit, clock
from apps.map.models import MapCurrent
from apps.robot.live import POSITIONS, read_live, robot_key, sync_client

NEAR_NODE_M = 1.0


class PositionError(ValueError):
    pass


def set_position(user, robot, x, y, theta, reason):
    """Asks fleetcore to tell the robot where it is. Returns what is sent."""
    if not robot.current_map_version_id:
        raise PositionError(f'{robot.name} is on no floor yet.')
    current = MapCurrent.objects.select_related('version').filter(floor_id=robot.current_map_version.floor_id).first()
    if current is None:
        raise PositionError('Its floor has no current map.')
    key = robot_key(robot.manufacturer, robot.serial)
    live = read_live([key])[key]
    if not live.get('online'):
        raise PositionError(f'{robot.name} is offline.')
    if live.get('driving'):
        raise PositionError(f'{robot.name} is moving: stop it first.')
    nodes = [(math.hypot(n.x_m - x, n.y_m - y), n.key) for n in current.version.nodes.all()]
    near = min(nodes, default=(math.inf, ''))
    pose = {'robot': key, 'x': round(x, 3), 'y': round(y, 3), 'theta': round(theta, 4),
            'mapId': current.version.vda_map_id, 'lastNodeId': near[1] if near[0] <= NEAR_NODE_M else '',
            'at': clock.now()}
    sync_client().sadd(POSITIONS, json.dumps(pose, sort_keys=True))
    audit.record(user, 'set_position', robot, after={k: v for k, v in pose.items() if k != 'at'}, reason=reason)
    return pose


def init_position_message(pose, now, live=None):
    """What fleetcore sends for one pose: initPosition, after cancelOrder if the robot still has an order under way
    (live: its live state), which it would otherwise go on with from the wrong place. The cancel has traffic's id
    for it, so traffic sending it again is a repeat the robot ignores."""
    from apps.mission import orders
    live = live or {}
    cancel = ([orders.action('cancelOrder', f'{live["order_id"]}-cancel', 'NONE')]
              if live.get('order_id') and live.get('nodes_left') else [])
    return orders.instant(*cancel, orders.action(
        'initPosition', f'init-{int(now * 1000)}', 'NONE', x=pose['x'], y=pose['y'], theta=pose['theta'],
        mapId=pose['mapId'], lastNodeId=pose['lastNodeId']))
