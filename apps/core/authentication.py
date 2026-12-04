"""Token sign-in, as blue's, plus blue's forced password change: a person whose password someone else set
may only change it, see who they are, or sign out, until they choose their own. Views say they are
allowed before then with `allowed_before_password_change = True`."""
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import PermissionDenied

PASSWORD_CHANGE_MESSAGE = 'Choose a new password before continuing: yours was set by someone else.'


class FleetTokenAuthentication(TokenAuthentication):

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, _ = result
        view = (getattr(request, 'parser_context', None) or {}).get('view')
        if user.must_change_password and not getattr(view, 'allowed_before_password_change', False):
            raise PermissionDenied(PASSWORD_CHANGE_MESSAGE, code='password_change_required')
        return result
