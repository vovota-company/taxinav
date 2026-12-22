import logging
from functools import lru_cache

from celery import shared_task
from django.conf import settings

from .models import DeviceToken, Notification

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def firebase_app():
    if not settings.FIREBASE_CREDENTIALS_FILE:
        logger.warning("FIREBASE_CREDENTIALS_FILE is not set: push notifications are off")
        return None
    import firebase_admin
    from firebase_admin import credentials

    return firebase_admin.initialize_app(credentials.Certificate(settings.FIREBASE_CREDENTIALS_FILE))


@shared_task(autoretry_for=(ConnectionError, TimeoutError), retry_backoff=True, max_retries=3)
def send_push(notification_id):
    app = firebase_app()
    if app is None:
        return
    from firebase_admin import messaging

    n = Notification.objects.filter(pk=notification_id).first()
    tokens = list(DeviceToken.objects.filter(user_id=n.user_id).values_list("token", flat=True)) if n else []
    if not tokens:
        return
    message = messaging.MulticastMessage(
        tokens=tokens,
        notification=messaging.Notification(title=n.title, body=n.body),
        data={"type": n.type, "notificationId": str(n.id), **{k: str(v) for k, v in n.data.items()}},
        android=messaging.AndroidConfig(
            priority="high", notification=messaging.AndroidNotification(channel_id="rides", sound="default")
        ),
    )
    result = messaging.send_each_for_multicast(message, app=app)
    dead = [
        t
        for t, r in zip(tokens, result.responses, strict=True)
        if isinstance(r.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError))
    ]
    DeviceToken.objects.filter(token__in=dead).delete()
