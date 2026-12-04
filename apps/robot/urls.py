"""URLs for apps.robot, rooted at /api/robot/."""
from django.urls import path

from . import views

urlpatterns = [
    path('models/', views.RobotModelListView.as_view()),
    path('models/<int:pk>/', views.RobotModelDetailView.as_view()),
]
