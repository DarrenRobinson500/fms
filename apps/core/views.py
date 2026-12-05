"""Signing in (rooted at /api/auth/), as blue's LoginView and LogoutView without blue's MFA, lockout and APRA
logging; and the People pages' API (rooted at /api/core/): users, functions and the audit log."""
import logging

from django.db.models import Prefetch
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.site.models import Site

from . import services
from .models import APPS, RESOURCE_REGISTRY, AuditLog, Function, StaffProfile, User
from .permissions import HasAppAccess, HasCapability, IsAdmin, is_admin
from .serializers import (
    AuditLogSerializer, ChangePasswordSerializer, FunctionSerializer, LoginSerializer, PersonSerializer,
    UserSerializer,
)

logger = logging.getLogger(__name__)


# ── Signing in ────────────────────────────────────────────────────────────────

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
    allowed_before_password_change = True

    def post(self, request):
        request.user.auth_token.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """GET /api/auth/me/: who the token belongs to, with their functions, apps and permissions. The front
    ends call it on load, so a token that no longer works sends the person back to sign in."""
    permission_classes = [IsAuthenticated]
    allowed_before_password_change = True

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class ChangePasswordView(APIView):
    """POST /api/auth/change-password/ {current_password, new_password}: a person changes their own password.
    current_password isn't needed while they must change it (they've just signed in with the one given)."""
    permission_classes = [IsAuthenticated]
    allowed_before_password_change = True

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={'user': request.user})
        serializer.is_valid(raise_exception=True)
        services.change_own_password(request.user, serializer.validated_data['new_password'])
        return Response({'user': UserSerializer(request.user).data})


# ── People ────────────────────────────────────────────────────────────────────

PEOPLE_READ = [IsAuthenticated, HasAppAccess('people')]
PEOPLE_WRITE = [IsAuthenticated, HasAppAccess('people'), HasCapability('people', 'users')]


def _people():
    return (User.objects.select_related('staff_profile')
            .prefetch_related(Prefetch('staff_profile__functions', queryset=Function.objects.only('id')),
                              'staff_profile__sites', 'staff_profile__floors')
            .order_by('email'))


def _error(exc):
    return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class RegistryView(APIView):
    """GET /api/core/registry/: the apps, and what can be granted in each, for the Authority page."""
    permission_classes = PEOPLE_READ

    def get(self, request):
        return Response({
            'apps': [{'key': k, 'label': label} for k, label in APPS],
            'capabilities': [{'key': f'{app}.{res}', 'app': app, 'label': label}
                             for app, resources in RESOURCE_REGISTRY.items() for res, label in resources],
            'roles': [{'key': k, 'label': label} for k, label in StaffProfile.Role.choices],
            # For choosing where a person works (their scope).
            'sites': [{'id': s.pk, 'name': s.name,
                       'floors': [{'id': f.pk, 'name': f.name} for f in s.floors.order_by('level')]}
                      for s in Site.objects.prefetch_related('floors')],
        })


class PersonListView(APIView):
    """GET /api/core/users/ (?active=1 for active only); POST creates a person with a first password,
    which they must change at first sign-in."""
    permission_classes = PEOPLE_WRITE

    def get(self, request):
        qs = _people()
        if request.query_params.get('active') == '1':
            qs = qs.filter(is_active=True)
        return Response(PersonSerializer(qs, many=True).data)

    def post(self, request):
        serializer = PersonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            services.check_person_change(request.user, None, serializer.validated_data, is_admin(request.user))
        except services.PeopleError as exc:
            return _error(exc)
        user = services.create_person(request.user, serializer)
        return Response(PersonSerializer(user).data, status=status.HTTP_201_CREATED)


class PersonDetailView(APIView):
    """GET or PATCH /api/core/users/<id>/. People are deactivated (is_active false), never deleted."""
    permission_classes = PEOPLE_WRITE

    def get_object(self, pk):
        return _people().filter(pk=pk).first()

    def get(self, request, pk):
        user = self.get_object(pk)
        if user is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(PersonSerializer(user).data)

    def patch(self, request, pk):
        user = self.get_object(pk)
        if user is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = PersonSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            services.check_person_change(request.user, user, serializer.validated_data, is_admin(request.user))
            if user.pk == request.user.pk and serializer.validated_data.get('is_active') is False:
                raise services.PeopleError('You cannot deactivate yourself.')
        except services.PeopleError as exc:
            return _error(exc)
        user = services.update_person(request.user, serializer)
        return Response(PersonSerializer(self.get_object(user.pk)).data)


class PersonPasswordView(APIView):
    """POST /api/core/users/<id>/password/ {password}: sets a person's password; they must change it at
    their next sign-in. Their current sign-ins end."""
    permission_classes = PEOPLE_WRITE

    def post(self, request, pk):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError

        user = User.objects.filter(pk=pk).select_related('staff_profile').first()
        if user is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if user.staff_profile.role == StaffProfile.Role.ADMIN and not is_admin(request.user):
            return _error('Only an administrator can change an administrator.')
        password = request.data.get('password') or ''
        try:
            validate_password(password, user)
        except ValidationError as exc:
            return Response({'password': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        services.set_password(request.user, user, password)
        Token.objects.filter(user=user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _functions():
    return Function.objects.prefetch_related('app_access', 'capabilities', 'staff_profiles__user')


class FunctionListView(APIView):
    """GET /api/core/functions/; POST creates one. Setting app_access or capabilities needs an administrator."""
    permission_classes = PEOPLE_WRITE

    def get(self, request):
        return Response(FunctionSerializer(_functions(), many=True).data)

    def post(self, request):
        serializer = FunctionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            fn = services.save_function(request.user, serializer, is_admin(request.user))
        except services.PeopleError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response(FunctionSerializer(_functions().get(pk=fn.pk)).data, status=status.HTTP_201_CREATED)


class FunctionDetailView(APIView):
    """GET or PATCH /api/core/functions/<id>/. Functions are deactivated, never deleted."""
    permission_classes = PEOPLE_WRITE

    def get(self, request, pk):
        fn = _functions().filter(pk=pk).first()
        if fn is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(FunctionSerializer(fn).data)

    def patch(self, request, pk):
        fn = _functions().filter(pk=pk).first()
        if fn is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = FunctionSerializer(fn, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            services.save_function(request.user, serializer, is_admin(request.user))
        except services.PeopleError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response(FunctionSerializer(_functions().get(pk=pk)).data)


class AuditPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 500


class AuditLogView(APIView):
    """GET /api/core/audit/ (?object_type=site.station&object_id=3, ?user=<id>, ?action=update): newest
    first, 50 a page. Administrators only."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request):
        qs = AuditLog.objects.select_related('user')
        for param, field in (('object_type', 'object_type'), ('object_id', 'object_id'),
                             ('user', 'user_id'), ('action', 'action')):
            value = request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: value})
        paginator = AuditPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(AuditLogSerializer(page, many=True).data)
