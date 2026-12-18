"""URLs for apps.sim, rooted at /api/sim/."""
from django.urls import path

from . import views

# Scenarios and robot models each have the same calls. Floors are the Sites page's (CONVENTIONS 160).
KINDS = (('scenarios', 'scenario'), ('robot-models', 'robot_model'))


def _documents(prefix, kind):
    k = {'kind': kind}
    return [
        path(f'{prefix}/', views.ScenarioListView.as_view(), k),
        path(f'{prefix}/check/', views.ScenarioCheckView.as_view(), k),
        path(f'{prefix}/<str:name>/', views.ScenarioDetailView.as_view(), k),
        path(f'{prefix}/<str:name>/draft/', views.ScenarioDraftView.as_view(), k),
        path(f'{prefix}/<str:name>/publish/', views.ScenarioPublishView.as_view(), k),
        path(f'{prefix}/<str:name>/versions/<int:number>/', views.ScenarioVersionView.as_view(), k),
        path(f'{prefix}/<str:name>/download/', views.ScenarioDownloadView.as_view(), k),
    ]


urlpatterns = [
    # Before the documents' <name>/: a key has no hyphen, so neither is ever taken for one.
    path('robot-models/download-all/', views.RobotModelsDownloadView.as_view()),
    path('robot-models/<str:name>/charge/', views.RobotModelChargeView.as_view()),
] + [p for prefix, kind in KINDS for p in _documents(prefix, kind)] + [
    path('schemas/', views.SchemaView.as_view()),
    path('runs/', views.RunListView.as_view()),
    path('runs/live/', views.LiveRunView.as_view()),
    path('runs/<int:pk>/', views.RunDetailView.as_view()),
    path('runs/<int:pk>/stop/', views.RunStopView.as_view()),
    path('runs/<int:pk>/speed/', views.RunSpeedView.as_view()),
    path('runs/<int:pk>/report/', views.RunReportView.as_view()),
    path('pause/', views.PauseView.as_view()),
]
