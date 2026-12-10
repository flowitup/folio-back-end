"""ListMaterialsExpensesUseCase — company-scoped, cross-project refundable M&S list."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from app.application.billing.ports import UserCompanyAccessRepositoryPort, admin_company_ids
from app.application.invoice.ports import IInvoiceRepository
from app.domain.billing.exceptions import ForbiddenCompanyBillingError


@dataclass(frozen=True)
class MaterialsExpenseAttachment:
    """Inline attachment metadata embedded in a MaterialsExpenseItem row."""

    id: str
    filename: str
    mime_type: str
    size_bytes: int


@dataclass(frozen=True)
class MaterialsExpenseItem:
    """Single row returned by the listing use-case."""

    id: str
    project_id: str
    project_name: str
    invoice_number: str
    recipient_name: str
    issue_date: str
    total_amount: float
    refundable_status: Optional[str]
    # Who issued the refund ('company' | 'bank') — only meaningful when
    # refundable_status == 'refunded'; NULL otherwise.
    refunded_by: Optional[str]
    # True when ≥1 refund invoice links back to this expense (refunded by bank).
    # The company-refund signal rides on refundable_status == 'refunded'.
    has_bank_refund: bool
    # invoice_number of the linked auto-generated released_funds release, when
    # one exists (bank-refund reconciliation). None otherwise.
    funds_release_number: Optional[str]
    attachments: list[MaterialsExpenseAttachment]
    # The company of the expense's project (an admin of several companies sees them all).
    company_id: Optional[str] = None
    company_name: Optional[str] = None
    # Who paid (the payment method's label at the time), so the refundable
    # list can say whom to pay back; the project's address, which the apps use
    # to name a project.
    payment_method_id: Optional[str] = None
    payment_method_label: Optional[str] = None
    project_address: Optional[str] = None


@dataclass(frozen=True)
class MaterialsExpensesSummary:
    """Aggregates over the FULL filter set (company scope), not just the current page."""

    refundable_amount: float
    refunded_total: float
    refunded_by_company: float
    refunded_by_bank: float
    # Overlap: rows refunded by 'both' (already included in company AND bank).
    refunded_by_both: float
    # What the bank still owes (refunded_by neither 'bank' nor 'both'); overlaps
    # refundable_amount, which is the company channel.
    bank_outstanding: float = 0.0
    # Gate C7: the rows behind the two waiting figures and the two refunded ones (the
    # refunds diagram's lanes), and every tracked expense once (its base box "{n} khoản
    # cần hoàn"). Per lane, waiting + done = flagged, amounts and counts.
    refundable_count: int = 0
    bank_outstanding_count: int = 0
    refunded_by_company_count: int = 0
    refunded_by_bank_count: int = 0
    flagged_total: float = 0.0
    flagged_count: int = 0


@dataclass(frozen=True)
class MaterialsExpensesResult:
    """Paginated envelope for materials & services expenses."""

    items: list[MaterialsExpenseItem]
    total: int
    limit: int
    offset: int
    # Present only when refundable=True; null when refundable=False.
    summary: Optional[MaterialsExpensesSummary] = None


class ListMaterialsExpensesUseCase:
    """List materials_services invoices across all accessible company projects.

    Access logic mirrors ListBillingDocumentsUseCase:
    - superadmin sees all companies (or all of a specified company_id)
    - regular user sees only companies where they hold the admin role
    - if company_id is supplied, it is intersected with the accessible set;
      a non-admin requesting another company's data gets 403
    """

    def __init__(
        self,
        invoice_repo: IInvoiceRepository,
        access_repo: Optional[UserCompanyAccessRepositoryPort] = None,
    ) -> None:
        self._invoice_repo = invoice_repo
        self._access_repo = access_repo

    def execute(
        self,
        user_id: UUID,
        is_superadmin: bool,
        company_id: Optional[UUID] = None,
        refundable: Optional[bool] = True,
        limit: int = 50,
        offset: int = 0,
        search: Optional[str] = None,
        channel: Optional[str] = None,
        refundable_status: Optional[str] = None,
        project_id: Optional[UUID] = None,
    ) -> MaterialsExpensesResult:
        if is_superadmin:
            # Superadmin: pass company_id as single-element list or None to signal "all"
            effective_ids: Optional[list[UUID]] = [company_id] if company_id else None
        else:
            accessible = admin_company_ids(self._access_repo, user_id)
            if company_id is not None:
                if company_id not in accessible:
                    raise ForbiddenCompanyBillingError(company_id)
                effective_ids = [company_id]
            else:
                effective_ids = accessible

        if not is_superadmin and not effective_ids:
            # Non-admin with no admin companies → empty result, not an error.
            # Summary is zeroed (not None) on the refundable=true path so callers
            # get a consistent shape rather than having to special-case "no access".
            zeroed_summary = (
                MaterialsExpensesSummary(
                    refundable_amount=0.0,
                    refunded_total=0.0,
                    refunded_by_company=0.0,
                    refunded_by_bank=0.0,
                    refunded_by_both=0.0,
                )
                if refundable is True
                else None
            )
            return MaterialsExpensesResult(items=[], total=0, limit=limit, offset=offset, summary=zeroed_summary)

        rows, total = self._invoice_repo.list_materials_services_by_companies(
            company_ids=effective_ids or [],
            refundable=refundable,
            limit=limit,
            offset=offset,
            all_companies=is_superadmin and company_id is None,
            search=(search or "").strip() or None,
            channel=channel if refundable is True else None,
            refundable_status=refundable_status,
            project_id=project_id,
        )

        row_ids = [UUID(r["id"]) for r in rows]

        # Batch reverse-lookup: which of this page's expenses have a linked refund
        # invoice (refunded by bank). One query for the whole page — no N+1.
        bank_refunded = self._invoice_repo.refund_source_ids(row_ids)

        # Sibling batch lookup: the FR number of each expense's linked bank-refund
        # release, when one exists. Same page-scoped, single-query shape as above.
        release_numbers = self._invoice_repo.bank_refund_release_numbers(row_ids)

        items = [
            MaterialsExpenseItem(
                id=r["id"],
                project_id=r["project_id"],
                project_name=r["project_name"],
                invoice_number=r["invoice_number"],
                recipient_name=r["recipient_name"],
                issue_date=r["issue_date"],
                total_amount=r["total_amount"],
                refundable_status=r["refundable_status"],
                refunded_by=r.get("refunded_by"),
                has_bank_refund=UUID(r["id"]) in bank_refunded,
                funds_release_number=release_numbers.get(UUID(r["id"])),
                company_id=r.get("company_id"),
                company_name=r.get("company_name"),
                attachments=[
                    MaterialsExpenseAttachment(
                        id=a["id"],
                        filename=a["filename"],
                        mime_type=a["mime_type"],
                        size_bytes=a["size_bytes"],
                    )
                    for a in r.get("attachments", [])
                ],
                payment_method_id=r.get("payment_method_id"),
                payment_method_label=r.get("payment_method_label"),
                project_address=r.get("project_address"),
            )
            for r in rows
        ]

        # The summary ignores `search`: it totals the whole company scope.
        summary: Optional[MaterialsExpensesSummary] = None
        if refundable is True:
            agg = self._invoice_repo.materials_services_refund_summary(
                company_ids=effective_ids or [],
                all_companies=is_superadmin and company_id is None,
                project_id=project_id,
            )
            summary = MaterialsExpensesSummary(
                refundable_amount=agg["refundable_amount"],
                refunded_total=agg["refunded_total"],
                refunded_by_company=agg["refunded_by_company"],
                refunded_by_bank=agg["refunded_by_bank"],
                refunded_by_both=agg["refunded_by_both"],
                bank_outstanding=agg.get("bank_outstanding", 0.0),
                refundable_count=agg.get("refundable_count", 0),
                bank_outstanding_count=agg.get("bank_outstanding_count", 0),
                refunded_by_company_count=agg.get("refunded_by_company_count", 0),
                refunded_by_bank_count=agg.get("refunded_by_bank_count", 0),
                flagged_total=agg.get("flagged_total", 0.0),
                flagged_count=agg.get("flagged_count", 0),
            )

        return MaterialsExpensesResult(items=items, total=total, limit=limit, offset=offset, summary=summary)
