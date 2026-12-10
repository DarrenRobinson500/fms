"""What can be done to a document, as plain functions (CONVENTIONS: services). Each change runs in one
transaction with its audit record (D7). Refusals are DocError, with a message a person can read.

- create: a new document, its reference (DOC-0001) and an empty first draft.
- update: its title (anyone who edits documents), reference and author (its author or an administrator). An old
  reference is kept as an alias, so links made with it still open the document.
- save: a draft's new text. It names the text it started from (base): if someone else saved since, nothing is
  saved and their text is returned, for the editor to merge with its own and save again (Conflict).
- publish: the author makes the draft the published version; a new draft follows, equal to it.
- reset: the author (or an administrator) keeps the latest text, as v1 and a draft, and loses everything else
  (D5)."""
import re
import secrets

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.core import audit
from apps.core.permissions import is_admin, user_has_capability

from .anchors import follow, follow_edit
from .models import Comment, Document, LineAnchor, ReferenceAlias, Save, Version

EMPTIED = 'The text would be emptied. If that is what you want, delete the words by hand and save again.'

# D8: each person's colour, from their user id: their comments' words and (D-3) their tracked changes.
COLOURS = ['#2563eb', '#db2777', '#0d9488', '#9333ea', '#ea580c', '#0891b2',
           '#65a30d', '#c026d3', '#b45309', '#4f46e5', '#be123c', '#047857']


class DocError(ValueError):
    """A refusal, in words a person can read."""


class Conflict(Exception):
    """Someone else saved the draft since the editor loaded it."""

    def __init__(self, version):
        super().__init__('Someone else saved this draft meanwhile.')
        self.version = version


def colour(user):
    return COLOURS[user.pk % len(COLOURS)] if user and user.pk else ''


def person(user):
    """How a person is named on a document: their name, else their email."""
    profile = getattr(user, 'staff_profile', None)
    return (profile.display_name if profile else '') or user.email


def is_author(document, user):
    return document.author_id == getattr(user, 'pk', None)


def draft(document):
    return document.versions.filter(status=Version.Status.DRAFT).first()


def published(document):
    return document.versions.filter(status=Version.Status.PUBLISHED).first()


def create(user, title, content=''):
    title = (title or '').strip()
    if not title:
        raise DocError('Give the document a title.')
    with transaction.atomic():
        document = Document.objects.create(reference=f'NEW-{secrets.token_hex(6)}', title=title, author=user)
        document.reference = f'DOC-{document.pk:04d}'
        document.save(update_fields=['reference'])
        version = Version.objects.create(document=document, number=1, content=content or '', saved_by=user)
        if content:
            Save.objects.create(version=version, by=user, content=content)
        audit.record(user, 'create', document, None, audit.snapshot(document))
    return document


REFERENCE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,19}')
GIVEN = re.compile(r'DOC-\d+', re.IGNORECASE)


def by_reference(ref):
    """The document with this reference, or that had it once (a link made before it was changed)."""
    ref = (ref or '').strip()
    document = Document.objects.filter(reference__iexact=ref).first()
    if document is None:
        alias = ReferenceAlias.objects.filter(reference__iexact=ref).select_related('document').first()
        document = alias.document if alias else None
    return document


def may_change_details(document, user):
    """The reference and the author are the author's to change, or an administrator's."""
    return is_author(document, user) or is_admin(user)


def may_author(user):
    """An author edits and publishes drafts, so needs docs.documents."""
    return bool(user and user.is_active and user_has_capability(user, 'docs', 'documents'))


def authors():
    """Everyone who could be a document's author."""
    users = get_user_model().objects.filter(is_active=True).select_related('staff_profile')
    return sorted((u for u in users if may_author(u)), key=lambda u: person(u).lower())


def update(user, document, *, title=None, reference=None, author_id=None):
    """Changes a document's title, reference or author; only what is given. Refuses with DocError."""
    changes = {}
    if title is not None:
        title = title.strip()
        if not title:
            raise DocError('Give the document a title.')
        changes['title'] = title
    if reference is not None and reference.strip() != document.reference:
        reference = reference.strip()
        if not may_change_details(document, user):
            raise DocError("Only the document's author or an administrator changes its reference.")
        if not REFERENCE.fullmatch(reference):
            raise DocError('A reference is up to 20 letters, digits, dots, dashes and underscores, '
                           'starting with a letter or digit.')
        if GIVEN.fullmatch(reference) and reference.upper() != f'DOC-{document.pk:04d}':
            raise DocError('References DOC- and a number are given to new documents: choose another.')
        other = by_reference(reference)
        if other is not None and other.pk != document.pk:
            raise DocError(f'{reference} is already the reference of {other.reference} {other.title}.')
        changes['reference'] = reference
    if author_id is not None and author_id != document.author_id:
        if not may_change_details(document, user):
            raise DocError("Only the document's author or an administrator changes its author.")
        author = get_user_model().objects.filter(pk=author_id).first()
        if not may_author(author):
            raise DocError('The author must be someone who may edit documents.')
        changes['author'] = author
    if not changes:
        return document
    with transaction.atomic():
        before = audit.snapshot(document)
        if 'reference' in changes:
            ReferenceAlias.objects.filter(document=document, reference__iexact=changes['reference']).delete()
            ReferenceAlias.objects.get_or_create(reference=document.reference, defaults={'document': document})
        for field, value in changes.items():
            setattr(document, field, value)
        document.save(update_fields=[*changes, 'updated_at'])
        audit.record_update(user, document, before, audit.snapshot(document))
    return document


def save(user, version_id, content, base):
    """Saves a draft's text. base: the text the editor started from (None: don't check). Raises Conflict when
    someone else has saved since, DocError when it can't be saved."""
    content = content or ''
    with transaction.atomic():
        version = Version.objects.select_for_update().get(pk=version_id)
        if version.status != Version.Status.DRAFT:
            raise DocError('Only the draft is edited: this version has been published.')
        if base is not None and base != version.content:
            raise Conflict(version)
        if content == version.content:
            return version
        if not content.strip() and version.content.strip():
            raise DocError(EMPTIED)
        before = version.content
        version.content, version.saved_by = content, user
        version.save(update_fields=['content', 'saved_by', 'saved_at'])
        Save.objects.create(version=version, by=user, content=content)
        follow_edit(version, before, content)
        Document.objects.filter(pk=version.document_id).update(updated_at=timezone.now())
    return version


def publish(user, version_id):
    """The draft becomes the published version (the one before it is superseded), and a new draft follows,
    equal to it, taking on the lines other documents link to."""
    with transaction.atomic():
        version = Version.objects.select_for_update().select_related('document').get(pk=version_id)
        document = version.document
        if not is_author(document, user):
            raise DocError(f"Only the document's author, {person(document.author)}, publishes it.")
        if version.status != Version.Status.DRAFT:
            raise DocError('This version has already been published.')
        if not version.content.strip():
            raise DocError('There is nothing to publish: the draft is empty.')
        document.versions.filter(status=Version.Status.PUBLISHED).update(status=Version.Status.SUPERSEDED)
        version.status, version.published_by, version.published_at = Version.Status.PUBLISHED, user, timezone.now()
        version.save(update_fields=['status', 'published_by', 'published_at'])
        new = Version.objects.create(document=document, number=version.number + 1, content=version.content,
                                     saved_by=user)
        carry_over(version, new)
        Document.objects.filter(pk=document.pk).update(updated_at=timezone.now())
        audit.record(user, 'publish', document, {'version': version.number, 'status': 'draft'},
                     {'version': version.number, 'status': 'published', 'new_draft': new.number})
    return version


def carry_over(old, new):
    """The lines linked to in `old`, moved onto `new`'s text, each under the same key."""
    anchors = list(old.line_anchors.all())
    if not anchors:
        return
    follow(anchors, old.content, new.content)
    for a in anchors:
        a.pk, a.version = None, new
    LineAnchor.objects.bulk_create(anchors)


def reset(user, document_id, reason):
    """Keeps the latest text, as v1 and a draft, and loses every other version, published ones included, every
    save and every comment (D5). The lines other documents link to stay, on the text kept. Its author or an
    administrator; a reason is required, and the audit log says how much was removed."""
    reason = (reason or '').strip()
    if not reason:
        raise DocError('Say why the document is being reset.')
    with transaction.atomic():
        document = Document.objects.select_for_update().get(pk=document_id)
        if not (is_author(document, user) or is_admin(user)):
            raise DocError("Only the document's author or an administrator resets it.")
        latest = document.versions.order_by('-number').first()
        others = document.versions.exclude(pk=latest.pk)
        removed = {
            'versions': others.count(),
            'published': document.versions.exclude(status=Version.Status.DRAFT).count(),
            'comments': Comment.objects.filter(version__document=document, parent__isnull=True).count(),
            'saves': Save.objects.filter(version__document=document).count(),
        }
        others.delete()
        latest.comments.all().delete()
        latest.saves.all().delete()
        latest.number, latest.status = 1, Version.Status.DRAFT
        latest.published_by, latest.published_at = None, None
        latest.save(update_fields=['number', 'status', 'published_by', 'published_at'])
        document.save(update_fields=['updated_at'])
        audit.record(user, 'reset', document, removed, {'kept': 'the latest text, as v1, a draft'}, reason=reason)
    return document
