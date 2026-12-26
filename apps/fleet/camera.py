"""Seeing what a robot's camera sees (ICD Draft 6, Camera; DOC-0014).

An operator or administrator (capability operator.robot_camera) asks for a picture: `ask` records it and queues
it for fleetcore, which sends the robot captureImage with a new imageId (CameraFollower). The robot blurs people,
fails closed, and uploads a JPEG to /api/fleet/images/<imageId>/ (`receive`). A refusal (the action FAILED) is
kept with the robot's reason. Where a site has camera_on_blocked, fleetcore also asks once when a robot newly
reports pathBlocked or stuck, at most once a minute per robot.

The FMS refuses a picture itself where the robot stands in a no_camera zone of its map (the robot checks too, by
its own pose). Pictures are kept FLEET_CAMERA_KEEP_H hours (default 24) and then deleted; every request and every
view is in the audit log."""
import io
import json
import logging
import math
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction

from apps.core import audit, clock, fleetlog

logger = logging.getLogger('fleet.camera')

MAX_BYTES = 1024 * 1024        # ICD: a JPEG of at most 1 MB
MAX_WIDTH = 1280
ANSWER_S = 90.0                # no answer from the robot in this long: given up (its three upload tries can take 60 s)
BLOCKED_EVERY_S = 60.0         # at most one picture a minute per robot for being blocked
BLOCKED_ERRORS = ('pathBlocked', 'stuck')
TIDY_EVERY_S = 60.0            # how often fleetcore deletes old pictures, whether or not anyone asks for one
BEFORE_ALERT_S = 900.0         # an alert's picture may be this much older: 'kept waiting' is raised after 10 minutes


class CameraError(ValueError):
    """A refusal, in words a person can read."""


def keep_hours():
    return float(getattr(settings, 'FLEET_CAMERA_KEEP_H', 24))


def action_id(image_id):
    return f'img-{image_id}'


def capture_action(image):
    from apps.mission import orders
    return orders.instant(orders.action('captureImage', action_id(image.image_id), 'NONE', imageId=image.image_id,
                                        reason=image.reason, maxWidth=MAX_WIDTH))


def purge(now=None):
    """Deletes pictures older than the keeping time. Returns how many."""
    from .models import RobotImage
    cutoff = (now or clock.utcnow()) - timedelta(hours=keep_hours())
    deleted, _ = RobotImage.objects.filter(asked_at__lt=cutoff).delete()
    return deleted


def tidy():
    """Deletes old pictures, and gives up on any asked for that nobody follows any more (fleetcore restarted, or the
    robot said it had sent one that never came)."""
    from .models import RobotImage
    purge()
    lost = clock.utcnow() - timedelta(seconds=2 * ANSWER_S)
    RobotImage.objects.filter(status=RobotImage.Status.ASKED, asked_at__lt=lost).update(
        status=RobotImage.Status.FAILED, why='no picture arrived')


def alert_picture(alert):
    """The id of the newest picture of what held up the robot an alert is about, or None: for a robot that reports
    itself stuck or blocked, or is kept waiting. Seeing it still needs operator.robot_camera."""
    from .models import Alert, RobotImage
    if alert.robot_id is None or not (alert.kind == Alert.Kind.STUCK
                                     or alert.key.startswith(('robot-stuck:', 'robot-blocked:'))):
        return None
    images = RobotImage.objects.filter(robot_id=alert.robot_id, status=RobotImage.Status.RECEIVED,
                                       asked_at__gte=alert.raised_at - timedelta(seconds=BEFORE_ALERT_S))
    if alert.cleared_at:
        images = images.filter(asked_at__lte=alert.cleared_at)
    return images.order_by('-asked_at').values_list('pk', flat=True).first()


def _inside(x, y, ring):
    """Whether (x, y) is inside a polygon ring [[x, y], ...] (crossing count)."""
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def no_camera_zone(robot, live):
    """The name of the no_camera zone of the robot's map it stands in (not in a hole in it), or None. By the robot's
    centre: the robot itself checks its whole body."""
    from apps.map.models import MapZone
    x, y = live.get('x'), live.get('y')
    if robot.current_map_version_id is None or x is None or y is None:
        return None
    for zone in MapZone.objects.filter(version_id=robot.current_map_version_id, kind=MapZone.Kind.NO_CAMERA):
        outer, *holes = [[list(p[:2]) for p in ring] for ring in (zone.polygon or {}).get('coordinates') or []] or [[]]
        if _inside(x, y, outer) and not any(_inside(x, y, hole) for hole in holes):
            return zone.name
    return None


def _create(user, robot, reason, live):
    from .models import RobotImage
    image = RobotImage.objects.create(
        image_id=uuid.uuid4().hex, robot=robot, reason=reason, asked_by=user if user and user.is_authenticated else None,
        asked_at=clock.utcnow(),   # the FMS's time, as alerts are
        map_id=live.get('map_id') or '', x_m=live.get('x'), y_m=live.get('y'), theta_rad=live.get('theta'))
    audit.record(user, 'ask_camera_image', image, None, {'robot': robot.pk, 'reason': reason})
    return image


def ask(user, robot, reason='operator'):
    """Asks the robot for a picture. Refused if it is offline or in a no_camera zone."""
    from apps.robot.live import CAMERA, read_live, robot_key, sync_client
    key = robot_key(robot.manufacturer, robot.serial)
    live = read_live([key])[key]
    if not live.get('online'):
        raise CameraError(f'{robot.name} is offline.')
    zone = no_camera_zone(robot, live)
    if zone:
        raise CameraError(f'{robot.name} is in {zone}, where the camera is not allowed.')
    purge()
    with transaction.atomic():
        image = _create(user, robot, reason, live)
        transaction.on_commit(lambda: sync_client().rpush(CAMERA, json.dumps(
            {'image_id': image.image_id, 'robot': key})))
    fleetlog.log(logger, logging.INFO, 'camera picture asked for', robot=key, image=image.image_id, reason=reason)
    return image


def read_jpeg(data):
    """(width, height) of a JPEG, or CameraError."""
    from PIL import Image, UnidentifiedImageError
    if len(data) > MAX_BYTES:
        raise CameraError(f'The picture is {len(data) // 1024} KB: at most {MAX_BYTES // 1024} KB.')
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format != 'JPEG':
                raise CameraError(f'The picture must be a JPEG, not {img.format}.')
            img.verify()
            return img.size
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise CameraError('The picture is not an image the FMS can read.') from exc


def receive(user, image_id, data, pose=None):
    """The robot's upload. The same picture sent again is accepted and changes nothing."""
    from .models import RobotImage
    width, height = read_jpeg(data)
    with transaction.atomic():
        image = RobotImage.objects.select_for_update().filter(image_id=image_id).first()
        if image is None:
            raise CameraError('No picture was asked for with that imageId, or it has been deleted.')
        if image.status == RobotImage.Status.RECEIVED:
            return image
        if image.status == RobotImage.Status.FAILED:
            raise CameraError('The FMS has given up on this picture: take a new one when asked.')
        image.jpeg, image.width, image.height = data, width, height
        image.status, image.received_at = RobotImage.Status.RECEIVED, clock.utcnow()
        for field, value in zip(('x_m', 'y_m', 'theta_rad'), pose or ()):
            if value is not None and math.isfinite(value):
                setattr(image, field, value)
        image.save()
    fleetlog.log(logger, logging.INFO, 'camera picture received', robot=image.robot_id, image=image_id,
                 kb=len(data) // 1024)
    return image


def fail(image_id, why):
    from .models import RobotImage
    updated = RobotImage.objects.filter(image_id=image_id, status=RobotImage.Status.ASKED).update(
        status=RobotImage.Status.FAILED, why=(why or 'not sent')[:200])
    if updated:
        fleetlog.log(logger, logging.INFO, 'camera picture not sent', image=image_id, why=why)


def viewed(user, image):
    audit.record(user, 'view_camera_image', image, None, {'robot': image.robot_id, 'asked_at': image.asked_at.isoformat()})


class CameraFollower:
    """fleetcore's part, once a clock second: sends the pictures people asked for, follows each until it arrives or
    the robot refuses it, and asks by itself for a robot that has newly reported itself blocked where its site
    wants that."""

    def __init__(self):
        self.waiting = {}        # image_id -> (robot key, when sent)
        self.blocked = {}        # robot key -> blocking error types last seen
        self.blocked_at = {}     # robot key -> when a blocked picture was last asked for
        self.tidied_at = float('-inf')

    def step(self, commands, live, now):
        """commands: [{'image_id', 'robot'}] from people. live: {robot key: live state}. Returns messages to send:
        [(robot key, 'instantActions', body)]."""
        from .models import RobotImage
        out = []
        if not 0 <= now - self.tidied_at < TIDY_EVERY_S:
            self.tidied_at = now
            tidy()
        for c in commands:
            image = RobotImage.objects.filter(image_id=c['image_id'], status=RobotImage.Status.ASKED).first()
            if image is not None:
                out.append((c['robot'], 'instantActions', capture_action(image)))
                self.waiting[image.image_id] = (c['robot'], now)
        out += self._blocked(live, now)
        for image_id, (key, sent) in list(self.waiting.items()):
            state = live.get(key) or {}
            status = (state.get('actions') or {}).get(action_id(image_id))
            if status == 'FAILED':
                fail(image_id, (state.get('action_reasons') or {}).get(action_id(image_id)) or 'the robot did not say why')
                del self.waiting[image_id]
            elif status == 'FINISHED':
                del self.waiting[image_id]
            elif now - sent > ANSWER_S:
                fail(image_id, f'no picture from the robot within {ANSWER_S:.0f} s')
                del self.waiting[image_id]
        return out

    def _blocked(self, live, now):
        from apps.robot.models import Robot
        out = []
        for key, state in live.items():
            errors = {e.get('type') for e in state.get('errors') or []} & set(BLOCKED_ERRORS)
            new = errors - self.blocked.get(key, set())
            self.blocked[key] = errors
            if not new or not state.get('online') or now - self.blocked_at.get(key, float('-inf')) < BLOCKED_EVERY_S:
                continue
            manufacturer, _, serial = key.partition('/')
            robot = (Robot.objects.select_related('current_map_version__floor__site')
                     .filter(manufacturer=manufacturer, serial=serial).first())
            site = robot.current_map_version.floor.site if robot and robot.current_map_version else None
            if site is None or not site.camera_on_blocked or no_camera_zone(robot, state):
                continue
            self.blocked_at[key] = now
            with transaction.atomic():
                image = _create(None, robot, 'blocked', state)
            out.append((key, 'instantActions', capture_action(image)))
            self.waiting[image.image_id] = (key, now)
            fleetlog.log(logger, logging.INFO, 'camera picture asked for', robot=key, image=image.image_id,
                         reason='blocked', errors=sorted(new))
        return out
