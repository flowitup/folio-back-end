"""Pay a whole month on one site ("Trả cả tháng", C2, S3-BE-2): the check of the preview.

po.md §2.1 and plan §4.2 [replan 11:40]. The confirmation lists every worker whose balance
for THAT month on THAT site is above 0, with that balance; the user may untick workers and
cannot edit an amount. Before anything is written, the server recomputes the balances
(inside the transaction) and compares them with what the user confirmed:

- nobody is owed for that month any more: ``nothing_to_pay`` (409);
- the confirmed list is empty, a worker the user kept is no longer owed, or a kept amount
  differs from the fresh balance: ``stale_preview`` (409, with the fresh list);
- otherwise each kept worker is paid exactly the fresh balance. Unticked workers are not
  compared and stay owed.

Amounts are compared on the cent. A confirmed amount is never rounded to make it match, so
nobody is ever paid an amount the user did not see.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from uuid import UUID

CENT = Decimal("0.01")
ZERO = Decimal(0)


class MonthPreviewVerdict(str, Enum):
    PAY = "pay"
    NOTHING_TO_PAY = "nothing_to_pay"
    STALE_PREVIEW = "stale_preview"


class DuplicateWorkerInPreviewError(ValueError):
    """The same worker twice in ``expected``: a malformed request (400), not a stale one."""


@dataclass(frozen=True)
class ExpectedPayment:
    """One worker the user kept ticked, with the amount the confirmation showed."""

    worker_id: UUID
    amount: Decimal


def owed_this_month(balances: Mapping[UUID, Decimal]) -> dict[UUID, Decimal]:
    """The workers owed for the month: each balance on the cent (half up), above 0 only.

    ``balances`` is what ``GET /labor-owed-workers?month=`` answers per worker for that
    month (wages of the month − payments tagged with that worker and month). A worker at 0
    or overpaid that month is not owed; another month never changes this one.
    """
    owed: dict[UUID, Decimal] = {}
    for worker_id, balance in balances.items():
        cents = balance.quantize(CENT, rounding=ROUND_HALF_UP)
        if cents > ZERO:
            owed[worker_id] = cents
    return owed


def check_month_preview(expected: Sequence[ExpectedPayment], balances: Mapping[UUID, Decimal]) -> MonthPreviewVerdict:
    """Compare the confirmed lines with the fresh balances; see the module docstring.

    Raises DuplicateWorkerInPreviewError when a worker is listed twice, whatever the
    balances say.
    """
    seen: set[UUID] = set()
    for line in expected:
        if line.worker_id in seen:
            raise DuplicateWorkerInPreviewError(f"Worker {line.worker_id} is listed twice")
        seen.add(line.worker_id)

    owed = owed_this_month(balances)
    if not owed:
        return MonthPreviewVerdict.NOTHING_TO_PAY
    if not expected:
        return MonthPreviewVerdict.STALE_PREVIEW
    for line in expected:
        fresh = owed.get(line.worker_id)
        if fresh is None or line.amount != fresh:
            return MonthPreviewVerdict.STALE_PREVIEW
    return MonthPreviewVerdict.PAY
