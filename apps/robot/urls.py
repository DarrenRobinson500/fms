"""URLs for apps.robot, rooted at /api/robot/."""
from django.urls import path

from . import views

urlpatterns = [
    path('models/', views.RobotModelListView.as_view()),
    path('models/<int:pk>/', views.RobotModelDetailView.as_view()),
    path('robots/', views.RobotListView.as_view()),
    path('robots/unregistered/', views.UnregisteredView.as_view()),
    path('robots/<int:pk>/', views.RobotDetailView.as_view()),
    path('robots/<int:pk>/maintenance/', views.MaintenanceView.as_view()),
    path('robots/<int:pk>/events/', views.RobotEventListView.as_view()),
]
