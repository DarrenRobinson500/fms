"""Read-only in the Django admin; changes go through the API so they are audited (see apps.core.admin)."""
from django.contrib import admin

from apps.core.admin import ReadOnlyAdmin

from .models import Comment, Document, Version


@admin.register(Document)
class DocumentAdmin(ReadOnlyAdmin):
    list_display = ['reference', 'title', 'author', 'updated_at']
    search_fields = ['reference', 'title']


@admin.register(Version)
class VersionAdmin(ReadOnlyAdmin):
    list_display = ['document', 'number', 'status', 'saved_at']
    list_filter = ['status']


@admin.register(Comment)
class CommentAdmin(ReadOnlyAdmin):
    list_display = ['version', 'kind', 'author', 'status', 'created_at']
