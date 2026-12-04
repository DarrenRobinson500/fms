"""Raising and clearing alerts. Called by fleetcore, the dispatcher and traffic (synchronous code: from
fleetcore through its database worker), and by the fleet stop API."""
import logging
from datetime import datetime, timezone

from apps.core import clock, fleetlog

from .models import Alert

logger = logging.getLogger('fleet.alerts')


def _at(at):
    if at is None:
        at = clock.now()
    return at if isinstance(at, datetime) else datetime.fromtimestamp(at, timezone.utc)


def raise_alert(key, kind, severity, message, *, robot=None, floor=None, mission=None, detail=None, at=None):
    """Opens an alert under key, unless one is open already. Returns the open alert."""
    open_ = Alert.objects.filter(key=key, cleared_at__isnull=True).first()
    if open_ is not None:
        return open_
    if floor is None and robot is not None and robot.current_map_version_id:
        floor = robot.current_map_version.floor
    alert = Alert.objects.create(key=key, kind=kind, severity=severity, message=message[:500], robot=robot,
                                 floor=floor, mission=mission, detail=detail or {}, raised_at=_at(at))
    level = {'critical': logging.ERROR, 'warning': logging.WARNING}.get(severity, logging.INFO)
    fleetlog.log(logger, level, 'alert', kind=kind, message=message, alert=alert.pk)
    return alert


def clear_alert(key, at=None):
    """Clears the open alert under key, if there is one."""
    return Alert.objects.filter(key=key, cleared_at__isnull=True).update(cleared_at=_at(at))


def clear_alerts(keys, at=None):
    """Clears the open alerts under any of keys, in one query."""
    return Alert.objects.filter(key__in=list(keys), cleared_at__isnull=True).update(cleared_at=_at(at))


def clear_except(prefix, keep, at=None):
    """Clears open alerts whose key starts with prefix, other than those in keep."""
    stale = Alert.objects.filter(key__startswith=prefix, cleared_at__isnull=True).exclude(key__in=list(keep))
    return stale.update(cleared_at=_at(at))
