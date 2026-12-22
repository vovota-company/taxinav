import django_filters as filters

from .models import Booking, BookingStatus


class BookingFilter(filters.FilterSet):
    status = filters.MultipleChoiceFilter(choices=BookingStatus.choices)
    date_from = filters.DateFilter(field_name="requested_at", lookup_expr="date__gte")
    date_to = filters.DateFilter(field_name="requested_at", lookup_expr="date__lte")

    class Meta:
        model = Booking
        fields = ["status", "date_from", "date_to"]


class AdminBookingFilter(BookingFilter):
    client = filters.UUIDFilter(field_name="client_id")
    driver = filters.UUIDFilter(field_name="driver_id")

    class Meta(BookingFilter.Meta):
        fields = [*BookingFilter.Meta.fields, "client", "driver"]
