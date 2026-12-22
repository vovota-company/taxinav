# taxinav

A ride booking platform. Clients pick a nearby driver and follow the ride live, drivers work under a monthly
subscription, and the owner runs everything from a dashboard.

| Part | Technology | State |
|---|---|---|
| `backend/` | Django REST Framework, PostgreSQL + PostGIS, Redis, Channels (WebSocket), Celery | Ready |
| `admin/` | React, TypeScript, Tailwind CSS | Next |
| `mobile/` | Kotlin, Android | Next |

How it is designed, with the booking and subscription rules: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run it on your computer

You need Docker.

```bash
cp .env.example .env
docker compose up -d --build
docker compose exec api python manage.py seed_demo
```

* Swagger: http://localhost:8000/api/docs
* OpenAPI file: http://localhost:8000/api/schema

If port 8000 is taken, change `API_PORT` and `PUBLIC_BASE_URL` in `.env`.

### Try protected endpoints in Swagger

With `DEBUG=true` and `DEV_LOGIN=true` you can sign in as a demo user without Google:

```bash
curl -s -X POST localhost:8000/api/v1/auth/dev -H 'Content-Type: application/json' -d '{"email":"client1@example.com"}'
```

Copy `access` into **Authorize**. Demo users: `client1` to `client3`, `driver1` to `driver5` and `owner`, all
`@example.com`. `driver4` has no subscription and `driver5` is waiting for approval.

## Tests

```bash
docker compose run --rm api pytest
```

A full ride over real HTTP, WebSocket, Redis and Celery, against the running demo:

```bash
uv run --no-project --with httpx --with websockets python backend/tests/smoke.py http://localhost:8000
```

## Settings

Every setting is an environment variable, listed in [.env.example](.env.example). These need an account of yours:

| Feature | Variables | Until it is set |
|---|---|---|
| Google sign-in | `GOOGLE_CLIENT_IDS` | Clients and drivers cannot sign in |
| Road distances, place search | `GOOGLE_MAPS_API_KEY`, `MAPS_PROVIDER=google` | Distances are straight-line estimates, and place search is off |
| Push notifications | `FIREBASE_CREDENTIALS_FILE` | Notifications only arrive while the app is open |
| Online payment | `PAYMENT_PROVIDER` and `PAYMENT_*` | The owner confirms each payment by hand |

For the Google Maps key, enable the **Routes API**, **Places API (New)** and **Geocoding API**, and restrict the key to
the server's IP address. The Android app uses its own key, restricted to the app.

## Before going live

* Set `DEBUG=false`, a long random `SECRET_KEY`, `POSTGRES_PASSWORD`, `ALLOWED_HOSTS` and an `https://`
  `PUBLIC_BASE_URL`. The server refuses to start without the first secrets.
* Set `OWNER_EMAILS`, then run `python manage.py migrate` and `python manage.py setup_platform`. The second creates
  **starter prices**: review them, and the subscription plan, before opening to the public.
* Put nginx in front with HTTPS. It must pass `Upgrade` and `Connection` for `/ws/`, serve `/media/` from
  `MEDIA_ROOT`, and never serve `PRIVATE_MEDIA_ROOT`, which holds the drivers' documents.
* Run two processes: the API (`uvicorn config.asgi:application`) and one Celery worker with beat
  (`celery -A config worker -B`). Run beat only once.
* Back up the database and both media folders.
