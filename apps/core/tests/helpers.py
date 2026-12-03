from rest_framework.authtoken.models import Token

from apps.core.models import User


def make_user(*, email=None, password='pass1234!x', admin=False, **extra):
    """A staff user and their token key. From S1 this also takes the functions the user holds."""
    email = email or f'user-{User.objects.count()}@test.com'
    if admin:
        user = User.objects.create_superuser(email=email, password=password, **extra)
    else:
        user = User.objects.create_user(email=email, password=password, **extra)
    token, _ = Token.objects.get_or_create(user=user)
    return user, token.key
