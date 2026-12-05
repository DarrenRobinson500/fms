"""Where a person works: their scope. An administrator gives a person whole sites, single floors, or both
(StaffProfile.sites and .floors, on the People page); a person with neither works everywhere. Scope is a hard
limit, enforced by the API: outside it a floor, and everything on it (maps, missions, robots, alerts), is not
found (404), and lists leave it out.

A robot is on the floor of the map it is on. One on no map yet is not on any floor, so everyone may see it.
Fleet-wide alerts (no floor) are seen by everyone.

Scope limits real sites only. The simulator's sites (Site.is_simulated, made by a scenario's first run) are not
real places, so everyone sees their floors, whatever their scope: otherwise each new scenario would need an
administrator before its run could be watched."""
from django.db.models import Q

from .models import Floor, Site

_UNSET = object()


def _profile(user):
    if user is None or not getattr(user, 'is_authenticated', False):
        return None
    try:
        return user.staff_profile
    except Exception:   # no profile (a service account): everywhere
        return None


def floor_ids(user):
    """None if the person works everywhere, else the frozenset of their floors' ids. Kept on the user object
    for the rest of the request."""
    cached = getattr(user, '_fleet_floor_ids', _UNSET)
    if cached is not _UNSET:
        return cached
    profile = _profile(user)
    ids = None
    if profile is not None:
        sites = list(profile.sites.values_list('pk', flat=True))
        floors = list(profile.floors.values_list('pk', flat=True))
        if sites or floors:
            ids = frozenset(Floor.objects.filter(Q(site_id__in=sites) | Q(pk__in=floors) | Q(site__is_simulated=True))
                            .values_list('pk', flat=True))
    if user is not None:
        user._fleet_floor_ids = ids
    return ids


def everywhere(user):
    return floor_ids(user) is None


def allows(user, floor_id):
    """May the person see and act on this floor? A record with no floor is only for those who work everywhere."""
    ids = floor_ids(user)
    if ids is None:
        return True
    try:
        return floor_id is not None and int(floor_id) in ids
    except (TypeError, ValueError):
        return False


def limit(qs, user, field='floor'):
    """The queryset cut to the person's floors (`field` names the floor, e.g. 'floor' or 'version__floor')."""
    ids = floor_ids(user)
    return qs if ids is None else qs.filter(**{f'{field}__in': ids})


def limit_or_fleet_wide(qs, user, field='floor'):
    """As limit, keeping rows with no floor (fleet-wide alerts)."""
    ids = floor_ids(user)
    return qs if ids is None else qs.filter(Q(**{f'{field}__in': ids}) | Q(**{f'{field}__isnull': True}))


def site_ids(user):
    """None if everywhere, else the sites the person has any floor of, or the whole of."""
    ids = floor_ids(user)
    if ids is None:
        return None
    profile = _profile(user)
    whole = set(profile.sites.values_list('pk', flat=True)) if profile else set()
    return frozenset(whole | set(Floor.objects.filter(pk__in=ids).values_list('site_id', flat=True)))


def whole_site(user, site_id):
    """Does the person have the whole of this site (so new floors on it are theirs too)?"""
    if everywhere(user):
        return True
    if site_id is not None and Site.objects.filter(pk=site_id, is_simulated=True).exists():
        return True
    profile = _profile(user)
    return bool(profile and site_id is not None and profile.sites.filter(pk=site_id).exists())


def robot_floor(robot):
    return robot.current_map_version.floor_id if robot.current_map_version_id else None


def allows_robot(user, robot):
    """A robot on no map yet is on no floor: anyone may see it."""
    floor = robot_floor(robot)
    return floor is None or allows(user, floor)
