"""Writing the audit log (core_audit_log, FMS-AUD-01).

Every change a person makes through the API is recorded by calling record() inside the same transaction
as the change, so a change and its record are saved together or not at all:

    with transaction.atomic():
        before = snapshot(station)
        ... change station ...
        record(request.user, 'update', station, before, snapshot(station))
"""
from django.db.models import FileField, Model

from .models import AuditLog

# Never written to the log.
SECRET_FIELDS = {'password'}


def snapshot(obj, *, m2m=()):
    """The record's own fields as a dict (foreign keys as their ids), plus the named many-to-many fields
    as sorted id lists. A file is recorded by its stored name. Timestamps that change on every save are left out, so before and after show only
    what the person changed."""
    data = {}
    for field in obj._meta.concrete_fields:
        if field.name in SECRET_FIELDS or field.name in ('created_at', 'updated_at', 'last_login'):
            continue
        value = getattr(obj, field.attname)
        data[field.attname] = (value.name or '') if isinstance(field, FileField) else value
    for name in m2m:
        data[name] = sorted(getattr(obj, name).values_list('pk', flat=True))
    return data


def changes(before, after):
    """Only the fields that differ, as (before, after) dicts. Used so an update records what changed."""
    keys = [k for k in after if before.get(k) != after.get(k)]
    return {k: before.get(k) for k in keys}, {k: after.get(k) for k in keys}


def record(user, action, obj: Model, before=None, after=None, reason=''):
    """Append one row: who (None for the system), the action ('create', 'update', 'set_password'...),
    the record, and its fields before and after."""
    return AuditLog.objects.create(
        user=user if getattr(user, 'is_authenticated', False) else None,
        action=action,
        object_type=obj._meta.label_lower,
        object_id=str(obj.pk),
        object_repr=str(obj)[:255],
        before=before,
        after=after,
        reason=reason,
    )


def record_update(user, obj, before, after, reason=''):
    """Record an update with only the changed fields; nothing is written if nothing changed."""
    old, new = changes(before, after)
    if not new:
        return None
    return record(user, 'update', obj, old, new, reason)
