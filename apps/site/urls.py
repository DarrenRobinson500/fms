"""URLs for apps.site, rooted at /api/site/."""
from django.urls import path

from . import views

urlpatterns = [
    path('sites/', views.SiteListView.as_view()),
    path('sites/<int:pk>/', views.SiteDetailView.as_view()),
    path('floors/', views.FloorListView.as_view()),
    path('floors/<int:pk>/', views.FloorDetailView.as_view()),
    path('stations/', views.StationListView.as_view()),
    path('stations/<int:pk>/', views.StationDetailView.as_view()),
]
