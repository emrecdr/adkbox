"""Splits a bill between friends."""


def split_bill(total_cents: int, people: int) -> list[int]:
    """Return one share per person. The shares differ by at most one cent and add up exactly."""
    if people < 1:
        raise ValueError("people must be at least 1")
    if total_cents < 0:
        raise ValueError("total_cents must not be negative")
    share, rest = divmod(total_cents, people)
    return [share + 1] * rest + [share] * (people - rest)
