import json
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from djangorestframework_camel_case.render import CamelCaseJSONRenderer

logger = logging.getLogger(__name__)
OWNERS = "owners"


def user_group(user_id):
    return f"user.{user_id}"


def _send(group, kind, data):
    payload = json.loads(CamelCaseJSONRenderer().render(data))
    try:
        async_to_sync(get_channel_layer().group_send)(
            group, {"type": "push.event", "payload": {"type": kind, "data": payload}}
        )
    except Exception:
        # A live update must never undo the change it reports. Apps read the state again when they reconnect.
        logger.exception("Could not publish %s", kind)


def send_to_user(user_id, kind, data):
    _send(user_group(user_id), kind, data)


def send_to_owners(kind, data):
    _send(OWNERS, kind, data)
