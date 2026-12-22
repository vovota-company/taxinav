from django.conf import settings
from django.conf.urls.static import static
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import SimpleRouter

from apps.accounts import views as accounts
from apps.backoffice import views as admin
from apps.bookings import views as bookings
from apps.drivers import views as drivers
from apps.maps import views as maps
from apps.notifications import views as notifications
from apps.payments import views as payments
from apps.pricing import views as pricing
from apps.subscriptions import views as subscriptions


def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return JsonResponse({"status": "ok"})


router = SimpleRouter(trailing_slash=False)
router.register("vehicles", drivers.VehicleViewSet, "vehicle")
router.register("drivers/me/documents", drivers.DocumentViewSet, "document")
router.register("bookings", bookings.BookingViewSet, "booking")
router.register("trips", bookings.TripViewSet, "trip")
router.register("history/rides", bookings.HistoryViewSet, "history")
router.register("notifications", notifications.NotificationViewSet, "notification")
router.register("admin/users", admin.AdminUserViewSet, "admin-user")
router.register("admin/drivers", admin.AdminDriverViewSet, "admin-driver")
router.register("admin/bookings", admin.AdminBookingViewSet, "admin-booking")
router.register("admin/plans", admin.AdminPlanViewSet, "admin-plan")
router.register("admin/payments", admin.AdminPaymentViewSet, "admin-payment")

v1 = [
    path("auth/google", accounts.GoogleLoginView.as_view()),
    path("auth/owner/login", accounts.OwnerLoginView.as_view()),
    path("auth/dev", accounts.DevLoginView.as_view()),
    path("auth/refresh", accounts.RefreshView.as_view()),
    path("auth/logout", accounts.LogoutView.as_view()),
    path("users/me", accounts.MeView.as_view()),
    path("clients/me", accounts.ClientMeView.as_view()),
    path("drivers/me", drivers.DriverMeView.as_view()),
    path("drivers/me/picture", drivers.DriverPictureView.as_view()),
    path("drivers/me/availability", drivers.AvailabilityView.as_view()),
    path("drivers/me/earnings", drivers.EarningsView.as_view()),
    path("geolocation/location", drivers.LocationView.as_view()),
    path("geolocation/nearby-drivers", drivers.NearbyDriversView.as_view()),
    path("maps/route", maps.RouteView.as_view()),
    path("maps/places", maps.PlaceSearchView.as_view()),
    path("maps/places/<slug:place_id>", maps.PlaceDetailView.as_view()),
    path("maps/reverse-geocode", maps.ReverseGeocodeView.as_view()),
    path("pricing/estimate", pricing.EstimateView.as_view()),
    path("subscriptions/plans", subscriptions.PlanListView.as_view()),
    path("subscriptions/me", subscriptions.MySubscriptionView.as_view()),
    path("payments/subscription", payments.SubscriptionPaymentView.as_view()),
    path("payments/me", payments.MyPaymentsView.as_view()),
    path("payments/webhooks/<slug:provider>", payments.WebhookView.as_view()),
    path("notifications/devices", notifications.DeviceView.as_view()),
    path("admin/dashboard", admin.DashboardView.as_view()),
    path("admin/live-map", admin.LiveMapView.as_view()),
    path("admin/subscriptions", admin.AdminSubscriptionListView.as_view()),
    path("admin/pricing", admin.AdminPricingView.as_view()),
    path("admin/pricing/history", admin.AdminPricingHistoryView.as_view()),
    path("admin/settings", admin.AdminSettingsView.as_view()),
    path("admin/audit-logs", admin.AuditLogView.as_view()),
    *router.urls,
]

urlpatterns = [
    path("health", health),
    path("api/schema", SpectacularAPIView.as_view(api_version="v1"), name="schema"),
    path("api/docs", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("api/<str:version>/", include(v1)),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
