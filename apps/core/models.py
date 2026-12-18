"""Users, functions and the audit log, copied from blue's core (apps.core.models there) and cut to what
the FMS needs.

A person's functions (roles: Fleet operator, Site admin...) decide what they may do: each function opens
some apps (FunctionAppAccess) and may hold write grants on resources inside them (FunctionCapability,
listed in RESOURCE_REGISTRY). apps.core.permissions turns these into DRF permissions."""
from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.serializers.json import DjangoJSONEncoder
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


class Function(models.Model):
    """A role people hold (FMS spec 13.1): Requester, Fleet operator, Infection control, Site admin,
    Maintenance, or any the site adds. A tree, as in blue, so a site can group them. An inactive function
    grants nothing."""
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=50, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_function'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.code})'


class User(AbstractBaseUser, PermissionsMixin):
    """A person who signs in, by email. Only staff for now: requesters are staff with the Requester
    function. Blue's adviser, customer and regulator types are not carried over. People are deactivated,
    never deleted, so the audit log keeps who did what (core_audit_log protects them)."""

    class UserType(models.TextChoices):
        STAFF = 'staff', 'Staff'

    email = models.EmailField(unique=True)
    user_type = models.CharField(max_length=20, choices=UserType.choices, default=UserType.STAFF)
    is_active = models.BooleanField(default=True)
    # Django admin access only. Not the same as user_type 'staff' (as in blue).
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)
    # Set when someone else sets this person's password; until they choose their own, the API refuses
    # them everything else (core.authentication).
    must_change_password = models.BooleanField(default=False)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        db_table = 'core_user'

    def __str__(self):
        return self.email


class StaffProfile(models.Model):
    """A staff member's name, access level and functions. The Admin access level may change what
    functions are allowed to do (the Authority page); functions decide everything else."""

    class Role(models.TextChoices):
        STAFF = 'staff', 'Staff'
        ADMIN = 'admin', 'Admin'

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='staff_profile')
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)
    functions = models.ManyToManyField(Function, blank=True, related_name='staff_profiles')
    # Where they work (apps.site.scope): whole sites, and single floors. Neither set means everywhere.
    sites = models.ManyToManyField('site.Site', blank=True, related_name='+')
    floors = models.ManyToManyField('site.Floor', blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_staff_profile'

    def __str__(self):
        return f'{self.user.email} ({self.role})'

    @property
    def display_name(self):
        return f'{self.first_name} {self.last_name}'.strip() or self.user.email


# The FMS's apps, one per front end. A function may open any of them (FunctionAppAccess). Apps are added
# here as their screens are built (Infection control with UV, Maintenance with robot health).
APPS = [
    ('operator', 'Operator'),
    ('site', 'Site setup'),
    ('people', 'People'),
    ('docs', 'Documents'),
]

# What can be granted inside each app, as in blue: app access lets a function read the app's pages; a
# capability lets it change one kind of record. Slices add their own (missions in S5, fleet stop in S7).
RESOURCE_REGISTRY = {
    'operator': [
        ('robot_status', 'Putting robots into and out of maintenance'),
        ('missions', 'Asking for missions, and cancelling your own'),
        ('mission_control', "Cancelling anyone's missions and changing their priority"),
        ('traffic', "Releasing an offline robot's reservations"),
        ('fleet_stop', 'Stopping the fleet'),
        ('fleet_resume', 'Resuming robots after a fleet stop'),
        ('robot_camera', "Seeing what a robot's camera sees (DOC-0014)"),
    ],
    'site': [
        ('sites', 'Sites, floors and stations'),
        ('robot_models', 'Robot models and what they can traverse'),
        ('maps', 'Map drafts: grid, route graph and zones'),
        ('map_publish', 'Publishing and rolling back maps'),
        ('robots', 'Robots: registering them and their details'),
        ('simulations', 'Simulator runs: starting and stopping them (FMS-DEV-05)'),
    ],
    'people': [
        ('users', 'Users and their functions'),
    ],
    'docs': [
        ('documents', 'Documents: creating them, renaming them and editing drafts'),
    ],
}


class FunctionAppAccess(models.Model):
    """A function may open an app (read its pages)."""
    function = models.ForeignKey(Function, on_delete=models.CASCADE, related_name='app_access')
    app = models.CharField(max_length=50, choices=APPS)

    class Meta:
        db_table = 'core_function_app_access'
        constraints = [models.UniqueConstraint(fields=['function', 'app'], name='core_function_app_unique')]

    def __str__(self):
        return f'{self.function.code} -> {self.app}'


class FunctionCapability(models.Model):
    """A function's grant to change one kind of record inside an app (RESOURCE_REGISTRY)."""
    function = models.ForeignKey(Function, on_delete=models.CASCADE, related_name='capabilities')
    app = models.CharField(max_length=50, choices=APPS)
    resource = models.CharField(max_length=50)

    class Meta:
        db_table = 'core_function_capability'
        constraints = [models.UniqueConstraint(fields=['function', 'app', 'resource'],
                                               name='core_function_capability_unique')]

    def __str__(self):
        return f'{self.function.code} -> {self.app}.{self.resource}'


class AuditLogChange(Exception):
    """Raised on any attempt to change or remove an audit log row."""


class AuditLogQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AuditLogChange('The audit log is append-only.')

    def delete(self):
        raise AuditLogChange('The audit log is append-only.')


class AuditLog(models.Model):
    """Who changed what, when, from what to what, and why (FMS-AUD-01). Append-only: the model refuses
    changes and deletions, and a database trigger (migration 0003) refuses them from anywhere else too.
    Written by apps.core.audit.record, in the same transaction as the change it records."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                             related_name='+')
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=50)
    object_type = models.CharField(max_length=100, help_text='app_label.model, as site.station.')
    object_id = models.CharField(max_length=64)
    object_repr = models.CharField(max_length=255, blank=True)
    before = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    after = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    reason = models.TextField(blank=True)

    objects = AuditLogQuerySet.as_manager()

    class Meta:
        db_table = 'core_audit_log'
        ordering = ['-at', '-id']
        indexes = [models.Index(fields=['object_type', 'object_id'], name='core_audit_object_idx')]

    def __str__(self):
        return f'{self.at:%Y-%m-%d %H:%M} {self.action} {self.object_type}#{self.object_id}'

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise AuditLogChange('The audit log is append-only.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AuditLogChange('The audit log is append-only.')
