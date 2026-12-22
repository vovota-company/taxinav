import logging

from django.conf import settings
from django.db import transaction
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from rest_framework_simplejwt.tokens import RefreshToken

from apps.common.exceptions import DomainError

from .models import ClientProfile, Role, User

logger = logging.getLogger(__name__)


def verify_google_token(token):
    if not settings.GOOGLE_CLIENT_IDS:
        raise DomainError("GOOGLE_NOT_CONFIGURED", "Google sign-in is not set up on the server.", 503)
    try:
        claims = id_token.verify_oauth2_token(token, google_requests.Request(), clock_skew_in_seconds=10)
    except ValueError as exc:
        raise DomainError("INVALID_GOOGLE_TOKEN", "Google did not accept this sign-in.", 401) from exc
    except Exception as exc:
        logger.exception("Could not reach Google to verify a token")
        raise DomainError("GOOGLE_UNAVAILABLE", "Google sign-in cannot be checked right now.", 503) from exc
    if claims.get("aud") not in settings.GOOGLE_CLIENT_IDS or not claims.get("email_verified"):
        raise DomainError("INVALID_GOOGLE_TOKEN", "Google did not accept this sign-in.", 401)
    return claims


def ensure_profile(user):
    from apps.drivers.models import DriverProfile
    from apps.subscriptions.models import DriverSubscription

    if user.role == Role.CLIENT:
        ClientProfile.objects.get_or_create(user=user)
    elif user.role == Role.DRIVER:
        driver, _ = DriverProfile.objects.get_or_create(user=user)
        DriverSubscription.objects.get_or_create(driver=driver)


@transaction.atomic
def sign_in_with_google(token, requested_role=None):
    """Find or create the account. The role of an existing account never changes here."""
    claims = verify_google_token(token)
    email = claims["email"].strip().lower()
    user = User.objects.filter(google_sub=claims["sub"]).first()
    if user is None:
        user = User.objects.filter(email=email).first()
        if user and user.google_sub:
            raise DomainError("ACCOUNT_MISMATCH", "This email belongs to another Google account.", 409)
    created = user is None
    if created:
        if email in settings.OWNER_EMAILS:
            role = Role.OWNER
        elif requested_role:
            role = requested_role
        else:
            raise DomainError("ROLE_REQUIRED", "Choose whether this account is for a client or a driver.", 422)
        user = User.objects.create_user(email=email, role=role, full_name=claims.get("name", "")[:150])
    if not user.is_active:
        raise DomainError("ACCOUNT_DISABLED", "This account is disabled.", 403)
    user.google_sub = claims["sub"]
    user.avatar_url = claims.get("picture", "")[:500] or user.avatar_url
    user.save()
    ensure_profile(user)
    return user, created


def issue_tokens(user):
    refresh = RefreshToken.for_user(user)
    refresh["role"] = user.role
    return {"access": str(refresh.access_token), "refresh": str(refresh)}
