"""URLs for apps.docs, rooted at /api/docs/ (see apps.docs.views)."""
from django.urls import path

from . import views

urlpatterns = [
    path('documents/', views.DocumentListView.as_view()),
    path('documents/authors/', views.AuthorsView.as_view()),
    path('documents/by-ref/<str:ref>/', views.DocumentByRefView.as_view()),
    path('documents/<int:pk>/', views.DocumentDetailView.as_view()),
    path('documents/<int:pk>/reset/', views.DocumentResetView.as_view()),
    path('documents/<int:pk>/pictures/', views.DocumentPictureView.as_view()),
    path('pictures/<uuid:key>/', views.PictureView.as_view()),
    path('versions/<int:pk>/', views.VersionView.as_view()),
    path('versions/<int:pk>/publish/', views.PublishView.as_view()),
    path('versions/<int:pk>/download/', views.DownloadView.as_view()),
    path('versions/<int:pk>/line-anchors/', views.LineAnchorCreateView.as_view()),
    path('line-anchors/<str:key>/', views.LineAnchorDetailView.as_view()),
    path('comments/', views.CommentListView.as_view()),
    path('comments/<int:pk>/', views.CommentDetailView.as_view()),
    path('comments/<int:pk>/resolve/', views.CommentResolveView.as_view()),
]
