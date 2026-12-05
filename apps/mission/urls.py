"""URLs for apps.mission, rooted at /api/mission/."""
from django.urls import path

from . import views

urlpatterns = [
    path('missions/', views.MissionListView.as_view()),
    path('missions/cancel-all/', views.CancelAllView.as_view()),
    path('missions/<int:pk>/', views.MissionDetailView.as_view()),
    path('missions/<int:pk>/cancel/', views.CancelView.as_view()),
    path('missions/<int:pk>/priority/', views.PriorityView.as_view()),
    path('stations/', views.StationOptionsView.as_view()),
]
