"""Prices a rental by the hour."""

from datetime import datetime


def rental_price(start: datetime, end: datetime, cents_per_hour: int) -> int:
    """Return the price in cents. Each started hour counts as a full hour."""
    if end <= start:
        raise ValueError("end must be after start")
    seconds = (end - start).seconds
    hours = -(-seconds // 3600)
    return hours * cents_per_hour
