from django.db import transaction

from apps.realtime.events import send_to_user

from .models import Notification


def notify(user, kind, title, body, data=None):
    """Save a notification, then deliver it live and as a push once the transaction is committed."""
    from .serializers import NotificationSerializer
    from .tasks import send_push

    notification = Notification.objects.create(user=user, type=kind, title=title, body=body, data=data or {})

    def deliver():
        send_to_user(user.id, "notification", NotificationSerializer(notification).data)
        send_push.delay(str(notification.id))

    transaction.on_commit(deliver, robust=True)
    return notification
