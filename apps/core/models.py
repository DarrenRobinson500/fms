"""Users, copied from blue's core (apps.core.models there), cut to what the FMS needs.

S0 has the user and their staff profile, enough to sign in. S1 adds functions (roles), app access,
capabilities and the audit log, following blue's CoreAdmin pattern."""
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('Email is required')
        email = self.normalize_email(email).lower()
        role = extra_fields.pop('role', StaffProfile.Role.STAFF)
        first_name = extra_fields.pop('first_name', '')
        last_name = extra_fields.pop('last_name', '')
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        if user.user_type == User.UserType.STAFF:
            StaffProfile.objects.get_or_create(
                user=user, defaults={'role': role, 'first_name': first_name, 'last_name': last_name},
            )
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', StaffProfile.Role.ADMIN)
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """A person who signs in, by email. Only staff for now: requesters are staff with the Requester
    function (S1). Blue's adviser, customer and regulator types are not carried over."""

    class UserType(models.TextChoices):
        STAFF = 'staff', 'Staff'

    email = models.EmailField(unique=True)
    user_type = models.CharField(max_length=20, choices=UserType.choices, default=UserType.STAFF)
    is_active = models.BooleanField(default=True)
    # Django admin access only. Not the same as user_type 'staff' (as in blue).
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)
    # Set when an administrator sets this person's password; they choose their own at next sign-in.
    must_change_password = models.BooleanField(default=False)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        db_table = 'core_user'

    def __str__(self):
        return self.email


class StaffProfile(models.Model):
    """A staff member's name and access level. S1 adds their functions."""

    class Role(models.TextChoices):
        STAFF = 'staff', 'Staff'
        ADMIN = 'admin', 'Admin'

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='staff_profile')
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_staff_profile'

    def __str__(self):
        return f'{self.user.email} ({self.role})'

    @property
    def display_name(self):
        return f'{self.first_name} {self.last_name}'.strip() or self.user.email
