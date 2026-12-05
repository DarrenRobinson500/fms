"""URLs for apps.telemetry, rooted at /api/telemetry/."""
from django.urls import path

from . import views

urlpatterns = [
    path('kpis/', views.KpisView.as_view()),
    path('kpis/compute/', views.ComputeView.as_view()),
    path('events/', views.EventsView.as_view()),
    path('exports/', views.ExportsView.as_view()),
]
