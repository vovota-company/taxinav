import asyncio
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from rest_framework.exceptions import APIException, ValidationError
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed, InvalidToken

from .events import OWNERS, user_group

AUTH_TIMEOUT = 10
UNAUTHORISED = 4401
MIN_LOCATION_INTERVAL = 1.0


@database_sync_to_async
def authenticate(raw):
    auth = JWTAuthentication()
    try:
        token = auth.get_validated_token(raw)
        return auth.get_user(token), token["exp"]
    except (InvalidToken, AuthenticationFailed):
        return None, None


@database_sync_to_async
def save_location(user, content):
    from apps.drivers.geolocation import update_location
    from apps.drivers.serializers import LocationUpdateSerializer

    s = LocationUpdateSerializer(data=content)
    s.is_valid(raise_exception=True)
    update_location(user, **s.validated_data)


class RealtimeConsumer(AsyncJsonWebsocketConsumer):
    user = None
    groups_joined = ()
    timer = None
    last_location = 0.0

    async def connect(self):
        await self.accept()
        header = dict(self.scope["headers"]).get(b"authorization", b"").decode()
        if header.lower().startswith("bearer "):
            await self.login(header[7:].strip())
        else:
            self.timer = asyncio.create_task(self.close_after(AUTH_TIMEOUT))

    async def close_after(self, seconds):
        await asyncio.sleep(max(0, seconds))
        await self.close(code=UNAUTHORISED)

    async def login(self, raw):
        user, expires = await authenticate(raw)
        if user is None or (self.user and user.id != self.user.id):
            await self.close(code=UNAUTHORISED)
            return
        first = self.user is None
        self.user = user
        # The socket lives no longer than its token. Sending a new `auth` message extends it.
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.create_task(self.close_after(expires - time.time()))
        if first:
            self.groups_joined = [user_group(user.id)] + ([OWNERS] if user.role == "OWNER" else [])
            for group in self.groups_joined:
                await self.channel_layer.group_add(group, self.channel_name)
        await self.send_json({"type": "ready", "data": {"role": user.role}})

    async def disconnect(self, code):
        if self.timer and self.timer is not asyncio.current_task():
            self.timer.cancel()
        for group in self.groups_joined:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        try:
            await super().receive(text_data=text_data, bytes_data=bytes_data, **kwargs)
        except ValueError:
            await self.fail("INVALID_MESSAGE", "Messages must be JSON text.")

    async def receive_json(self, content, **kwargs):
        kind = content.get("type") if isinstance(content, dict) else None
        if kind == "auth":
            await self.login(str(content.get("token", "")))
        elif self.user is None:
            await self.close(code=UNAUTHORISED)
        elif kind == "ping":
            await self.send_json({"type": "pong", "data": {}})
        elif kind == "location.update":
            now = time.monotonic()
            if now - self.last_location < MIN_LOCATION_INTERVAL:
                return
            self.last_location = now
            try:
                await save_location(self.user, content.get("data", content))
            except ValidationError:
                await self.fail("VALIDATION_ERROR", "The location is invalid.")
            except APIException as exc:
                await self.fail(getattr(exc, "error_code", "ERROR"), str(exc.detail))
        else:
            await self.fail("UNKNOWN_TYPE", "Unknown message type.")

    async def fail(self, code, message):
        await self.send_json({"type": "error", "data": {"code": code, "message": message}})

    async def push_event(self, event):
        await self.send_json(event["payload"])
