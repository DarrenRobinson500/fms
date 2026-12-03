from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import StaffProfile, User


class StaffProfileInline(admin.StackedInline):
    model = StaffProfile
    can_delete = False


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ['email']
    list_display = ['email', 'user_type', 'is_active', 'is_staff', 'date_joined']
    search_fields = ['email']
    inlines = [StaffProfileInline]
    fieldsets = (
        (None, {'fields': ('email', 'password', 'user_type')}),
        ('Access', {'fields': ('is_active', 'is_staff', 'is_superuser', 'must_change_password')}),
    )
    add_fieldsets = (
        (None, {'classes': ('wide',), 'fields': ('email', 'password1', 'password2')}),
    )
