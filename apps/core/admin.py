"""Django admin: for looking only. Every change goes through the API, so it is written to the audit log
(build spec rule 8); an edit here would not be. In an emergency use manage.py (changepassword, shell)."""
from django.contrib import admin

from .models import AuditLog, Function, FunctionAppAccess, FunctionCapability, StaffProfile, User


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class StaffProfileInline(ReadOnlyInline):
    model = StaffProfile
    fields = ['first_name', 'last_name', 'role', 'functions']


@admin.register(User)
class UserAdmin(ReadOnlyAdmin):
    list_display = ['email', 'is_active', 'is_superuser', 'must_change_password', 'date_joined', 'last_login']
    search_fields = ['email']
    exclude = ['password', 'groups', 'user_permissions']
    inlines = [StaffProfileInline]


class AppAccessInline(ReadOnlyInline):
    model = FunctionAppAccess


class CapabilityInline(ReadOnlyInline):
    model = FunctionCapability


@admin.register(Function)
class FunctionAdmin(ReadOnlyAdmin):
    list_display = ['code', 'name', 'is_active', 'parent']
    inlines = [AppAccessInline, CapabilityInline]


@admin.register(AuditLog)
class AuditLogAdmin(ReadOnlyAdmin):
    list_display = ['at', 'user', 'action', 'object_type', 'object_id', 'object_repr']
    list_filter = ['action', 'object_type']
    search_fields = ['object_repr', 'object_id']
