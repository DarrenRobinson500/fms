"""Documents (docs/documents-build-plan.md): a cut-down version of blue's Library documents.

A document has a title, a reference (DOC-0001 when made; the author or an administrator may change it, and the
old one is kept as a ReferenceAlias so links made with it still open) and an author (D2). Its text
is a sequence of versions: at most one draft, which is edited, and the published ones before it. Publishing
the draft makes it the published version (the one before is superseded) and starts a new draft from it.

Each save of a draft is kept (Save), who made it and the text, so later slices can credit each word to whoever
wrote it (tracked changes, D-3).

Comments are on a version: on the whole document, or on words in it (quote, and the words either side, which
the editor finds again however the text changes, and which follow the words as they're reworded:
apps.docs.anchors). A highlight is a comment with no text that only its author sees, as a private comment is.
A line another document links to (LineAnchor) is kept the same way."""
import secrets
import string
import uuid

from django.conf import settings
from django.db import models


class Document(models.Model):
    reference = models.CharField(max_length=20, unique=True)
    title = models.CharField(max_length=200)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'docs_document'
        ordering = ['reference']

    def __str__(self):
        return f'{self.reference} {self.title}'


class ReferenceAlias(models.Model):
    """A reference the document had before: links made with it (/docs/ref/OLD-REF) still open the document."""
    reference = models.CharField(max_length=20, unique=True)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='aliases')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'docs_reference_alias'
        ordering = ['reference']

    def __str__(self):
        return f'{self.reference} → {self.document.reference}'


class Version(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PUBLISHED = 'published', 'Published'
        SUPERSEDED = 'superseded', 'Superseded'

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='versions')
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    content = models.TextField(blank=True)
    saved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='+')
    saved_at = models.DateTimeField(auto_now=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='+')
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'docs_version'
        ordering = ['document', 'number']
        constraints = [
            models.UniqueConstraint(fields=['document', 'number'], name='docs_version_number_unique'),
            models.UniqueConstraint(fields=['document'], condition=models.Q(status='draft'),
                                    name='docs_version_one_draft'),
            models.UniqueConstraint(fields=['document'], condition=models.Q(status='published'),
                                    name='docs_version_one_published'),
        ]

    def __str__(self):
        return f'{self.document.reference} v{self.number} ({self.status})'

    @property
    def is_record(self):
        """Published or superseded: its text never changes, and its shared comments are the record."""
        return self.status != self.Status.DRAFT


class Save(models.Model):
    """One save of a draft's text: who saved it, when, and what it then read."""
    version = models.ForeignKey(Version, on_delete=models.CASCADE, related_name='saves')
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    at = models.DateTimeField(auto_now_add=True)
    content = models.TextField(blank=True)

    class Meta:
        db_table = 'docs_save'
        ordering = ['version', 'at', 'pk']


class AnchoredWords(models.Model):
    """Words in a version's text: the words (quote), and the words either side, so they're found again however
    the text around them changes. Once reworded, the words first chosen are kept (first_*), so a reader can be
    told the wording changed (apps.docs.anchors.follow)."""
    quote = models.TextField(blank=True)
    quote_prefix = models.CharField(max_length=200, blank=True)
    quote_suffix = models.CharField(max_length=200, blank=True)
    first_quote = models.TextField(blank=True)
    first_prefix = models.CharField(max_length=200, blank=True)
    first_suffix = models.CharField(max_length=200, blank=True)

    class Meta:
        abstract = True


class LineAnchor(AnchoredWords):
    """A line another document links to: [step 4](/docs/ref/DOC-0002#a=k7f3q2mx). The link names the document
    by its reference and the line by `key`; each version of the document keeps its own copy of the line's words,
    and a new version takes on the one before's (carry_over), so a link follows the line from draft to
    published."""
    key = models.CharField(max_length=16, db_index=True)
    version = models.ForeignKey(Version, on_delete=models.CASCADE, related_name='line_anchors')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'docs_line_anchor'
        constraints = [models.UniqueConstraint(fields=['version', 'key'], name='docs_line_anchor_unique')]

    def __str__(self):
        return f'{self.key} on {self.version}: {self.quote[:40]}'

    @classmethod
    def new_key(cls):
        alphabet = string.ascii_lowercase + string.digits
        while True:
            key = ''.join(secrets.choice(alphabet) for _ in range(8))
            if not cls.objects.filter(key=key).exists():
                return key


class Comment(AnchoredWords):
    class Kind(models.TextChoices):
        COMMENT = 'comment', 'Comment'
        HIGHLIGHT = 'highlight', 'Highlight'      # words marked, no text: always private

    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        RESOLVED = 'resolved', 'Resolved'

    version = models.ForeignKey(Version, on_delete=models.CASCADE, related_name='comments')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='replies')
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.COMMENT)
    # Only its author ever sees a private comment, or a highlight: no one else is given it.
    private = models.BooleanField(default=False)
    body = models.TextField(blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'docs_comment'
        ordering = ['version', 'created_at', 'pk']

    def __str__(self):
        return f'{self.get_kind_display()} by {self.author} on {self.version}'


class Picture(models.Model):
    """A picture in a document's text (apps.docs.pictures, from blue's LibraryPicture). The text holds it as
    Markdown, ![what it shows](/api/docs/pictures/<key>/), so a picture is part of a version like its words:
    adding, replacing or removing one is a change to the text. A picture never changes once stored (a different
    picture is a new one), so every version keeps showing the pictures it was published with. The picture itself
    is in the row, not a stored file, so it goes wherever the database goes (backups, the standby server)."""
    key = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='pictures')
    data = models.BinaryField()
    content_type = models.CharField(max_length=50)
    name = models.CharField(max_length=255, blank=True, help_text='The file it came from.')
    sha256 = models.CharField(max_length=64, db_index=True)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'docs_picture'
        ordering = ['pk']

    def __str__(self):
        return f'{self.document.reference}: {self.name or self.key}'

    @property
    def url(self):
        return f'/api/docs/pictures/{self.key}/'
