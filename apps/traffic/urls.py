"""URLs for apps.traffic, rooted at /api/traffic/."""
from django.urls import path

from . import views

urlpatterns = [
    path('reservations/', views.ReservationsView.as_view()),
    path('robots/<int:pk>/release/', views.ReleaseView.as_view()),
]
