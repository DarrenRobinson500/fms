"""URLs for apps.map, rooted at /api/map/."""
from django.urls import path

from . import views

urlpatterns = [
    path('versions/', views.VersionListView.as_view()),
    path('versions/<int:pk>/', views.VersionDetailView.as_view()),
    path('versions/<int:pk>/draft/', views.NewDraftView.as_view()),
    path('versions/<int:pk>/grid/', views.GridView.as_view()),
    path('versions/<int:pk>/graph/', views.GraphView.as_view()),
    path('versions/<int:pk>/checks/', views.ChecksView.as_view()),
    path('versions/<int:pk>/publish/', views.PublishView.as_view()),
    path('versions/<int:pk>/nodes/', views.NodeListView.as_view()),
    path('versions/<int:pk>/nodes/<int:part>/', views.NodeDetailView.as_view()),
    path('versions/<int:pk>/edges/', views.EdgeListView.as_view()),
    path('versions/<int:pk>/edges/<int:part>/', views.EdgeDetailView.as_view()),
    path('versions/<int:pk>/zones/', views.ZoneListView.as_view()),
    path('versions/<int:pk>/zones/<int:part>/', views.ZoneDetailView.as_view()),
    path('floors/<int:floor>/current/', views.CurrentView.as_view()),
    path('floors/<int:floor>/rollback/', views.RollbackView.as_view()),
]
