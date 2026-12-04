"""URLs for signing in, rooted at /api/auth/."""
from django.urls import path

from .views import ChangePasswordView, LoginView, LogoutView, MeView

urlpatterns = [
    path('login/', LoginView.as_view()),
    path('logout/', LogoutView.as_view()),
    path('me/', MeView.as_view()),
    path('change-password/', ChangePasswordView.as_view()),
]
