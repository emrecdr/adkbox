from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

_CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Money:
    """Value object enforcing ISO currency code and two-decimal monetary precision."""

    amount: Decimal
    currency: str = "USD"

    def __post_init__(self) -> None:
        if len(self.currency) != 3 or not self.currency.isalpha() or not self.currency.isupper():
            raise ValueError(f"Currency must be a 3-letter uppercase ISO code: '{self.currency}'")
        if not self.amount.is_finite():
            raise ValueError("Money amount must be a finite Decimal.")
        quantized = self.amount.quantize(_CENT, rounding=ROUND_HALF_UP)
        object.__setattr__(self, "amount", quantized)

    def add(self, other: Money) -> Money:
        if self.currency != other.currency:
            raise ValueError(f"Currency mismatch: {self.currency} vs {other.currency}")
        return Money(amount=self.amount + other.amount, currency=self.currency)


@dataclass(frozen=True, slots=True)
class InvoiceLine:
    """Single billable line item within an invoice."""

    description: str
    unit_price: Money
    quantity: int = 1

    def __post_init__(self) -> None:
        if not self.description.strip():
            raise ValueError("InvoiceLine description must not be empty.")
        if isinstance(self.quantity, bool) or self.quantity <= 0:
            raise ValueError("InvoiceLine quantity must be a positive integer.")

    @property
    def subtotal(self) -> Money:
        return Money(
            amount=self.unit_price.amount * Decimal(self.quantity),
            currency=self.unit_price.currency,
        )


@dataclass(frozen=True, slots=True)
class Invoice:
    """Aggregate root grouping billable lines under a deterministic total."""

    invoice_id: str
    lines: tuple[InvoiceLine, ...]

    def __post_init__(self) -> None:
        if not self.invoice_id.strip():
            raise ValueError("Invoice ID must not be empty.")
        if not self.lines:
            raise ValueError("Invoice must contain at least one line item.")

    @property
    def total(self) -> Money:
        running = self.lines[0].subtotal
        for line in self.lines[1:]:
            running = running.add(line.subtotal)
        return running
