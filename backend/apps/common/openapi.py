DESCRIPTION = """
REST API for clients, drivers and the application owner.

## Authentication
1. The app gets a Google **ID token** from Google Sign-In.
2. `POST /api/v1/auth/google` checks it with Google and returns an `access` and a `refresh` JWT, plus the role.
3. Send `Authorization: Bearer <access>`. In this page, press **Authorize** and paste the access token.
4. When the access token expires, call `POST /api/v1/auth/refresh`. Refresh tokens rotate: each works once.

A new account is a `CLIENT` or a `DRIVER`. `OWNER` is only given to addresses in the server's `OWNER_EMAILS`.

## Conventions
* JSON bodies use camelCase. Query parameters use snake_case.
* Lists are paginated: `?page=2&page_size=50` (100 at most), and return `count`, `next`, `previous`, `results`.
* Sort with `?ordering=-created_at`; a leading `-` reverses the order.
* Money is a decimal string. Distances are in kilometres and times are ISO 8601 with a time zone.
* Errors are always `{"error": {"code", "message", "details"}}`.

## Booking workflow
`PENDING` → `ACCEPTED` → `DRIVER_ARRIVED` → `IN_PROGRESS` → `COMPLETED`

`PENDING` can also become `REJECTED` (driver), `CANCELLED` (client or owner) or `EXPIRED` (no answer in time).
`ACCEPTED` and `DRIVER_ARRIVED` can become `CANCELLED`, with a fee after the free period.
Only the owner can cancel a trip that is `IN_PROGRESS`. Only the assigned driver can move a trip forward.

## Subscriptions and payments
1. The driver picks a plan and calls `POST /api/v1/payments/subscription`. The payment is `PENDING`.
2. With an online provider, the app opens `checkoutUrl`. With `manual`, the driver pays outside the app and the
   owner confirms the payment.
3. The provider calls `POST /api/v1/payments/webhooks/{provider}`. The signature, amount and currency are checked,
   and each event is processed once.
4. The subscription becomes `ACTIVE`, or is extended from its current expiry date.

Without an active subscription a driver cannot be available, and cannot receive or accept bookings.

## Real-time events (WebSocket)
Connect to `/ws/v1/`. Send the JWT as an `Authorization: Bearer` header, or as the first message within 10 seconds:
`{"type": "auth", "token": "<access>"}`. The server answers `{"type": "ready"}`. Close code 4401 means the token
was refused.

| Direction | Type | Data |
|---|---|---|
| driver → server | `location.update` | `latitude`, `longitude`, `heading`, `speed` |
| any → server | `ping` | answered with `pong` |
| server → driver | `booking.requested` | the booking |
| server → client, driver | `booking.updated` | the booking, after a status change |
| server → client, owner | `driver.location` | `driverId`, `bookingId`, `latitude`, `longitude`, `updatedAt`, `heading` |
| server → any | `notification` | the notification |
| server → any | `error` | `code`, `message` |

Every server message has the shape `{"type": "...", "data": {...}}`. A client gets `driver.location` only for its own
booking, and only between acceptance and completion. Locations from a driver who is neither available nor on a
trip are refused and not stored.
"""

TAGS = [
    ("Authentication", "Google sign-in, JWT access and refresh tokens"),
    ("Users", "The signed-in user's account"),
    ("Clients", "Client profile"),
    ("Drivers", "Driver profile, documents, availability and earnings"),
    ("Vehicles", "Driver vehicles"),
    ("Geolocation", "Driver position and nearby drivers"),
    ("Maps", "Routes, places and addresses, through the server"),
    ("Pricing", "Fare estimates"),
    ("Bookings", "Ride requests and answers"),
    ("Trips", "Trip progress, for the assigned driver"),
    ("Subscriptions", "Plans and the driver's subscription"),
    ("Payments", "Subscription payments and provider webhooks"),
    ("Notifications", "In-app notifications and push devices"),
    ("History", "Past rides"),
    ("Dashboard", "Owner statistics"),
    ("Admin", "Owner management"),
]

SPECTACULAR_SETTINGS = {
    "TITLE": "Taxinav API",
    "DESCRIPTION": DESCRIPTION,
    "VERSION": "1.0.0",
    "OAS_VERSION": "3.0.3",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "filter": True, "docExpansion": "none"},
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/v[0-9]",
    "TAGS": [{"name": n, "description": d} for n, d in TAGS],
    "CAMELIZE_NAMES": False,
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "drf_spectacular.contrib.djangorestframework_camel_case.camelize_serializer_fields",
    ],
    "ENUM_NAME_OVERRIDES": {
        "BookingStatusEnum": "apps.bookings.models.BookingStatus",
        "SubscriptionStatusEnum": "apps.subscriptions.models.SubscriptionStatus",
        "PaymentStatusEnum": "apps.payments.models.PaymentStatus",
        "ApprovalStatusEnum": "apps.drivers.models.ApprovalStatus",
        "RoleEnum": "apps.accounts.models.Role",
        "NotificationTypeEnum": "apps.notifications.models.NotificationType",
        "DocumentTypeEnum": "apps.drivers.models.DocumentType",
    },
}
