from __future__ import annotations

from .domain import Invoice


class InMemoryInvoiceRepository:
    """Driven in-memory adapter satisfying `InvoiceRepositoryPort`."""

    def __init__(self, initial: tuple[Invoice, ...] = ()) -> None:
        self._items: dict[str, Invoice] = {inv.invoice_id: inv for inv in initial}

    def get(self, invoice_id: str) -> Invoice | None:
        return self._items.get(invoice_id)

    def save(self, invoice: Invoice) -> None:
        self._items[invoice.invoice_id] = invoice
