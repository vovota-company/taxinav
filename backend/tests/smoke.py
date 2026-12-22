"""A full ride against a running development server, over real HTTP, WebSocket, Redis and Celery.

Needs DEBUG=true, DEV_LOGIN=true and `manage.py seed_demo`. Run: python tests/smoke.py http://localhost:8000
"""

import asyncio
import json
import sys

import httpx
import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
PICKUP = {"latitude": -3.3822, "longitude": 29.3644}
DESTINATION = {"latitude": -3.35, "longitude": 29.385}


class Person:
    def __init__(self, email):
        self.http = httpx.AsyncClient(base_url=f"{BASE}/api/v1", timeout=15)
        self.email, self.events = email, asyncio.Queue()

    async def call(self, method, path, body=None, expect=(200, 201, 204)):
        r = await self.http.request(method, path, json=body)
        assert r.status_code in expect, f"{method} {path}: {r.status_code} {r.text[:300]}"
        return r.json() if r.content else None

    async def sign_in(self):
        session = await self.call("POST", "/auth/dev", {"email": self.email})
        self.http.headers["Authorization"] = f"Bearer {session['access']}"
        self.ws = await websockets.connect(BASE.replace("http", "ws", 1) + "/ws/v1/")
        await self.ws.send(json.dumps({"type": "auth", "token": session["access"]}))
        self.reader = asyncio.create_task(self.read())
        await self.until("ready")

    async def read(self):
        async for raw in self.ws:
            await self.events.put(json.loads(raw))

    async def until(self, kind, check=lambda d: True, timeout=10):
        async with asyncio.timeout(timeout):
            while True:
                event = await self.events.get()
                if event["type"] == kind and check(event["data"]):
                    return event["data"]


async def main():
    client, driver, owner = Person("client1@example.com"), Person("driver1@example.com"), Person("owner@example.com")
    for p in (client, driver, owner):
        await p.sign_in()
    await driver.call("POST", "/drivers/me/availability", {"isAvailable": True})
    await driver.ws.send(json.dumps({"type": "location.update", "latitude": -3.381, "longitude": 29.366}))
    await owner.until("driver.location")
    print("ok  the owner sees the driver move")

    quote = await client.call("POST", "/pricing/estimate", {"pickup": PICKUP, "destination": DESTINATION})
    me = await driver.call("GET", "/drivers/me")
    offer = next(d for d in quote["drivers"] if d["driverId"] == me["id"])
    print(f"ok  estimate: {quote['distanceKm']} km, {offer['totalPrice']} {quote['currency']}")

    ask = {"driverId": me["id"], "pickup": PICKUP, "destination": DESTINATION, "maxPrice": offer["totalPrice"]}
    booking = await client.call("POST", "/bookings", ask)
    assert (await driver.until("booking.requested"))["id"] == booking["id"]
    print("ok  the driver gets the request live")

    await driver.call("POST", f"/bookings/{booking['id']}/accept")
    await client.until("booking.updated", lambda d: d["status"] == "ACCEPTED")
    await asyncio.sleep(1.1)
    await driver.ws.send(json.dumps({"type": "location.update", "latitude": -3.3815, "longitude": 29.365}))
    await client.until("driver.location", lambda d: d["bookingId"] == booking["id"])
    print("ok  the client follows the driver live")

    for action in ("arrive", "start", "complete"):
        booking = await driver.call("POST", f"/trips/{booking['id']}/{action}")
    await client.until("booking.updated", lambda d: d["status"] == "COMPLETED")
    print(f"ok  completed, final price {booking['finalPrice']} {booking['currency']}")

    await owner.call("PATCH", "/admin/settings", {"bookingTimeoutSeconds": 20})
    try:
        late = await client.call("POST", "/bookings", ask)
        await client.until("booking.updated", lambda d: d["id"] == late["id"] and d["status"] == "EXPIRED", timeout=45)
        print("ok  an unanswered request expires by itself")
    finally:
        await owner.call("PATCH", "/admin/settings", {"bookingTimeoutSeconds": 90})


asyncio.run(main())
