"""URLs for the People pages, rooted at /api/core/ (as blue's apps.core.api_urls)."""
from django.urls import path

from . import views

urlpatterns = [
    path('registry/', views.RegistryView.as_view()),
    path('users/', views.PersonListView.as_view()),
    path('users/<int:pk>/', views.PersonDetailView.as_view()),
    path('users/<int:pk>/password/', views.PersonPasswordView.as_view()),
    path('functions/', views.FunctionListView.as_view()),
    path('functions/<int:pk>/', views.FunctionDetailView.as_view()),
    path('audit/', views.AuditLogView.as_view()),
]
