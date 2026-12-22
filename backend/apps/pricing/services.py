from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from apps.common.exceptions import DomainError

from .models import PricingConfiguration

ZERO = Decimal("0")


def D(value):
    return Decimal(str(value))


@dataclass(frozen=True)
class Fare:
    base_fare: Decimal
    distance_fare: Decimal
    time_fare: Decimal
    minimum_fare_adjustment: Decimal
    pickup_fee: Decimal
    waiting_fee: Decimal
    total: Decimal

    def as_strings(self):
        return {k: str(v) for k, v in self.__dict__.items()}


def active_pricing():
    config = PricingConfiguration.objects.filter(is_active=True).first()
    if config is None:
        raise DomainError("PRICING_NOT_CONFIGURED", "The owner has not set the prices yet.", 503)
    return config


def _round(amount, step):
    step = step or Decimal("0.01")
    return ((amount / step).quantize(Decimal("1"), ROUND_HALF_UP) * step).quantize(Decimal("0.01"))


def pickup_fee(config, pickup_km):
    extra = max(ZERO, D(pickup_km) - config.free_pickup_km)
    return _round(extra * config.pickup_price_per_km, config.rounding_step)


def waiting_fee(config, waiting_minutes):
    extra = max(0, waiting_minutes - config.free_waiting_minutes)
    return _round(extra * config.waiting_price_per_minute, config.rounding_step)


def calculate_fare(config, distance_km, duration_minutes, pickup=ZERO, waiting=ZERO):
    """Base + km + minutes, raised to the minimum fare, plus fees."""
    distance_fare = (D(distance_km) * config.price_per_km).quantize(Decimal("0.01"), ROUND_HALF_UP)
    time_fare = (D(duration_minutes) * config.price_per_minute).quantize(Decimal("0.01"), ROUND_HALF_UP)
    subtotal = config.base_fare + distance_fare + time_fare
    adjustment = max(ZERO, config.minimum_fare - subtotal)
    total = _round(subtotal + adjustment + pickup + waiting, config.rounding_step)
    return Fare(config.base_fare, distance_fare, time_fare, adjustment, pickup, waiting, total)
