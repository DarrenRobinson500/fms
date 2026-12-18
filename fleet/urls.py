from pathlib import Path

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import FileResponse, Http404, JsonResponse
from django.urls import include, path, re_path
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.generic import RedirectView

from apps.customer.views import MenuView
from apps.orders.views import KitchenView


def health(request):
    """Up, and which version of the database it's on: the latest migration applied in each FMS app, so
    a deploy can be checked from a browser. ?full=1 also lists migrations in the code not yet applied.
    Always 200 while the server runs; a database or Redis problem is reported, not raised. Copied from
    blue, plus fleetcore: which instance holds the lock, how long since its last tick (it ticks ten times a
    second), and whether it has halted the release of work (build spec rule 2)."""
    data = {'status': 'ok'}
    try:
        from django.apps import apps
        from django.db.migrations.recorder import MigrationRecorder
        own = {c.label for c in apps.get_app_configs() if c.name.startswith('apps.')}
        latest = {}
        for app, name in MigrationRecorder.Migration.objects.filter(app__in=own).values_list('app', 'name'):
            latest[app] = max(latest.get(app, ''), name)
        data['migrations'] = dict(sorted(latest.items()))
        if request.GET.get('full'):
            from django.db import connection
            from django.db.migrations.executor import MigrationExecutor
            executor = MigrationExecutor(connection)
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            data['unapplied'] = [f'{m.app_label}.{m.name}' for m, _ in plan]
    except Exception as exc:  # still up; say what's wrong with the database
        data['database'] = f'error: {exc}'
    try:
        from apps.robot.live import read_fleetcore
        data['fleetcore'] = read_fleetcore() or 'not running'
    except Exception as exc:  # still up; say what's wrong with Redis
        data['redis'] = f'error: {exc}'
    return JsonResponse(data)


def _spa_view(spa_name, framed=False):
    """Serves a built single-page app's index.html; WhiteNoise serves its assets from /static/<name>/. framed: it
    may be shown in a frame by a page of this same site (the operator map in Site setup's Simulation, Run), not by
    another site; every other page keeps X-Frame-Options DENY."""
    def view(request, path=''):
        index = Path(settings.STATIC_ROOT) / spa_name / 'index.html'
        if not index.exists():
            raise Http404
        return FileResponse(open(index, 'rb'), content_type='text/html')
    return xframe_options_sameorigin(view) if framed else view


urlpatterns = [
    path('', RedirectView.as_view(url='/auth/', permanent=False)),
    path('admin/', admin.site.urls),
    path('health/', health),
    path('api/auth/', include('apps.core.urls')),
    path('api/core/', include('apps.core.api_urls')),
    path('api/site/', include('apps.site.urls')),
    path('api/robot/', include('apps.robot.urls')),
    path('api/map/', include('apps.map.urls')),
    path('api/mission/', include('apps.mission.urls')),
    path('api/traffic/', include('apps.traffic.urls')),
    path('api/fleet/', include('apps.fleet.urls')),
    path('api/sim/', include('apps.sim.urls')),
    path('api/telemetry/', include('apps.telemetry.urls')),
    path('api/docs/', include('apps.docs.urls')),
    re_path(r'^auth/.*$', _spa_view('auth')),
    re_path(r'^operator/.*$', _spa_view('operator', framed=True)),
    re_path(r'^coreadmin/.*$', _spa_view('coreadmin')),
    re_path(r'^site/.*$', _spa_view('site')),
    re_path(r'^docs/.*$', _spa_view('docs')),
    # Mock-ups of DOC-0009 Appendix B.2, placeholders until Orders is built (CONVENTIONS 162).
    path('customer/', MenuView.as_view()),
    path('orders/', KitchenView.as_view()),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
