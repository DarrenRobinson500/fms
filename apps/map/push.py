"""Sending robots a new map (FMS-MCH-03): when a floor's current map moves (a publish, an approved map change,
a rollback), each robot on that floor gets the new map once it is idle or parked, never mid-manoeuvre.

A robot on an earlier map of its own floor is `map_behind` (the dispatcher's view). While it has work under
way it carries on: its plans keep the node keys every version shares, and traffic plans on the current
graph. Once it has no mission and no route, it is given no new work and is sent, as instant actions,
downloadMap (mapId, mapVersion, sequence, mapHash, mapDownloadLink and the package's signature,
apps.map.signing) then enableMap. The robot checks the signature and that the sequence is newer than its own,
fetches the package and reports the new mapId; until it does, the actions go again every RESEND_S. Once it
does, its record moves to the new version."""
import logging

from apps.core import fleetlog
from apps.mission import orders

from . import signing

logger = logging.getLogger('fleet.map')

RESEND_S = 30.0


def package_link(version):
    return f'/api/map/versions/{version.pk}/package/'


def map_actions(current, tag):
    """The instant actions that give a robot its floor's current map."""
    version = current.version
    return orders.instant(
        orders.action('downloadMap', f'map-{tag}-download', 'NONE', mapId=version.vda_map_id,
                      mapVersion=str(version.number), sequence=current.sequence, mapHash=version.content_sha256,
                      mapDownloadLink=package_link(version),
                      signature=signing.sign(version.vda_map_id, current.sequence, version.content_sha256)),
        orders.action('enableMap', f'map-{tag}-enable', 'NONE', mapId=version.vda_map_id))


class MapPush:

    def __init__(self, dispatcher):
        self.d = dispatcher
        self.sent = {}   # robot key -> (sequence, when sent)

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
                continue
            if view.problem or view.stale or pk in busy or not view.order_done or self.d.traffic.busy(view.key):
                continue   # under way: it gets the map when it is idle
            view.stale = f'waiting to take map {current.version.vda_map_id}'   # no new work meanwhile
            sequence, when = self.sent.get(view.key, (None, None))
            if sequence == current.sequence and now - when < RESEND_S:
                continue
            self.sent[view.key] = (current.sequence, now)
            out.append((view.key, 'instantActions', map_actions(current, f'{current.floor_id}-{current.sequence}')))
            fleetlog.log(logger, logging.INFO, 'map sent', robot=view.key, map=current.version.vda_map_id,
                         sequence=current.sequence, was=view.live.get('map_id'))
