"""URLs for apps.sim, rooted at /api/sim/."""
from django.urls import path

from . import views

urlpatterns = [
    path('scenarios/', views.ScenarioListView.as_view()),
    path('runs/', views.RunListView.as_view()),
    path('runs/<int:pk>/', views.RunDetailView.as_view()),
    path('runs/<int:pk>/stop/', views.RunStopView.as_view()),
]
