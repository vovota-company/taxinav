from rest_framework import serializers

from .models import Role, User


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "phone", "avatar_url", "role", "is_active", "created_at"]
        read_only_fields = ["id", "email", "avatar_url", "role", "is_active", "created_at"]


class GoogleLoginSerializer(serializers.Serializer):
    id_token = serializers.CharField(max_length=5000, help_text="ID token from Google Sign-In.")
    role = serializers.ChoiceField(
        choices=[Role.CLIENT, Role.DRIVER], required=False, help_text="Only used when the account is new."
    )


class PasswordLoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(max_length=200, style={"input_type": "password"})


class DevLoginSerializer(serializers.Serializer):
    email = serializers.EmailField()


class RefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class TokenPairSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()


class SessionSerializer(TokenPairSerializer):
    created = serializers.BooleanField(help_text="True when this sign-in created the account.")
    user = UserSerializer()


class ClientProfileSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="client_profile.id")
    user = UserSerializer(source="*")
    completed_rides = serializers.SerializerMethodField()

    def get_completed_rides(self, user) -> int:
        return user.client_profile.bookings.filter(status="COMPLETED").count()
