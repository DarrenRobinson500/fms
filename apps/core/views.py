"""Signing in and out (rooted at /api/auth/), as blue's LoginView and LogoutView, without blue's MFA,
lockout and APRA logging."""
import logging

from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import LoginSerializer, UserSerializer

logger = logging.getLogger(__name__)


class LoginView(APIView):
    """POST /api/auth/login/ {email, password} -> {token, user}. The token is the same on every device."""
    permission_classes = [AllowAny]
    # A stale token sent with the request must not stop someone signing in.
    authentication_classes = []

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        user = serializer.validated_data['user']
        token, _ = Token.objects.get_or_create(user=user)
        logger.info('User %s signed in', user.pk)
        return Response({'token': token.key, 'user': UserSerializer(user).data})


class LogoutView(APIView):
    """POST /api/auth/logout/: ends the sign-in on every device (the token is deleted)."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        request.user.auth_token.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """GET /api/auth/me/: who the token belongs to. The front ends call it on load, so a token that
    no longer works sends the person back to sign in."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(UserSerializer(request.user).data)
