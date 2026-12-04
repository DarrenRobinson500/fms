"""Who may do what, as in blue's apps.core.permissions.

- App access (FunctionAppAccess): a function opens an app, so its holders can read the app's pages.
- Capability (FunctionCapability): a function may change one kind of record in an app.
- Admin (StaffProfile access level): may change what functions are allowed to do (the Authority page).
A superuser has every app and capability. Inactive functions and inactive users grant nothing.

Views declare both, as blue's do:
    permission_classes = [IsAuthenticated, HasAppAccess('people'), HasCapability('people', 'users')]
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import APPS, RESOURCE_REGISTRY, FunctionAppAccess, FunctionCapability, StaffProfile


def _active(user):
    return bool(user and user.is_authenticated and user.is_active)


def _function_ids(user):
    try:
        return list(user.staff_profile.functions.filter(is_active=True).values_list('id', flat=True))
    except StaffProfile.DoesNotExist:
        return []


def is_admin(user):
    """The Admin access level on the People page. A superuser is one too."""
    if not _active(user):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'staff_profile', None)
    return bool(profile and profile.role == StaffProfile.Role.ADMIN)


def user_apps(user):
    """The app keys the person may open."""
    if not _active(user):
        return set()
    if user.is_superuser:
        return {key for key, _ in APPS}
    return set(FunctionAppAccess.objects.filter(function_id__in=_function_ids(user)).values_list('app', flat=True))


def user_capabilities(user):
    """The (app, resource) pairs the person may change."""
    if not _active(user):
        return set()
    if user.is_superuser:
        return {(app, res) for app, resources in RESOURCE_REGISTRY.items() for res, _ in resources}
    return set(FunctionCapability.objects.filter(function_id__in=_function_ids(user))
               .values_list('app', 'resource'))


def user_has_capability(user, app, resource):
    return (app, resource) in user_capabilities(user)


class IsAdmin(BasePermission):
    message = 'Only an administrator can do this.'

    def has_permission(self, request, view):
        return is_admin(request.user)


class IsAdminToChange(BasePermission):
    """Anyone allowed in may look; only an administrator may change."""
    message = 'Only an administrator can change this.'

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS or is_admin(request.user)


def HasAppAccess(*apps):
    """Any one of the apps will do."""
    class _HasAppAccess(BasePermission):
        message = 'Your functions do not include this app.'

        def has_permission(self, request, view):
            return bool(user_apps(request.user) & set(apps))

    return _HasAppAccess


def HasCapability(app, resource):
    """Reads pass (app access governs them); changes need the grant."""
    class _HasCapability(BasePermission):
        message = f'Your functions do not allow changing {resource} ({app}).'

        def has_permission(self, request, view):
            return request.method in SAFE_METHODS or user_has_capability(request.user, app, resource)

    return _HasCapability
