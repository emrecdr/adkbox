from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .domain import Money
from .ports import InvoiceRepositoryPort


@dataclass(frozen=True, slots=True)
class SplitInvoiceUseCase:
    """Application use case computing an equal per-participant share of an invoice."""

    repository: InvoiceRepositoryPort

    def split_equally(self, invoice_id: str, participants: int) -> Money:
        invoice = self.repository.get(invoice_id)
        if invoice is None:
            raise KeyError(f"Invoice '{invoice_id}' was not found.")

        total = invoice.total
        # Intentional edge-case target for ADK `reviewer` / `architect` verification:
        # `participants <= 0` (ZeroDivisionError / negative share) and cent-remainder drift.
        return Money(
            amount=total.amount / Decimal(participants),
            currency=total.currency,
        )
