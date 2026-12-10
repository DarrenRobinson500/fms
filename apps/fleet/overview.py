"""The overview page's figures (GET /api/fleet/overview/): what the home page after sign-in shows on its
picture of the whole system. Anyone signed in may ask; each figure is only given for an app the person may
open, and every count keeps to their scope (apps.site.scope).

- `works_on`: the person's scope in words ("Everywhere", or sites and site / floor names).
- `counts`: operator (robots online, open alerts, robots stopped), site (map changes waiting for a person),
  people (active people), docs (documents, and how many have a published version), robots (real and simulated:
  for everyone).
- `processes`: whether each part of the fleet engine is up, from what each last wrote to Redis: web (this
  answer), fleetcore (its tick), vdabridge and the broker (the bridge's mark, apps.bridge.bridge), workers
  (each Celery worker's mark, fleet.celery). Each is {state: running|halted|down|unknown, detail}."""
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.models import User
from apps.core.permissions import user_apps
from apps.site import scope
from apps.site.models import Floor, Site

FLEETCORE_SILENT_S = 3     # it ticks ten times a second
BRIDGE_SILENT_S = 6        # it marks itself every 2 s
WORKER_SILENT_S = 30       # each worker marks itself every 10 s


def works_on(user):
    """The person's scope in words, in site order: whole sites by name, single floors as 'Site / Floor'."""
    if scope.everywhere(user):
        return 'Everywhere'
    profile = user.staff_profile
    whole = set(profile.sites.values_list('pk', flat=True))
    floors = set(profile.floors.values_list('pk', flat=True))
    parts = []
    for site in Site.objects.order_by('name'):
        if site.pk in whole:
            parts.append(site.name)
    for floor in Floor.objects.select_related('site').filter(pk__in=floors).exclude(site_id__in=whole)\
            .order_by('site__name', 'level'):
        parts.append(f'{floor.site.name} / {floor.name}')
    return ', '.join(parts)


def _process(state, detail=''):
    return {'state': state, 'detail': detail}


def processes():
    from apps.robot.live import read_bridge, read_fleetcore, read_workers
    out = {'web': _process('running')}
    try:
        core = read_fleetcore()
        bridge = read_bridge()
        workers = read_workers()
    except Exception as exc:   # Redis down: nothing can be said about the rest
        unknown = _process('unknown', f'Redis: {exc}')
        return {**out, 'fleetcore': unknown, 'vdabridge': unknown, 'broker': unknown, 'workers': unknown}
    if not core or core.get('tick_age_s', FLEETCORE_SILENT_S + 1) > FLEETCORE_SILENT_S:
        out['fleetcore'] = _process('down', 'Not running')
    elif core.get('halted'):
        out['fleetcore'] = _process('halted', 'No new work is being released')
    else:
        out['fleetcore'] = _process('running')
    if not bridge or bridge.get('age_s', BRIDGE_SILENT_S + 1) > BRIDGE_SILENT_S:
        out['vdabridge'] = _process('down', 'Not running')
        out['broker'] = _process('unknown', 'The bridge is not running, so nothing has checked it')
    else:
        out['vdabridge'] = _process('running')
        out['broker'] = _process('running') if bridge.get('broker') == 'connected' else \
            _process('down', 'The bridge cannot reach it')
    alive = [host for host, age in workers.items() if age <= WORKER_SILENT_S]
    out['workers'] = _process('running', f'{len(alive)} worker(s)') if alive else _process('down', 'No worker running')
    return out


def counts(user, apps):
    from apps.fleet.models import Alert
    from apps.fleet.stop import stopped
    from apps.map.models import MapChange
    from apps.robot.live import read_live, robot_key
    from apps.robot.models import Robot

    robots = [r for r in Robot.objects.select_related('current_map_version') if scope.allows_robot(user, r)]
    out = {'robots': {'real': sum(1 for r in robots if not r.is_virtual),
                      'simulated': sum(1 for r in robots if r.is_virtual)}}
    if 'operator' in apps:
        keys = [robot_key(r.manufacturer, r.serial) for r in robots]
        try:
            live, under_stop = read_live(keys), stopped()
            online = sum(1 for k in keys if live[k]['online'])
            stopped_now = sum(1 for k in keys if k in under_stop)
        except Exception:   # Redis down: these are unknown, not zero
            online = stopped_now = None
        alerts = scope.limit_or_fleet_wide(Alert.objects.filter(cleared_at__isnull=True), user).count()
        out['operator'] = {'robots_online': online, 'alerts_open': alerts, 'robots_stopped': stopped_now}
    if 'site' in apps:
        out['site'] = {'map_changes_to_review': scope.limit(
            MapChange.objects.filter(status=MapChange.Status.PROPOSED), user).count()}
    if 'people' in apps:
        out['people'] = {'active': User.objects.filter(is_active=True).count()}
    if 'docs' in apps:
        from apps.docs.models import Document, Version
        out['docs'] = {'documents': Document.objects.count(),
                       'published': Version.objects.filter(status=Version.Status.PUBLISHED).count()}
    return out


class OverviewView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        apps = user_apps(request.user)
        return Response({'works_on': works_on(request.user), 'apps': sorted(apps),
                         'counts': counts(request.user, apps), 'processes': processes()})
