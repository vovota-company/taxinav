import pytest
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator

from apps.accounts.services import issue_tokens
from apps.bookings import services
from config.asgi import application

from .conftest import DESTINATION, PICKUP

pytestmark = pytest.mark.django_db(transaction=True)


async def connect(user):
    token = (await database_sync_to_async(issue_tokens)(user))["access"]
    ws = WebsocketCommunicator(application, "/ws/v1/", headers=[(b"authorization", f"Bearer {token}".encode())])
    assert (await ws.connect())[0]
    assert (await ws.receive_json_from())["type"] == "ready"
    return ws


async def until(ws, kind):
    for _ in range(6):
        message = await ws.receive_json_from(timeout=3)
        if message["type"] == kind:
            return message["data"]
    raise AssertionError(f"{kind} never came")


async def test_bad_token_is_closed():
    ws = WebsocketCommunicator(application, "/ws/v1/", headers=[(b"authorization", b"Bearer nope")])
    await ws.connect()
    assert (await ws.receive_output())["code"] == 4401
    ws2 = WebsocketCommunicator(application, "/ws/v1/")
    await ws2.connect()
    await ws2.send_json_to({"type": "ping"})
    assert (await ws2.receive_output())["code"] == 4401


async def test_first_message_login(make_client):
    client = await database_sync_to_async(make_client)()
    token = (await database_sync_to_async(issue_tokens)(client.user))["access"]
    ws = WebsocketCommunicator(application, "/ws/v1/")
    await ws.connect()
    await ws.send_json_to({"type": "auth", "token": token})
    assert await ws.receive_json_from() == {"type": "ready", "data": {"role": "CLIENT"}}
    await ws.send_json_to({"type": "location.update", "latitude": 1, "longitude": 1})
    assert (await ws.receive_json_from())["data"]["code"] == "PERMISSION_DENIED"
    await ws.disconnect()


async def test_live_ride(make_client, make_driver, pricing):
    sync = database_sync_to_async
    client, driver, stranger = await sync(make_client)(1), await sync(make_driver)(), await sync(make_client)(2)
    c, d, s = await connect(client.user), await connect(driver.user), await connect(stranger.user)
    booking = await sync(services.create_booking)(
        client.user, driver.driver.id, tuple(PICKUP.values()), tuple(DESTINATION.values())
    )
    assert (await until(d, "booking.requested"))["id"] == str(booking.id)
    await sync(services.accept)(booking.id, driver.user)
    assert (await until(c, "booking.updated"))["status"] == "ACCEPTED"
    await d.send_json_to({"type": "location.update", "latitude": -3.381, "longitude": 29.365, "heading": 90})
    position = await until(c, "driver.location")
    assert position["latitude"] == -3.381 and position["bookingId"] == str(booking.id)
    assert await s.receive_nothing()
    for ws in (c, d, s):
        await ws.disconnect()
