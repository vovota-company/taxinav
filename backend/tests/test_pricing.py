from decimal import Decimal

from apps.pricing.models import PricingConfiguration
from apps.pricing.services import calculate_fare, pickup_fee, waiting_fee


def config(**kw):
    values = dict(
        currency="BIF",
        base_fare=2000,
        price_per_km=1000,
        price_per_minute=100,
        minimum_fare=3000,
        free_pickup_km=1,
        pickup_price_per_km=500,
        free_waiting_minutes=5,
        waiting_price_per_minute=200,
        cancellation_fee=1500,
        rounding_step=1,
    )
    values.update(kw)
    return PricingConfiguration(**{k: Decimal(v) if isinstance(v, int) else v for k, v in values.items()})


def test_formula():
    assert calculate_fare(config(), 5, 10).total == Decimal("8000")


def test_minimum_fare_applies_before_fees():
    fare = calculate_fare(config(), 0.2, 1, pickup=Decimal("500"))
    assert fare.minimum_fare_adjustment == Decimal("700")
    assert fare.total == Decimal("3500")


def test_pickup_fee_only_beyond_free_distance():
    assert pickup_fee(config(), 0.9) == 0
    assert pickup_fee(config(), 3) == Decimal("1000")


def test_waiting_fee_only_beyond_free_minutes():
    assert waiting_fee(config(), 5) == 0
    assert waiting_fee(config(), 8) == Decimal("600")


def test_rounding_to_step():
    assert calculate_fare(config(rounding_step=100), 1.234, 3).total == Decimal("3500")


def test_components_add_up():
    f = calculate_fare(config(), 7.77, 13, Decimal("500"), Decimal("200"))
    parts = f.base_fare + f.distance_fare + f.time_fare + f.minimum_fare_adjustment + f.pickup_fee + f.waiting_fee
    assert f.total == parts
