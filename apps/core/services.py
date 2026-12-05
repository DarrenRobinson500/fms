"""People and functions: the changes the People page makes, each recorded in the audit log in the same
transaction."""
from django.db import transaction

from . import audit
from .models import Function, FunctionAppAccess, FunctionCapability, User

PERSON_M2M = ('functions', 'sites', 'floors')


class PeopleError(ValueError):
    """A change to people or functions that isn't allowed. The message says why."""


def person_snapshot(user):
    data = audit.snapshot(user)
    data.update(audit.snapshot(user.staff_profile, m2m=PERSON_M2M))
    data.pop('id', None)
    data.pop('user_id', None)
    return data


def function_snapshot(fn):
    data = audit.snapshot(fn)
    data['app_access'] = sorted(fn.app_access.values_list('app', flat=True))
    data['capabilities'] = sorted(f'{a}.{r}' for a, r in fn.capabilities.values_list('app', 'resource'))
    return data


def check_person_change(actor, user, validated, actor_is_admin):
    """What only an administrator may do to people: give the Admin access level, or change their own
    functions (otherwise anyone who manages people could give themselves any function)."""
    profile = validated.get('staff_profile', {})
    if actor_is_admin:
        return
    if 'role' in profile and (user is None or profile['role'] != user.staff_profile.role):
        raise PeopleError('Only an administrator can change an access level.')
    if user is not None and user.pk == actor.pk and 'functions' in profile:
        raise PeopleError('Only an administrator can change their own functions.')
    if user is not None and user.pk == actor.pk and ({'sites', 'floors'} & set(profile)):
        raise PeopleError('Only an administrator can change where they work.')
    if user is not None and user.pk != actor.pk and user.staff_profile.role == 'admin':
        raise PeopleError('Only an administrator can change an administrator.')


def create_person(actor, serializer):
    with transaction.atomic():
        user = serializer.save()
        audit.record(actor, 'create', user, None, person_snapshot(user))
    return user


def update_person(actor, serializer):
    user = serializer.instance
    with transaction.atomic():
        before = person_snapshot(user)
        serializer.save()
        user.refresh_from_db()
        audit.record_update(actor, user, before, person_snapshot(user))
    return user


def set_password(actor, user: User, password):
    """Someone else sets a person's password (a reset): they must choose their own at next sign-in."""
    with transaction.atomic():
        user.set_password(password)
        user.must_change_password = True
        user.save(update_fields=['password', 'must_change_password'])
        audit.record(actor, 'set_password', user, None, None)


def change_own_password(user: User, password):
    with transaction.atomic():
        user.set_password(password)
        user.must_change_password = False
        user.save(update_fields=['password', 'must_change_password'])
        audit.record(user, 'change_password', user, None, None)


def _set_grants(fn, app_access, capabilities):
    if app_access is not None:
        fn.app_access.exclude(app__in=app_access).delete()
        for app in app_access:
            FunctionAppAccess.objects.get_or_create(function=fn, app=app)
    if capabilities is not None:
        pairs = [tuple(c.split('.', 1)) for c in capabilities]
        keep = set(pairs)
        for cap in fn.capabilities.all():
            if (cap.app, cap.resource) not in keep:
                cap.delete()
        for app, res in pairs:
            FunctionCapability.objects.get_or_create(function=fn, app=app, resource=res)


def save_function(actor, serializer, actor_is_admin):
    """Create or update a function. What it may do (app access and capabilities) is the Authority page:
    administrators only."""
    data = dict(serializer.validated_data)
    app_access = data.pop('app_access', None)
    capabilities = data.pop('capabilities', None)
    fn = serializer.instance
    grants_change = (app_access is not None or capabilities is not None)
    if grants_change and fn is not None:
        current = function_snapshot(fn)
        grants_change = ((app_access is not None and sorted(set(app_access)) != current['app_access'])
                         or (capabilities is not None and capabilities != current['capabilities']))
    if grants_change and not actor_is_admin:
        raise PeopleError('Only an administrator can change what a function may do.')
    with transaction.atomic():
        before = function_snapshot(fn) if fn is not None else None
        if fn is None:
            fn = Function.objects.create(**data)
        else:
            for field, value in data.items():
                setattr(fn, field, value)
            fn.save()
        _set_grants(fn, app_access, capabilities)
        after = function_snapshot(fn)
        if before is None:
            audit.record(actor, 'create', fn, None, after)
        else:
            audit.record_update(actor, fn, before, after)
    return fn
