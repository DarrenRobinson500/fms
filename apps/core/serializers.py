from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from apps.site.models import Floor, Site

from .models import APPS, RESOURCE_REGISTRY, AuditLog, Function, StaffProfile, User
from .permissions import is_admin, user_apps, user_capabilities


class LoginSerializer(serializers.Serializer):
    """Email and password, checked as blue checks them: the email is matched without regard to case."""
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate(self, data):
        user_obj = User.objects.filter(email__iexact=data['email'].strip()).first()
        user = authenticate(username=user_obj.email, password=data['password']) if user_obj else None
        if not user:
            # Also what an inactive account gets: Django's backend refuses it without saying why.
            raise serializers.ValidationError('Invalid credentials.')
        data['user'] = user
        return data


def _profile(user):
    try:
        return user.staff_profile
    except StaffProfile.DoesNotExist:
        return None


class FunctionBriefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Function
        fields = ['id', 'code', 'name']


class UserSerializer(serializers.ModelSerializer):
    """Who is signed in, as the front ends show it: name, functions, and what they may open and change,
    so each app can show only what the person can use (the server still checks every request)."""
    first_name = serializers.SerializerMethodField()
    last_name = serializers.SerializerMethodField()
    display_name = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()
    is_admin = serializers.SerializerMethodField()
    functions = serializers.SerializerMethodField()
    apps = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'email', 'user_type', 'first_name', 'last_name', 'display_name', 'role', 'is_admin',
                  'must_change_password', 'functions', 'apps', 'capabilities']

    def get_first_name(self, user):
        p = _profile(user)
        return p.first_name if p else ''

    def get_last_name(self, user):
        p = _profile(user)
        return p.last_name if p else ''

    def get_display_name(self, user):
        p = _profile(user)
        return p.display_name if p else user.email

    def get_role(self, user):
        p = _profile(user)
        return p.role if p else None

    def get_is_admin(self, user):
        return is_admin(user)

    def get_functions(self, user):
        p = _profile(user)
        return FunctionBriefSerializer(p.functions.filter(is_active=True), many=True).data if p else []

    def get_apps(self, user):
        return sorted(user_apps(user))

    def get_capabilities(self, user):
        return sorted(f'{app}.{res}' for app, res in user_capabilities(user))


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(required=False, allow_blank=True, write_only=True)
    new_password = serializers.CharField(write_only=True)

    def validate(self, data):
        user = self.context['user']
        # Not asked for while a password must be changed: they've just signed in with the one they were given.
        if not user.must_change_password and not user.check_password(data.get('current_password') or ''):
            raise serializers.ValidationError({'current_password': ['Your current password is not right.']})
        if user.check_password(data['new_password']):
            raise serializers.ValidationError({'new_password': ['Choose a password different from your current one.']})
        validate_password(data['new_password'], user)
        return data


# ── People (users and functions) ─────────────────────────────────────────────

class PersonSerializer(serializers.ModelSerializer):
    """A user as the People page lists and edits them. `password` is only taken on create (and then must be
    changed at first sign-in); `functions` is the list of function ids they hold."""
    first_name = serializers.CharField(source='staff_profile.first_name', required=False, allow_blank=True)
    last_name = serializers.CharField(source='staff_profile.last_name', required=False, allow_blank=True)
    role = serializers.ChoiceField(source='staff_profile.role', choices=StaffProfile.Role.choices, required=False)
    functions = serializers.PrimaryKeyRelatedField(source='staff_profile.functions', many=True, required=False,
                                                   queryset=Function.objects.all())
    # Where they work (apps.site.scope): whole sites and single floors; neither means everywhere.
    sites = serializers.PrimaryKeyRelatedField(source='staff_profile.sites', many=True, required=False,
                                               queryset=Site.objects.all())
    floors = serializers.PrimaryKeyRelatedField(source='staff_profile.floors', many=True, required=False,
                                                queryset=Floor.objects.all())
    password = serializers.CharField(write_only=True, required=False)

    class Meta:
        model = User
        fields = ['id', 'email', 'is_active', 'first_name', 'last_name', 'role', 'functions', 'sites', 'floors',
                  'password',
                  'must_change_password', 'date_joined', 'last_login']
        read_only_fields = ['must_change_password', 'date_joined', 'last_login']

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exclude(pk=getattr(self.instance, 'pk', None)).exists():
            raise serializers.ValidationError('Someone already has this email.')
        return value

    def validate(self, data):
        if self.instance is None and not data.get('password'):
            raise serializers.ValidationError({'password': ['A first password is needed.']})
        if self.instance is not None and 'password' in data:
            raise serializers.ValidationError({'password': ['Set a password with the password action.']})
        if data.get('password'):
            validate_password(data['password'])
        return data

    def create(self, validated):
        profile = validated.pop('staff_profile', {})
        functions = profile.pop('functions', [])
        sites, floors = profile.pop('sites', []), profile.pop('floors', [])
        user = User.objects.create_user(email=validated['email'], password=validated['password'],
                                        is_active=validated.get('is_active', True), **profile)
        user.must_change_password = True
        user.save(update_fields=['must_change_password'])
        user.staff_profile.functions.set(functions)
        user.staff_profile.sites.set(sites)
        user.staff_profile.floors.set(floors)
        return user

    def update(self, user, validated):
        profile_data = validated.pop('staff_profile', {})
        functions = profile_data.pop('functions', None)
        scope = {k: profile_data.pop(k) for k in ('sites', 'floors') if k in profile_data}
        for field, value in validated.items():
            setattr(user, field, value)
        user.save()
        profile = user.staff_profile
        for field, value in profile_data.items():
            setattr(profile, field, value)
        profile.save()
        if functions is not None:
            profile.functions.set(functions)
        for field, value in scope.items():
            getattr(profile, field).set(value)
        return user


class FunctionSerializer(serializers.ModelSerializer):
    """A function with what it may do: `app_access` (app keys) and `capabilities` ('app.resource')."""
    # Written as lists; read back in to_representation (the model holds them as related rows).
    app_access = serializers.ListField(child=serializers.ChoiceField(choices=[k for k, _ in APPS]), required=False,
                                       write_only=True)
    capabilities = serializers.ListField(child=serializers.CharField(), required=False, write_only=True)
    holders = serializers.SerializerMethodField()

    class Meta:
        model = Function
        fields = ['id', 'code', 'name', 'description', 'is_active', 'parent', 'app_access', 'capabilities', 'holders']

    def to_representation(self, fn):
        data = super().to_representation(fn)
        data['app_access'] = sorted(a.app for a in fn.app_access.all())
        data['capabilities'] = sorted(f'{c.app}.{c.resource}' for c in fn.capabilities.all())
        return data

    def get_holders(self, fn):
        return fn.staff_profiles.filter(user__is_active=True).count()

    def validate_code(self, value):
        return value.strip().upper()

    def validate_capabilities(self, value):
        known = {f'{app}.{res}' for app, resources in RESOURCE_REGISTRY.items() for res, _ in resources}
        unknown = sorted(set(value) - known)
        if unknown:
            raise serializers.ValidationError(f'Not a known permission: {", ".join(unknown)}.')
        return sorted(set(value))

    def validate(self, data):
        parent = data.get('parent')
        if parent is not None and self.instance is not None:
            node = parent
            while node is not None:
                if node.pk == self.instance.pk:
                    raise serializers.ValidationError({'parent': ['A function cannot sit under itself.']})
                node = node.parent
        return data


class AuditLogSerializer(serializers.ModelSerializer):
    user = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = ['id', 'at', 'user', 'action', 'object_type', 'object_id', 'object_repr', 'before', 'after', 'reason']

    def get_user(self, row):
        return {'id': row.user_id, 'email': row.user.email} if row.user_id else None
