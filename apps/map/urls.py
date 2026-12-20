"""URLs for apps.map, rooted at /api/map/."""
from django.urls import path

from . import views

urlpatterns = [
    path('versions/', views.VersionListView.as_view()),
    path('graph-schema/', views.GraphSchemaView.as_view()),
    path('versions/<int:pk>/', views.VersionDetailView.as_view()),
    path('versions/<int:pk>/draft/', views.NewDraftView.as_view()),
    path('versions/<int:pk>/grid/', views.GridView.as_view()),
    path('versions/<int:pk>/graph/', views.GraphView.as_view()),
    path('versions/<int:pk>/graph/yaml/', views.GraphYamlView.as_view()),
    path('versions/<int:pk>/graph/yaml/check/', views.GraphYamlCheckView.as_view()),
    path('versions/<int:pk>/checks/', views.ChecksView.as_view()),
    path('versions/<int:pk>/try-in-scenario/', views.TryInScenarioView.as_view()),
    path('versions/<int:pk>/publish/', views.PublishView.as_view()),
    path('versions/<int:pk>/nodes/', views.NodeListView.as_view()),
    path('versions/<int:pk>/nodes/<int:part>/', views.NodeDetailView.as_view()),
    path('versions/<int:pk>/edges/', views.EdgeListView.as_view()),
    path('versions/<int:pk>/edges/<int:part>/', views.EdgeDetailView.as_view()),
    path('versions/<int:pk>/zones/', views.ZoneListView.as_view()),
    path('versions/<int:pk>/zones/<int:part>/', views.ZoneDetailView.as_view()),
    path('floors/<int:floor>/current/', views.CurrentView.as_view()),
    path('floors/<int:floor>/plan/', views.FloorPlanView.as_view()),
    path('floors/<int:floor>/plan/image/', views.FloorPlanImageView.as_view()),
    path('floors/<int:floor>/rollback/', views.RollbackView.as_view()),
    path('floors/<int:floor>/staleness/', views.StalenessView.as_view()),
    path('versions/<int:pk>/package/', views.PackageView.as_view()),
    path('signing-key/', views.SigningKeyView.as_view()),
    path('versions/<int:pk>/scans/', views.VersionScansView.as_view()),
    path('scans/<int:pk>/', views.ScanDetailView.as_view()),
    path('scans/<int:pk>/resume/', views.ScanActionView.as_view(action='resume')),
    path('scans/<int:pk>/finish/', views.ScanActionView.as_view(action='finish')),
    path('scans/<int:pk>/discard/', views.ScanActionView.as_view(action='discard')),
    path('scans/<int:pk>/goal/', views.ScanGoalView.as_view()),
    path('scans/<int:pk>/decide/', views.ScanDecideView.as_view()),
    path('scans/<str:scan_id>/grid/', views.ScanGridView.as_view()),   # the robot's upload (ICD)
    path('changes/', views.ChangeListView.as_view()),
    path('changes/<int:pk>/', views.ChangeDetailView.as_view()),
    path('changes/<int:pk>/approve/', views.ChangeDecisionView.as_view(action='approve')),
    path('changes/<int:pk>/reject/', views.ChangeDecisionView.as_view(action='reject')),
    path('changes/<int:pk>/clear/', views.ChangeDecisionView.as_view(action='clear')),
]
