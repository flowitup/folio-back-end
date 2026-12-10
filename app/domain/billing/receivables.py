"""What the clients still owe, and what is not invoiced yet (S3-BE-11, po.md §17.4).

Two rules the company overview and the site blocks read, written once:

- **Overdue (B12, the rule of the Hóa đơn page).** A facture is unpaid while its status is
  ``sent`` or ``overdue`` (drafts, paid and cancelled factures never; a devis never). It is
  overdue when its due date is before today (Paris calendar day), by ``today − due`` days.
  An unpaid facture without a due date is unpaid and not overdue. The stored status is not
  read for the date test: a facture marked ``overdue`` by hand whose date is still ahead is
  not yet due. The web's ``overdueDays`` (``src/lib/billing/overdue.ts``) and the reminder of
  overdue factures apply the same statuses and the same date test.
- **"Chưa lập hóa đơn" (Q3).** Accepted devis (TTC) minus the factures that are not cancelled
  (TTC; drafts count, they are invoices being made), floored at 0,00, and ``None`` for a site
  with no accepted devis (the row is not shown there).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable, Optional, Protocol

UNPAID_FACTURE_STATUSES = frozenset({"sent", "overdue"})
ZERO = Decimal("0")
# The steps of the quote → invoice → paid line, in reading order (§17.7, diagram 2).
DOCUMENT_STEPS = ("accepted_quotes", "draft", "sent_not_due", "overdue", "paid", "cancelled")


class _Document(Protocol):
    kind: object
    status: object
    payment_due_date: Optional[date]

    @property
    def total_ttc(self) -> Decimal: ...


def _value(enum_or_str: object) -> str:
    """The plain string of a kind or status, whether an Enum or already a string."""
    return str(getattr(enum_or_str, "value", enum_or_str))


def is_unpaid_facture(kind: object, status: object) -> bool:
    """A facture sent to the client and not paid yet (B12)."""
    return _value(kind) == "facture" and _value(status) in UNPAID_FACTURE_STATUSES


def overdue_days(kind: object, status: object, due: Optional[date], today: date) -> Optional[int]:
    """Days past the due date (1 or more) of an unpaid facture, or None when it is not overdue."""
    if not is_unpaid_facture(kind, status) or due is None:
        return None
    days = (today - due).days
    return days if days > 0 else None


@dataclass(frozen=True)
class NotYetInvoiced:
    """Q3 with the two parts of its rule line: accepted devis and factures made (both TTC)."""

    accepted_quotes: Decimal
    invoiced: Decimal

    @property
    def amount(self) -> Decimal:
        """Accepted devis − factures made, never below 0,00."""
        return max(self.accepted_quotes - self.invoiced, ZERO)


def not_yet_invoiced_parts(documents: Iterable[_Document]) -> Optional[NotYetInvoiced]:
    """Q3 for one site with its parts; None without an accepted devis.

    "Hóa đơn đã lập" = the factures that are not cancelled (draft, sent, overdue, paid): the
    same set as the block's rows "Khách đã trả", "Đã gửi, chờ trả", "Quá hạn" and "Nháp".
    """
    accepted = ZERO
    invoiced = ZERO
    has_accepted = False
    for doc in documents:
        kind, status = _value(doc.kind), _value(doc.status)
        if kind == "devis" and status == "accepted":
            has_accepted = True
            accepted += doc.total_ttc
        elif kind == "facture" and status != "cancelled":
            invoiced += doc.total_ttc
    if not has_accepted:
        return None
    return NotYetInvoiced(accepted_quotes=accepted, invoiced=invoiced)


def not_yet_invoiced(documents: Iterable[_Document]) -> Optional[Decimal]:
    """Q3 for one site: accepted devis − factures not cancelled, floor 0; None without an accepted devis."""
    parts = not_yet_invoiced_parts(documents)
    return None if parts is None else parts.amount


def document_step(doc: _Document, today: date) -> Optional[str]:
    """Where a document stands on the quote → invoice → paid line (§17.7, diagram 2).

    ``accepted_quotes`` (accepted devis), ``draft``, ``sent_not_due``, ``overdue``, ``paid``,
    ``cancelled`` (factures); None for anything else (a devis not accepted). ``sent_not_due``
    and ``overdue`` together are the unpaid factures ("Khách còn nợ").
    """
    kind, status = _value(doc.kind), _value(doc.status)
    if kind == "devis":
        return "accepted_quotes" if status == "accepted" else None
    if kind != "facture":
        return None
    if is_unpaid_facture(kind, status):
        return "overdue" if overdue_days(kind, status, doc.payment_due_date, today) else "sent_not_due"
    if status in ("draft", "paid", "cancelled"):
        return status
    return None


def document_steps(documents: Iterable[_Document], today: date) -> dict[str, tuple[Decimal, int]]:
    """Every step of :data:`DOCUMENT_STEPS` with the TTC total and count of its documents (zeros
    included): one site's ``totals.documents`` of the company overview (design gate C5)."""
    steps = {name: (ZERO, 0) for name in DOCUMENT_STEPS}
    for doc in documents:
        step = document_step(doc, today)
        if step is not None:
            total, count = steps[step]
            steps[step] = (total + doc.total_ttc, count + 1)
    return steps
