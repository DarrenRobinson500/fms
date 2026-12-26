"""URLs for apps.fleet, rooted at /api/fleet/."""
from django.urls import path

from . import views
from .overview import OverviewView

urlpatterns = [
    path('stop/', views.StopView.as_view()),
    path('status/', views.StatusView.as_view()),
    path('resume/', views.ResumeAllView.as_view()),
    path('robots/<int:pk>/resume/', views.ResumeRobotView.as_view()),
    path('floors/<int:pk>/resume/', views.ResumeFloorView.as_view()),
    path('robots/<int:pk>/position/', views.SetPositionView.as_view()),
    path('robots/<int:pk>/images/', views.RobotImagesView.as_view()),
    path('robot-images/<int:pk>/', views.RobotImageView.as_view()),
    path('images/<str:image_id>/', views.ImageUploadView.as_view()),   # the robot's upload (ICD Draft 6)
    path('alerts/', views.AlertListView.as_view()),
    path('alerts/<int:pk>/acknowledge/', views.AcknowledgeView.as_view()),
    path('overview/', OverviewView.as_view()),
]
