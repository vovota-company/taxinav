from .settings import *  # noqa: F403

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
CELERY_TASK_ALWAYS_EAGER = True
MAPS_PROVIDER = "estimate"
GOOGLE_CLIENT_IDS = ["test-client"]
OWNER_EMAILS = ["owner@example.com"]
OWNER_PASSWORD_LOGIN = True
DEV_LOGIN = False
PAYMENT_PROVIDER = "gateway"
PAYMENT_WEBHOOK_SECRET = "test-webhook-secret"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_THROTTLE_CLASSES": []}  # noqa: F405
