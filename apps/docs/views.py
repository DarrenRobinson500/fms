"""Documents API, rooted at /api/docs/ (docs/documents-build-plan.md, slices D-1 and D-2).

Who may do what (D6): opening the Documents app lets a person read every document and version, comment and
highlight; docs.documents lets them create documents, change their titles and edit drafts. A document's reference and
author are its author's to change, or an administrator's. Publishing is the author's
(D3); resetting the author's or an administrator's (D5).

Documents and versions
- GET  documents/?q=                     the documents, by reference; q searches reference and title
- POST documents/ {title, content?}      a new document, with an empty (or given) first draft
- GET  documents/<id>/                   a document and its versions (without their text)
- PATCH documents/<id>/ {title?, reference?, author?}   an old reference stays a link to the document
- GET  documents/authors/               who may be an author (people who may edit documents)
- POST documents/<id>/reset/ {reason}
- GET  documents/by-ref/<ref>/           a document's id from its reference, or one it had (/docs/ref/DOC-0001)
- GET  versions/<id>/                    a version with its text
- PATCH versions/<id>/ {content, base}   saves a draft; 409 with the text saved meanwhile if base differs
- POST versions/<id>/publish/
- GET  versions/<id>/download/           the text as a Markdown file

Pictures (blue's apps.library.pictures)
- POST documents/<id>/pictures/ (multipart: file, alt?)   a picture stored with the document: its key, url, size
                                         and Markdown, for the editor to put in the text; part of a version only once there
- GET  pictures/<key>/                   the picture, to anyone who may read documents; it never changes

Links to lines (blue's apps.library.line_links)
- POST versions/<id>/line-anchors/ {quote, prefix, suffix}   a link to those words (Copy link)
- GET  line-anchors/<key>/?version=<id>                      where the line is in that version, else the latest

Comments (blue's apps.documents)
- GET  comments/?version=<id>            open and resolved, with their replies; someone else's private ones never
- POST comments/ {version, body, anchor_type: document|text, quote, quote_prefix, quote_suffix, kind, private,
                  parent}
- PATCH comments/<id>/ {body}            its author's
- DELETE comments/<id>/                  its author's (with its replies)
- POST comments/<id>/resolve/
A published version's shared comments are the record: none is added, changed, resolved or deleted there. Private
comments and highlights may be added to any version."""
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import HasAppAccess, HasCapability, is_admin, user_has_capability

from . import services
from .anchors import find_in_text, plain_text
from .models import Comment, Document, LineAnchor, Picture, Version

READ = [IsAuthenticated, HasAppAccess('docs')]
WRITE = [*READ, HasCapability('docs', 'documents')]

RECORD = "This version is published: its comments are kept as a record, and can't be changed."
CONTEXT = 40          # characters kept either side of a line's words (lib/commentAnchors CONTEXT)


def _bad(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({'detail': message}, status=code)


def _person(user):
    return {'id': user.pk, 'name': services.person(user), 'colour': services.colour(user)} if user else None


def _version_summary(v):
    return {'id': v.pk, 'number': v.number, 'status': v.status, 'saved_at': v.saved_at,
            'saved_by': _person(v.saved_by), 'published_at': v.published_at, 'published_by': _person(v.published_by)}


def _version(v):
    return {**_version_summary(v), 'document': v.document_id, 'reference': v.document.reference,
            'content': v.content}


def _document(d, user, versions=True):
    out = {'id': d.pk, 'reference': d.reference, 'title': d.title, 'author': _person(d.author),
           'created_at': d.created_at, 'updated_at': d.updated_at,
           'is_author': services.is_author(d, user),
           'can_edit': user_has_capability(user, 'docs', 'documents'),
           'can_reset': services.is_author(d, user) or is_admin(user),
           'can_change_details': services.may_change_details(d, user)}
    if versions:
        out['versions'] = [_version_summary(v) for v in
                           d.versions.select_related('saved_by__staff_profile', 'published_by__staff_profile')
                           .order_by('-number')]
    return out


class DocumentListView(APIView):
    permission_classes = WRITE

    def get(self, request):
        docs = Document.objects.select_related('author__staff_profile').prefetch_related('versions')
        q = (request.query_params.get('q') or '').strip()
        if q:
            docs = docs.filter(Q(reference__icontains=q) | Q(title__icontains=q))
        out = []
        for d in docs:
            states = {v.status for v in d.versions.all()}
            out.append({**_document(d, request.user, versions=False), 'published': 'published' in states})
        return Response(out)

    def post(self, request):
        try:
            document = services.create(request.user, request.data.get('title'), request.data.get('content') or '')
        except services.DocError as exc:
            return _bad(str(exc))
        return Response(_document(document, request.user), status=status.HTTP_201_CREATED)


class DocumentDetailView(APIView):
    permission_classes = WRITE

    def get(self, request, pk):
        return Response(_document(get_object_or_404(Document, pk=pk), request.user))

    def patch(self, request, pk):
        document = get_object_or_404(Document, pk=pk)
        data = request.data
        author = data.get('author')
        if author is not None and (isinstance(author, bool) or not isinstance(author, int)):
            return _bad('author: the id of a person.')
        for field in ('title', 'reference'):
            if data.get(field) is not None and not isinstance(data.get(field), str):
                return _bad(f'{field}: text.')
        try:
            services.update(request.user, document, title=data.get('title'), reference=data.get('reference'),
                            author_id=author)
        except services.DocError as exc:
            return _bad(str(exc))
        return Response(_document(document, request.user))


class AuthorsView(APIView):
    permission_classes = WRITE

    def get(self, request):
        return Response([_person(u) for u in services.authors()])


class DocumentResetView(APIView):
    permission_classes = READ

    def post(self, request, pk):
        get_object_or_404(Document, pk=pk)
        try:
            document = services.reset(request.user, pk, request.data.get('reason'))
        except services.DocError as exc:
            return _bad(str(exc))
        return Response(_document(document, request.user))


class DocumentByRefView(APIView):
    permission_classes = READ

    def get(self, request, ref):
        document = services.by_reference(ref)
        if document is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response({'id': document.pk, 'reference': document.reference, 'title': document.title})


class VersionView(APIView):
    permission_classes = WRITE

    def get(self, request, pk):
        return Response(_version(get_object_or_404(Version.objects.select_related('document'), pk=pk)))

    def patch(self, request, pk):
        get_object_or_404(Version, pk=pk)
        if not isinstance(request.data.get('content'), str):
            return _bad('Send the text as content.')
        base = request.data.get('base')
        try:
            version = services.save(request.user, pk, request.data['content'], base if isinstance(base, str) else None)
        except services.Conflict as exc:
            return Response({'detail': str(exc), 'content': exc.version.content, 'saved_at': exc.version.saved_at,
                             'saved_by': _person(exc.version.saved_by)}, status=status.HTTP_409_CONFLICT)
        except services.DocError as exc:
            return _bad(str(exc))
        return Response(_version(version))


class PublishView(APIView):
    permission_classes = WRITE

    def post(self, request, pk):
        get_object_or_404(Version, pk=pk)
        try:
            version = services.publish(request.user, pk)
        except services.DocError as exc:
            return _bad(str(exc))
        return Response(_document(version.document, request.user))


def _day(moment):
    day = timezone.localtime(moment)
    return f'{day.day} {day:%B %Y}'


def _details_line(version):
    """The line a downloaded file starts with: the document's details as the system holds them, so a copy away
    from the system still says what it is (the text itself no longer carries a hand-typed date, draft and author)."""
    document = version.document
    if version.status == Version.Status.DRAFT:
        state = f'Draft, saved {_day(version.saved_at)}'
    elif version.status == Version.Status.PUBLISHED:
        state = f'Published {_day(version.published_at)}'
    else:
        state = f'Superseded (published {_day(version.published_at)})'
    return f'{document.reference} · v{version.number} · {state} · {services.person(document.author)}'


class DownloadView(APIView):
    permission_classes = READ

    def get(self, request, pk):
        version = get_object_or_404(Version.objects.select_related('document'), pk=pk)
        name = f'{version.document.reference} v{version.number}.md'
        text = f'{_details_line(version)}\n\n{version.content}'
        response = HttpResponse(text, content_type='text/markdown; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{name}"'
        return response


class DocumentPictureView(APIView):
    """POST (multipart, `file`): a picture for the document's text (apps.docs.pictures). Stored, and its Markdown
    returned for the editor to put in the text; it's part of a version only once there."""
    permission_classes = WRITE

    def post(self, request, pk):
        from .pictures import NotAPicture, picture_markdown, save_picture
        document = get_object_or_404(Document, pk=pk)
        upload = request.FILES.get('file')
        if upload is None:
            return _bad('No picture was sent.')
        try:
            picture = save_picture(document, upload.read(), upload.name, request.user)
        except NotAPicture as exc:
            return _bad(str(exc))
        return Response({'key': str(picture.key), 'url': picture.url, 'width': picture.width,
                         'height': picture.height, 'markdown': picture_markdown(picture, request.data.get('alt', ''))},
                        status=status.HTTP_201_CREATED)


class PictureView(APIView):
    """GET: a picture in a document's text. Everyone who may read documents may see it. It never changes, so the
    browser keeps it."""
    permission_classes = READ

    def get(self, request, key):
        picture = get_object_or_404(Picture, key=key)
        response = HttpResponse(bytes(picture.data), content_type=picture.content_type)
        response['Cache-Control'] = 'private, max-age=31536000, immutable'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


# ── Links to lines ────────────────────────────────────────────────────────────

def link_path(document, key=None):
    return f'/docs/ref/{document.reference}' + (f'#a={key}' if key else '')


def _anchor(anchor):
    return {'key': anchor.key, 'version': anchor.version_id, 'quote': anchor.quote, 'prefix': anchor.quote_prefix,
            'suffix': anchor.quote_suffix, 'first_quote': anchor.first_quote, 'first_prefix': anchor.first_prefix,
            'first_suffix': anchor.first_suffix}


class LineAnchorCreateView(APIView):
    """Copy link: the words selected in a version, as a line other documents can link to. The same words again
    are the same link. On a published version the line is kept on the draft too (where its words are), so the
    link still finds them once the draft is published."""
    permission_classes = READ

    def post(self, request, pk):
        version = get_object_or_404(Version.objects.select_related('document'), pk=pk)
        quote = (request.data.get('quote') or '').strip()
        if not quote:
            return _bad('Select the words to link to.')
        prefix, suffix = (request.data.get('prefix') or '')[-200:], (request.data.get('suffix') or '')[:200]
        with transaction.atomic():
            anchor = version.line_anchors.filter(quote=quote, quote_prefix=prefix, quote_suffix=suffix).first()
            if anchor is None:
                anchor = LineAnchor.objects.create(key=LineAnchor.new_key(), version=version, quote=quote,
                                                   quote_prefix=prefix, quote_suffix=suffix, created_by=request.user)
            later = version.document.versions.filter(number__gt=version.number)
            for v in later:
                if v.line_anchors.filter(key=anchor.key).exists():
                    continue
                text = plain_text(v.content)
                at = find_in_text(text, quote, prefix, suffix)
                if at:
                    LineAnchor.objects.create(key=anchor.key, version=v, quote=quote, created_by=request.user,
                                              quote_prefix=text[max(0, at[0] - CONTEXT):at[0]],
                                              quote_suffix=text[at[1]:at[1] + CONTEXT])
        return Response({**_anchor(anchor), 'reference': version.document.reference, 'title': version.document.title,
                         'path': link_path(version.document, anchor.key)}, status=status.HTTP_201_CREATED)


class LineAnchorDetailView(APIView):
    """Where a linked line is in the version being read; or, if that version doesn't have it (made before the
    link was), in the latest version that does."""
    permission_classes = READ

    def get(self, request, key):
        anchors = list(LineAnchor.objects.filter(key=key).select_related('version__document')
                       .order_by('-version__number'))
        wanted = request.query_params.get('version')
        if wanted and wanted.isdigit():
            anchors.sort(key=lambda a: a.version_id != int(wanted))
        if not anchors:
            return Response(status=status.HTTP_404_NOT_FOUND)
        anchor = anchors[0]
        return Response({**_anchor(anchor), 'reference': anchor.version.document.reference,
                         'document': anchor.version.document_id})


# ── Comments ──────────────────────────────────────────────────────────────────

def _reply(r):
    return {'id': r.id, 'body': r.body, 'author': _person(r.author), 'created_at': r.created_at}


def _comment(c):
    return {'id': c.id, 'version': c.version_id, 'kind': c.kind, 'private': c.private, 'body': c.body,
            'anchor_type': 'text' if c.quote else 'document',
            'quote': c.quote, 'quote_prefix': c.quote_prefix, 'quote_suffix': c.quote_suffix,
            'first_quote': c.first_quote, 'first_prefix': c.first_prefix, 'first_suffix': c.first_suffix,
            'author': _person(c.author), 'created_at': c.created_at, 'status': c.status,
            'resolved_by': _person(c.resolved_by), 'resolved_at': c.resolved_at,
            'replies': [_reply(r) for r in c.replies.all()]}


def _visible(user):
    """The comments a person may see: everyone's shared ones and their own private ones."""
    return Comment.objects.filter(Q(private=False) | Q(author=user))


def _mine_or_admin(comment, user):
    return comment.author_id == user.pk or is_admin(user)


class CommentListView(APIView):
    permission_classes = READ

    def get(self, request):
        version = request.query_params.get('version')
        if not (version or '').isdigit():
            return _bad('Name the version: ?version=<id>.')
        comments = (_visible(request.user).filter(version_id=version, parent__isnull=True)
                    .select_related('author__staff_profile', 'resolved_by__staff_profile')
                    .prefetch_related('replies__author__staff_profile'))
        return Response([_comment(c) for c in comments])

    def post(self, request):
        data = request.data
        parent = None
        if data.get('parent'):
            parent = _visible(request.user).filter(pk=data['parent'], parent__isnull=True).first()
            if parent is None:
                return _bad('Comment not found.')
            if parent.kind == Comment.Kind.HIGHLIGHT:
                return _bad('A highlight has no replies.')
            if parent.status == Comment.Status.RESOLVED:
                return _bad('This comment has been resolved.')
            version = parent.version
        else:
            version = Version.objects.filter(pk=data.get('version') or 0).first() if str(
                data.get('version') or '').isdigit() else None
            if version is None:
                return _bad('Version not found.')
        kind = Comment.Kind.HIGHLIGHT if data.get('kind') == 'highlight' and parent is None else Comment.Kind.COMMENT
        private = parent.private if parent else (kind == Comment.Kind.HIGHLIGHT or data.get('private') in (True, 'true'))
        body = (data.get('body') or '').strip()
        quote = '' if parent else (data.get('quote') or '')
        if kind == Comment.Kind.HIGHLIGHT:
            body = ''
            if not quote.strip():
                return _bad('Select the words to highlight.')
        elif not body:
            return _bad('Write a comment.')
        if data.get('anchor_type') == 'text' and not parent and not quote.strip():
            return _bad('Select the words the comment is on.')
        if version.is_record and not private:
            return _bad(RECORD)
        comment = Comment.objects.create(
            version=version, parent=parent, kind=kind, private=private, body=body, author=request.user,
            quote=quote, quote_prefix=('' if parent else data.get('quote_prefix') or '')[-200:],
            quote_suffix=('' if parent else data.get('quote_suffix') or '')[:200])
        return Response(_reply(comment) if parent else _comment(comment), status=status.HTTP_201_CREATED)


class CommentDetailView(APIView):
    permission_classes = READ

    def _get(self, request, pk):
        return get_object_or_404(_visible(request.user).select_related('version'), pk=pk)

    def patch(self, request, pk):
        comment = self._get(request, pk)
        if not _mine_or_admin(comment, request.user):
            return _bad('Only its author changes a comment.', status.HTTP_403_FORBIDDEN)
        if comment.version.is_record and not comment.private:
            return _bad(RECORD)
        body = (request.data.get('body') or '').strip()
        if comment.kind == Comment.Kind.COMMENT and not body:
            return _bad('Write a comment.')
        comment.body = body
        comment.save(update_fields=['body', 'updated_at'])
        return Response(_comment(comment) if comment.parent_id is None else _reply(comment))

    def delete(self, request, pk):
        comment = self._get(request, pk)
        if not _mine_or_admin(comment, request.user):
            return _bad('Only its author deletes a comment.', status.HTTP_403_FORBIDDEN)
        if comment.version.is_record and not comment.private:
            return _bad(RECORD)
        comment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class CommentResolveView(APIView):
    permission_classes = READ

    def post(self, request, pk):
        comment = get_object_or_404(_visible(request.user).select_related('version'), pk=pk, parent__isnull=True)
        if comment.kind == Comment.Kind.HIGHLIGHT:
            return _bad('A highlight is removed, not resolved.')
        if comment.version.is_record and not comment.private:
            return _bad(RECORD)
        if comment.status == Comment.Status.RESOLVED:
            return _bad('Already resolved.')
        comment.status, comment.resolved_by, comment.resolved_at = Comment.Status.RESOLVED, request.user, timezone.now()
        comment.save(update_fields=['status', 'resolved_by', 'resolved_at'])
        return Response(_comment(comment))
