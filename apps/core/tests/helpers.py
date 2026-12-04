from rest_framework.authtoken.models import Token

from apps.core.management.commands.seed_core import seed_functions
from apps.core.models import Function, User


def make_user(*, email=None, password='pass1234!x', admin=False, functions=(), **extra):
    """A staff user holding the given function codes (seeded with seed_core's functions), and their token.
    admin=True makes a superuser with the Admin access level."""
    email = email or f'user-{User.objects.count()}@test.com'
    if admin:
        user = User.objects.create_superuser(email=email, password=password, **extra)
    else:
        user = User.objects.create_user(email=email, password=password, **extra)
    if functions:
        seed_functions()
        user.staff_profile.functions.set(Function.objects.filter(code__in=functions))
    token, _ = Token.objects.get_or_create(user=user)
    return user, token.key


class ApiMixin:
    """For APITestCase: sign in as a user, and send JSON."""

    def as_user(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def post(self, url, body):
        return self.client.post(url, body, format='json')

    def patch(self, url, body):
        return self.client.patch(url, body, format='json')
