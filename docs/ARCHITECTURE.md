# Architecture

```mermaid
flowchart LR
  app[Android app] -- REST + WebSocket --> api
  admin[Owner dashboard] -- REST + WebSocket --> api
  provider[Payment provider] -- signed webhook --> api
  api[Django API] --> db[(PostgreSQL + PostGIS)]
  api <--> redis[(Redis)]
  worker[Celery worker] --> db
  worker <--> redis
  api -- routes, places --> google[Google Maps]
  worker -- push --> fcm[Firebase]
```

## Modules

| Folder in `backend/apps` | Covers |
|---|---|
| `accounts` | Google sign-in, JWT, users, clients |
| `drivers` | Driver profiles, vehicles, documents, availability, positions, nearby search |
| `maps` | Google Routes, Places and Geocoding |
| `pricing` | Price versions and the fare formula |
| `bookings` | Bookings, trips, history, ratings |
| `subscriptions`, `payments` | Plans, renewal, expiry, payment providers, webhooks |
| `notifications`, `realtime` | Saved notifications, push, WebSocket |
| `backoffice` | Owner endpoints, statistics, settings, audit log |

Views check the input and the role. Rules live in each module's `services.py`; every booking status change goes through
`bookings/services.py`.

## Database

```mermaid
erDiagram
  User ||--o| ClientProfile : is
  User ||--o| DriverProfile : is
  User ||--o{ Notification : receives
  User ||--o{ AdminActionLog : does
  DriverProfile ||--o{ Vehicle : has
  DriverProfile ||--o{ DriverDocument : uploads
  DriverProfile ||--o| DriverLocation : "is at"
  DriverProfile ||--|| DriverSubscription : has
  SubscriptionPlan ||--o{ DriverSubscription : on
  DriverProfile ||--o{ Payment : makes
  ClientProfile ||--o{ Booking : requests
  DriverProfile ||--o{ Booking : takes
  PricingConfiguration ||--o{ Booking : prices
  Booking ||--o| Trip : becomes
  Booking ||--o{ BookingHistory : records
  Booking ||--o| Rating : gets
```

All keys are UUIDs. Two unique constraints on `Booking` make double bookings impossible, even if two requests arrive at
the same moment.

## Booking workflow

```mermaid
stateDiagram-v2
  [*] --> PENDING : client asks
  PENDING --> ACCEPTED : driver
  PENDING --> REJECTED : driver
  PENDING --> EXPIRED : no answer in time
  PENDING --> CANCELLED : client or owner
  ACCEPTED --> DRIVER_ARRIVED : driver
  ACCEPTED --> CANCELLED : client or owner
  DRIVER_ARRIVED --> IN_PROGRESS : driver
  DRIVER_ARRIVED --> CANCELLED : client or owner
  IN_PROGRESS --> COMPLETED : driver
  IN_PROGRESS --> CANCELLED : owner only
```

* A driver can hold several requests. Accepting one refuses the others.
* A driver cannot cancel after accepting; support does it.
* Cancelling is free while pending and during the free minutes after acceptance. The fee is recorded on the booking,
  not collected: the spec does not include online payment by clients.

## Price

`base + km × price per km + minutes × price per minute`, raised to the minimum fare, plus the pickup fee and waiting fee.

* The server gets every distance itself. Prices and distances sent by an app are ignored.
* The app sends the price it showed as `maxPrice`. If the price has gone up since, the booking is refused with
  `PRICE_CHANGED`, so nobody is charged more than they saw when booking.
* The final price uses the real duration, limited to twice the estimate, so it can differ from the estimate.
* Changing prices creates a new version. Bookings keep the version they were made with.

## Finding drivers

1. PostGIS finds up to 15 drivers near the pickup who are approved, available, subscribed, not on a trip, and who sent
   a position recently. It looks further out only when nobody is close.
2. Google gives the road distance for each, and the list is sorted by it.
3. Beyond the free distance, the pickup fee is shown to the client before booking and to the driver.

## Subscriptions

* `INACTIVE` → `ACTIVE` → `EXPIRED`, and `SUSPENDED` by the owner.
* Renewing early adds time to the current end date.
* A payment never lifts a suspension; only the owner does.
* Every minute, ended subscriptions expire and their drivers go offline. The end date is also checked on each action.

## Privacy and security

* Only a driver's latest position is stored, and only while they are available or on a trip. It is deleted when they
  go offline. A client follows a driver only between acceptance and completion.
* Phone numbers are shared only during a ride.
* Driver documents have no public address. File types are checked by content, and each time the owner opens one it is
  logged.
* Webhooks need a valid signature under 5 minutes old, are processed once, and must match the amount and currency.
* Refresh tokens work once. Disabling an account signs it out everywhere.

## Changes from the original specification

| Asked | Built | Why |
|---|---|---|
| NestJS, Prisma, Socket.IO | Django REST Framework, Django ORM, WebSocket | Requested by the owner |
| Flutter | Kotlin | Requested by the owner |
| Directions and Distance Matrix APIs | Google Routes API | Google's replacement for both |
