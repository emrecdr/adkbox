from __future__ import annotations

from typing import Protocol

from .domain import Invoice


class InvoiceRepositoryPort(Protocol):
    """Driven persistence port for storing and retrieving `Invoice` aggregates."""

    def get(self, invoice_id: str) -> Invoice | None:
        """Return the matching `Invoice`, or `None` when not found."""
        ...

    def save(self, invoice: Invoice) -> None:
        """Persist an `Invoice` aggregate."""
        ...
