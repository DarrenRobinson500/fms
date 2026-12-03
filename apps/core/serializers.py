from django.contrib.auth import authenticate
from rest_framework import serializers

from .models import StaffProfile, User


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


class UserSerializer(serializers.ModelSerializer):
    """Who is signed in, as the front ends show it."""
    first_name = serializers.SerializerMethodField()
    last_name = serializers.SerializerMethodField()
    display_name = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'email', 'user_type', 'first_name', 'last_name', 'display_name', 'role',
                  'must_change_password']

    @staticmethod
    def _profile(user):
        try:
            return user.staff_profile
        except StaffProfile.DoesNotExist:
            return None

    def get_first_name(self, user):
        p = self._profile(user)
        return p.first_name if p else ''

    def get_last_name(self, user):
        p = self._profile(user)
        return p.last_name if p else ''

    def get_display_name(self, user):
        p = self._profile(user)
        return p.display_name if p else user.email

    def get_role(self, user):
        p = self._profile(user)
        return p.role if p else None
