"""Sending robots a new map (FMS-MCH-03): when a floor's current map moves (a publish, an approved map change,
a rollback), each robot on that floor gets the new map once it is idle or parked, never mid-manoeuvre.

A robot on an earlier map of its own floor is `map_behind` (the dispatcher's view). While it has work under
way it carries on: its plans keep the node keys every version shares, and traffic plans on the current
graph. A robot with no map, or a map of another floor, is behind too, and gets no work until it has its
floor's map. Once it has no mission and no route, it is given no new work and is sent, as an instant action,
downloadMap (mapId, mapVersion, sequence, mapHash, mapDownloadLink and the package's signature,
apps.map.signing). The robot checks the signature and that the sequence is newer than its own and fetches the
package, which takes time on a real robot; only once it reports downloadMap FINISHED is it sent enableMap
(ICD: Maps). Each step goes again, unchanged, every RESEND_S until the robot answers. A refusal (FAILED) is
shown as an alert, and the push starts again after RESEND_S with new actionIds, as a robot does not run an
actionId it has had again. Once the robot reports the new mapId, its record moves to the new version."""
import logging
from dataclasses import dataclass

from apps.core import fleetlog
from apps.mission import orders

from . import signing

logger = logging.getLogger('fleet.map')

RESEND_S = 30.0


def package_link(version):
    return f'/api/map/versions/{version.pk}/package/'


def download_action(current, tag):
    """The instant action that has a robot download its floor's current map."""
    version = current.version
    return orders.instant(
        orders.action('downloadMap', f'map-{tag}-download', 'NONE', mapId=version.vda_map_id,
                      mapVersion=str(version.number), sequence=current.sequence, mapHash=version.content_sha256,
                      mapDownloadLink=package_link(version),
                      signature=signing.sign(version.vda_map_id, current.sequence, version.content_sha256)))


def enable_action(current, tag):
    """The instant action that has a robot switch to the map it has downloaded."""
    return orders.instant(orders.action('enableMap', f'map-{tag}-enable', 'NONE', mapId=current.version.vda_map_id))


@dataclass
class Push:
    """Where one robot is in taking one map."""
    sequence: int
    attempt: int = 1
    step: str = 'download'     # download, then enable
    at: float | None = None    # when the current step was last sent


class MapPush:

    def __init__(self, dispatcher):
        self.d = dispatcher
        self.sent = {}   # robot key -> Push

    def step(self, views, busy, now, out):
        from apps.robot.models import Robot
        for pk, view in views.items():
            current = self.d.current.get(view.version.floor_id) if view.version is not None else None
            if current is None:
                continue
            if not view.map_behind:
                self.sent.pop(view.key, None)
                if not view.problem and view.robot.current_map_version_id != current.version_id:
                    Robot.objects.filter(pk=pk).update(current_map_version=current.version)   # it took the map
                    view.robot.current_map_version_id = current.version_id
                    fleetlog.log(logger, logging.INFO, 'robot on the new map', robot=view.key,
                                 map=current.version.vda_map_id)
                    from apps.fleet import alerts
                    alerts.clear_except(f'map:{view.key}:', (), at=now)   # its refusals are over: it took the map
                continue
            under_way = view.problem or view.stale or pk in busy or not view.order_done or self.d.traffic.busy(view.key)
            if view.map_missing and not view.problem:
                view.stale = view.stale or view.map_missing   # no work on another floor's map, or none
            if under_way:
                continue   # it gets the map when it is idle
            view.stale = f'waiting to take map {current.version.vda_map_id}'   # no new work meanwhile
            self._push(view, current, now, out)

    def _push(self, view, current, now, out):
        push = self.sent.get(view.key)
        if push is None or push.sequence != current.sequence:
            push = self.sent[view.key] = Push(current.sequence)
        tag = f'{current.floor_id}-{current.sequence}' + (f'-{push.attempt}' if push.attempt > 1 else '')
        actions = view.live.get('actions') or {}
        status = actions.get(f'map-{tag}-{push.step}')
        if status == 'FAILED':
            self._refused(view, current, push, now)
            return
        if push.step == 'download' and status == 'FINISHED':
            push.step, push.at = 'enable', None   # downloaded: switch now
        if push.at is not None and now - push.at < RESEND_S:
            return
        push.at = now
        build = download_action if push.step == 'download' else enable_action
        out.append((view.key, 'instantActions', build(current, tag)))
        fleetlog.log(logger, logging.INFO, f'map {push.step} sent', robot=view.key, map=current.version.vda_map_id,
                     sequence=current.sequence, attempt=push.attempt, was=view.live.get('map_id'))

    def _refused(self, view, current, push, now):
        """The robot refused a step: an operator sees why, and the push starts again after RESEND_S."""
        from apps.fleet import alerts
        from apps.fleet.models import Alert
        kind = 'mapDownloadRefused' if push.step == 'download' else 'mapEnableRefused'
        why = next((e.get('description') for e in view.live.get('errors') or [] if e.get('type') == kind), None)
        alerts.raise_alert(f'map:{view.key}:{current.sequence}', Alert.Kind.FAULT, Alert.Severity.WARNING,
                           f'{view.robot.serial} refused map {current.version.vda_map_id} '
                           f'({push.step}){": " + why if why else ""}', robot=view.robot, at=now)
        fleetlog.log(logger, logging.WARNING, f'map {push.step} refused', robot=view.key,
                     map=current.version.vda_map_id, attempt=push.attempt, why=why)
        push.attempt, push.step, push.at = push.attempt + 1, 'download', now
