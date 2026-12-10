"""SQLAlchemy implementation of invoice repository."""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID

from sqlalchemy import and_, case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.application.invoice.dtos import money
from app.application.invoice.ports import IInvoiceRepository, LaborPaymentsMonthRow, LaborPaymentsWorkerRow
from app.domain.entities.invoice import BankCreditKind, Invoice, InvoiceType, RefundableStatus, SettledVia
from app.domain.invoice import money_flow as money_flow_rules
from app.domain.invoice.refund_channels import RefundLanes, bank_still_owes, company_still_owes
from app.domain.exceptions.invoice_exceptions import (
    InvoiceNotFoundError,
    InvoiceNumberConflictError,
)
from app.domain.time import business_today
from app.domain.value_objects.invoice_item import InvoiceItem
from app.infrastructure.database.invoice_spend_rules import (
    is_company_paid,
    is_company_reimbursed,
    items_total,
    load_company_paid_method_ids,
    load_personal_method_ids,
    SPEND_PURSES,
    SPEND_TYPES,
    spend_purse,
)
from app.infrastructure.database.models.invoice import InvoiceModel
from app.infrastructure.database.models.invoice_number_counter import InvoiceNumberCounterModel
from app.infrastructure.database.models.payment_method import PaymentMethodModel
from app.infrastructure.database.models.person import PersonModel
from app.infrastructure.database.models.worker import WorkerModel
from app.infrastructure.database.text_fold import folded, folded_like_pattern


def _items_to_jsonb(items: list) -> list:
    """Serialize InvoiceItem list to JSONB-compatible dicts (floats, not Decimals).

    Note: 'total' is intentionally omitted — it is always computed from
    quantity * unit_price * (1 + vat_rate/100) at read time, so storing it
    wastes space and risks drift.
    """
    return [
        {
            "description": item.description,
            "quantity": float(item.quantity),
            "unit_price": float(item.unit_price),
            "vat_rate": float(item.vat_rate),
        }
        for item in items
    ]


def _jsonb_to_items(raw: list) -> List[InvoiceItem]:
    """Deserialize JSONB dicts back to InvoiceItem value objects.

    Legacy rows without 'vat_rate' default to 0 (no VAT), preserving
    backward compatibility for all pre-existing invoices.
    """
    return [
        InvoiceItem(
            description=r["description"],
            quantity=Decimal(str(r["quantity"])),
            unit_price=Decimal(str(r["unit_price"])),
            vat_rate=Decimal(str(r.get("vat_rate", 0))),
        )
        for r in (raw or [])
    ]


# TTC line-total math lives in the shared rules module so the projects-list spend
# breakdown computes invoice worth identically. Aliased to keep the private name
# used throughout this adapter.
_items_total = items_total


def _in_personal_bucket(m: Any, personal_paid_ids: set) -> bool:
    """Whether an invoice row counts in the personal purse's spend: paid with a method flagged
    ``is_personal_payment`` and not reimbursed by the company (a bank-only refund still
    counts). One predicate for the sum and for the list of its rows."""
    if m.payment_method_id is None or m.payment_method_id not in personal_paid_ids:
        return False
    return not is_company_reimbursed(refundable_status=m.refundable_status, refunded_by=m.refunded_by)


def _company_by_project(session: Session, project_ids: List[UUID]) -> dict:
    """Map each project id to its company id (None without one), in one query."""
    from app.infrastructure.database.models.project import ProjectModel

    rows = session.query(ProjectModel.id, ProjectModel.company_id).filter(ProjectModel.id.in_(project_ids)).all()
    return {row[0]: row[1] for row in rows}


# Where a released_funds row goes (``sum_funds_released_split``), as an index of its
# (company, personal, cash advanced) answer.
_RELEASE_BUCKETS = {"company": 0, "personal": 1, "cash_advance": 2}
# The source of a release row in the money flow: its bank-credit kind (gate C6).
_RELEASE_SOURCES = {
    BankCreditKind.CLIENT_PAYMENT: money_flow_rules.CLIENT_PAYMENTS,
    BankCreditKind.MANUAL: money_flow_rules.RELEASES,
    BankCreditKind.BANK_REFUND: money_flow_rules.BANK_REFUNDS,
}


def _release_purse(m: InvoiceModel, personal_paid_ids: set, company_paid_ids: set) -> str:
    """The purse a released_funds row fills: ``company``, ``personal`` or ``cash_advance``.

    A cash advance is company money handed to a person, never a release. A row paid with a
    personal-flagged method goes to the personal purse, and so does a bank-refund release
    whose method is not company-flagged (a bank refund repays whoever paid the expense, never
    the company). Every other row (company-flagged, unflagged or no method) fills the company
    purse. One rule for the list meta, the company overview and the money flow.
    """
    if m.is_cash_advance:
        return "cash_advance"
    if m.payment_method_id is not None and m.payment_method_id in personal_paid_ids:
        return "personal"
    if m.refunds_invoice_id is not None and m.payment_method_id not in company_paid_ids:
        return "personal"
    return "company"


def _model_to_entity(m: InvoiceModel) -> Invoice:
    """Map ORM model to domain entity."""
    return Invoice(
        id=m.id,
        project_id=m.project_id,
        invoice_number=m.invoice_number,
        type=InvoiceType(m.type),
        issue_date=m.issue_date,
        recipient_name=m.recipient_name,
        recipient_address=m.recipient_address,
        notes=m.notes,
        items=_jsonb_to_items(m.items),
        created_by=m.created_by,
        created_at=m.created_at,
        updated_at=m.updated_at,
        payment_method_id=m.payment_method_id,
        payment_method_label=m.payment_method_label,
        source_billing_document_id=m.source_billing_document_id,
        is_auto_generated=m.is_auto_generated or False,
        refundable_status=m.refundable_status,
        refunded_by=m.refunded_by,
        refunds_invoice_id=m.refunds_invoice_id,
        service_month=m.service_month,
        settled_via=m.settled_via,
        applied_to_invoice_id=m.applied_to_invoice_id,
        worker_id=m.worker_id,
        is_cash_advance=bool(m.is_cash_advance),
        highlight_color=m.highlight_color,
        bank_refunded_client_at=m.bank_refunded_client_at,
        bank_refunded_client_by=m.bank_refunded_client_by,
        not_bank_money_at=m.not_bank_money_at,
        not_bank_money_by=m.not_bank_money_by,
    )


def _refund_channel_clause(channel: str):
    """SQL filter for the expenses one refund channel still owes (see the list docstring)."""
    if channel == "company":
        return or_(
            InvoiceModel.refundable_status.in_(
                [RefundableStatus.REFUNDABLE.value, RefundableStatus.REFUND_PENDING.value]
            ),
            and_(
                InvoiceModel.refundable_status == RefundableStatus.REFUNDED.value,
                InvoiceModel.refunded_by == "bank",
            ),
        )
    if channel == "bank":
        return or_(InvoiceModel.refunded_by.is_(None), InvoiceModel.refunded_by.notin_(["bank", "both"]))
    raise ValueError(f"Unknown refund channel {channel!r}")


class SQLAlchemyInvoiceRepository(IInvoiceRepository):
    """SQLAlchemy adapter for invoice persistence."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, invoice: Invoice) -> Invoice:
        model = self._to_model(invoice)
        self._session.add(model)
        try:
            self._session.commit()
        except IntegrityError as e:
            self._session.rollback()
            # Unique constraint on (project_id, invoice_number) was violated due
            # to a concurrent request generating the same sequential number.
            if "uq_project_invoice_number" in str(e.orig):
                raise InvoiceNumberConflictError("Invoice number conflict, please retry") from e
            raise
        return _model_to_entity(model)

    def add_all(self, invoices: List[Invoice]) -> List[Invoice]:
        """Insert several invoices in the caller's transaction: one flush, never a commit.

        "Trả cả tháng" (S3-BE-2) writes one labor row per worker this way, then its batch
        record, then commits once: all or nothing. Nothing is rolled back here either; on
        an error the caller rolls the whole transaction back.
        """
        models = [self._to_model(invoice) for invoice in invoices]
        self._session.add_all(models)
        try:
            self._session.flush()
        except IntegrityError as e:
            if "uq_project_invoice_number" in str(e.orig):
                raise InvoiceNumberConflictError("Invoice number conflict, please retry") from e
            raise
        return [_model_to_entity(m) for m in models]

    def _to_model(self, invoice: Invoice) -> InvoiceModel:
        return InvoiceModel(
            id=invoice.id,
            project_id=invoice.project_id,
            invoice_number=invoice.invoice_number,
            type=invoice.type.value,
            issue_date=invoice.issue_date,
            recipient_name=invoice.recipient_name,
            recipient_address=invoice.recipient_address,
            notes=invoice.notes,
            items=_items_to_jsonb(invoice.items),
            created_by=invoice.created_by,
            created_at=invoice.created_at,
            updated_at=invoice.updated_at,
            payment_method_id=invoice.payment_method_id,
            payment_method_label=invoice.payment_method_label,
            source_billing_document_id=invoice.source_billing_document_id,
            is_auto_generated=invoice.is_auto_generated,
            refundable_status=invoice.refundable_status,
            refunded_by=invoice.refunded_by,
            refunds_invoice_id=invoice.refunds_invoice_id,
            service_month=invoice.service_month,
            settled_via=invoice.settled_via,
            applied_to_invoice_id=invoice.applied_to_invoice_id,
            worker_id=invoice.worker_id,
            is_cash_advance=invoice.is_cash_advance,
            highlight_color=invoice.highlight_color,
            bank_refunded_client_at=invoice.bank_refunded_client_at,
            bank_refunded_client_by=invoice.bank_refunded_client_by,
            not_bank_money_at=invoice.not_bank_money_at,
            not_bank_money_by=invoice.not_bank_money_by,
        )

    def find_by_id(self, invoice_id: UUID) -> Optional[Invoice]:
        model = self._session.query(InvoiceModel).filter_by(id=invoice_id).first()
        return _model_to_entity(model) if model else None

    def find_by_id_for_update(self, invoice_id: UUID) -> Optional[Invoice]:
        # populate_existing: a row this session loaded before waiting for the lock is refreshed
        # (the cap compares the source's total, which a queued-behind edit may have changed).
        model = self._session.query(InvoiceModel).filter_by(id=invoice_id).with_for_update().populate_existing().first()
        return _model_to_entity(model) if model else None

    def list_by_project(
        self,
        project_id: UUID,
        invoice_type: Optional[InvoiceType] = None,
        service_month: Optional[date] = None,
        worker_id: Optional[UUID] = None,
    ) -> List[Invoice]:
        query = self._session.query(InvoiceModel).filter(InvoiceModel.project_id == project_id)
        if invoice_type is not None:
            query = query.filter(InvoiceModel.type == invoice_type.value)
        if service_month is not None:
            query = query.filter(InvoiceModel.service_month == service_month)
        if worker_id is not None:
            query = query.filter(InvoiceModel.worker_id == worker_id)
        # Order by the invoice (issue) date, newest first; fall back to
        # creation time so same-date invoices keep a stable, deterministic order.
        models = query.order_by(InvoiceModel.issue_date.desc(), InvoiceModel.created_at.desc()).all()
        return [_model_to_entity(m) for m in models]

    def update(self, invoice: Invoice) -> Invoice:
        model = self._session.query(InvoiceModel).filter_by(id=invoice.id).first()
        if not model:
            raise InvoiceNotFoundError(f"Invoice {invoice.id} not found")
        model.type = invoice.type.value
        model.recipient_name = invoice.recipient_name
        model.recipient_address = invoice.recipient_address
        model.issue_date = invoice.issue_date
        model.notes = invoice.notes
        model.items = _items_to_jsonb(invoice.items)
        model.updated_at = datetime.now(timezone.utc)
        model.payment_method_id = invoice.payment_method_id
        model.payment_method_label = invoice.payment_method_label
        model.refundable_status = invoice.refundable_status
        model.refunded_by = invoice.refunded_by
        model.refunds_invoice_id = invoice.refunds_invoice_id
        model.service_month = invoice.service_month
        model.settled_via = invoice.settled_via
        model.applied_to_invoice_id = invoice.applied_to_invoice_id
        model.worker_id = invoice.worker_id
        model.is_cash_advance = invoice.is_cash_advance
        model.highlight_color = invoice.highlight_color
        # The tick rides on the entity, so every with_updates() path keeps it
        # (FundsReleaseAdapter.sync_funds_release when a facture's amount changes).
        model.bank_refunded_client_at = invoice.bank_refunded_client_at
        model.bank_refunded_client_by = invoice.bank_refunded_client_by
        model.not_bank_money_at = invoice.not_bank_money_at
        model.not_bank_money_by = invoice.not_bank_money_by
        self._session.commit()
        return _model_to_entity(model)

    def delete(self, invoice_id: UUID) -> bool:
        result = self._session.query(InvoiceModel).filter_by(id=invoice_id).delete()
        self._session.commit()
        return result > 0

    def find_by_project_in_range(
        self,
        project_id: UUID,
        date_from: date,
        date_to: date,
        type_filter: Optional[InvoiceType] = None,
        by_payment_month: bool = False,
    ) -> List[Invoice]:
        """Return invoices where issue_date ∈ [date_from, date_to], optionally filtered by type.

        by_payment_month: a labor payment with a payment month (service_month) is
        placed by that month instead of its issue date — the month the expense
        list and the labour summaries file it under.

        items is stored as a JSONB column (not a relationship), so there is no N+1 risk here.
        """
        q = self._session.query(InvoiceModel).filter(InvoiceModel.project_id == project_id)
        if by_payment_month:
            by_month = and_(InvoiceModel.type == InvoiceType.LABOR.value, InvoiceModel.service_month.is_not(None))
            q = q.filter(
                or_(
                    and_(by_month, InvoiceModel.service_month >= date_from, InvoiceModel.service_month <= date_to),
                    and_(~by_month, InvoiceModel.issue_date >= date_from, InvoiceModel.issue_date <= date_to),
                )
            )
        else:
            q = q.filter(InvoiceModel.issue_date >= date_from).filter(InvoiceModel.issue_date <= date_to)
        if type_filter is not None:
            q = q.filter(InvoiceModel.type == type_filter.value)
        rows = q.order_by(InvoiceModel.issue_date, InvoiceModel.invoice_number).all()
        return [_model_to_entity(r) for r in rows]

    def next_funds_release_number(self, project_id: UUID, year: Optional[int] = None) -> str:
        """Generate next sequential funds-release number: FR-YYYY-NNNN.

        year defaults to the current year on the business (Paris) calendar when
        omitted, preserving the existing facture-driven behaviour (UTC's year lags
        it on the night of 1 January). Bank-refund releases pass the
        SOURCE expense's issue_date year instead, so the FR number matches the
        year the expense actually happened (live path and migration backfill
        stay in parity).
        """
        if year is None:
            year = business_today().year
        return self._claim_number(project_id, f"FR-{year}-")

    def get_labor_payments_summary(self, project_id: UUID) -> List[LaborPaymentsMonthRow]:
        """Aggregate paid amounts per (service_month, worker) for type='labor' invoices.

        items is JSONB — summed in Python via the shared items_total rule, same as
        every other spend aggregation in this adapter. worker_name mirrors the
        labor summary precedent (sqlalchemy_labor_entry.py): COALESCE(persons.name,
        workers.name) via an outer join, so a linked worker with no Person still
        resolves to its own name. NULL worker_id (never linked, or SET NULL after
        the linked worker was deleted) rolls into the bucket's unassigned total.
        """
        display_name = func.coalesce(PersonModel.name, WorkerModel.name)
        rows = (
            self._session.query(
                InvoiceModel.service_month,
                InvoiceModel.worker_id,
                display_name.label("worker_name"),
                InvoiceModel.items,
                PaymentMethodModel.is_company_payment,
                PaymentMethodModel.is_personal_payment,
            )
            .outerjoin(WorkerModel, InvoiceModel.worker_id == WorkerModel.id)
            .outerjoin(PersonModel, WorkerModel.person_id == PersonModel.id)
            .outerjoin(PaymentMethodModel, InvoiceModel.payment_method_id == PaymentMethodModel.id)
            .filter(
                InvoiceModel.project_id == project_id,
                InvoiceModel.type == InvoiceType.LABOR.value,
            )
            .all()
        )

        zero = Decimal("0")
        # Per-bucket worker totals: {(year, month) | None: {worker_id: [name, paid, count]}}
        worker_totals: dict = {}
        # Per-bucket unassigned totals: {(year, month) | None: [paid, count]}
        unassigned_totals: dict = {}
        # Per-bucket flagged-method split: {(year, month) | None: [company, personal]}.
        # is_active is deliberately not consulted (mirrors invoice_spend_rules
        # loaders): deactivating a method must not erase spend that happened.
        method_split: dict = {}

        for service_month, worker_id, worker_name, items, is_company, is_personal in rows:
            key = (service_month.year, service_month.month) if service_month is not None else None
            amount = items_total(items)

            split = method_split.setdefault(key, [zero, zero])
            if is_company:
                split[0] += amount
            elif is_personal:
                split[1] += amount

            if worker_id is None:
                bucket = unassigned_totals.setdefault(key, [zero, 0])
                bucket[0] += amount
                bucket[1] += 1
            else:
                per_worker = worker_totals.setdefault(key, {})
                entry = per_worker.setdefault(worker_id, [worker_name, zero, 0])
                entry[1] += amount
                entry[2] += 1

        all_keys = set(worker_totals) | set(unassigned_totals)
        # Most-recent month first; the no-service_month bucket (key=None) always last.
        month_keys = sorted((k for k in all_keys if k is not None), reverse=True)
        ordered_keys = month_keys + ([None] if None in all_keys else [])

        result: List[LaborPaymentsMonthRow] = []
        for key in ordered_keys:
            workers = [
                LaborPaymentsWorkerRow(worker_id=wid, worker_name=name, paid=paid, invoice_count=count)
                for wid, (name, paid, count) in sorted(worker_totals.get(key, {}).items(), key=lambda kv: kv[1][0])
            ]
            u_paid, u_count = unassigned_totals.get(key, [zero, 0])
            company_paid, personal_paid = method_split.get(key, [zero, zero])
            result.append(
                LaborPaymentsMonthRow(
                    year=key[0] if key is not None else None,
                    month=key[1] if key is not None else None,
                    workers=workers,
                    unassigned_paid=u_paid,
                    unassigned_count=u_count,
                    company_paid=company_paid,
                    personal_paid=personal_paid,
                )
            )
        return result

    def delete_by_source_billing_document_id(self, source_doc_id: UUID) -> bool:
        result = (
            self._session.query(InvoiceModel)
            .filter(InvoiceModel.source_billing_document_id == source_doc_id)
            .delete(synchronize_session=False)
        )
        self._session.commit()
        return result > 0

    def find_by_source_billing_document_id(self, source_doc_id: UUID) -> Optional[Invoice]:
        model = (
            self._session.query(InvoiceModel).filter(InvoiceModel.source_billing_document_id == source_doc_id).first()
        )
        return _model_to_entity(model) if model else None

    def find_bank_refund_release(self, source_id: UUID) -> Optional[Invoice]:
        """Return the auto-generated bank-refund release linked to source_id, or None.

        Matches only type == 'released_funds' AND refunds_invoice_id == source_id
        AND is_auto_generated is True — see IInvoiceRepository.find_bank_refund_release.
        """
        model = (
            self._session.query(InvoiceModel)
            .filter(
                InvoiceModel.type == InvoiceType.RELEASED_FUNDS.value,
                InvoiceModel.refunds_invoice_id == source_id,
                InvoiceModel.is_auto_generated.is_(True),
            )
            .first()
        )
        return _model_to_entity(model) if model else None

    def delete_bank_refund_release(self, source_id: UUID) -> None:
        """Delete the auto-generated bank-refund release linked to source_id, if any.

        Matches only type == 'released_funds' AND refunds_invoice_id == source_id
        AND is_auto_generated is True — see IInvoiceRepository.delete_bank_refund_release.
        """
        (
            self._session.query(InvoiceModel)
            .filter(
                InvoiceModel.type == InvoiceType.RELEASED_FUNDS.value,
                InvoiceModel.refunds_invoice_id == source_id,
                InvoiceModel.is_auto_generated.is_(True),
            )
            .delete(synchronize_session=False)
        )
        self._session.commit()

    def sum_funds_released(self, project_id: UUID) -> Decimal:
        """Sum total_amount for all released_funds invoices in a project.

        Cash-advance rows (is_cash_advance) are internal company→person transfers,
        not fund releases into the project, so they are excluded here — mirroring
        sum_funds_released_split, which reports them as its third component.
        items is JSONB — we compute in Python to stay DB-agnostic.
        """
        rows = (
            self._session.query(InvoiceModel)
            .filter(
                InvoiceModel.project_id == project_id,
                InvoiceModel.type == InvoiceType.RELEASED_FUNDS.value,
                InvoiceModel.is_cash_advance.is_(False),
            )
            .all()
        )
        total = Decimal("0")
        for m in rows:
            total += _items_total(m.items)
        return total

    def sum_funds_released_split(self, project_id: UUID) -> tuple[Decimal, Decimal, Decimal]:
        """Split released_funds rows into (company_total, personal_total, cash_advanced_total).

        personal_total: released_funds invoices whose payment_method_id belongs to a
        method flagged is_personal_payment, plus bank-refund releases (refunds_invoice_id
        set) whose method is not flagged is_company_payment — unflagged or NULL included:
        a bank refund repays whoever paid the expense, never the company, so it is
        personal released money whatever method the expense carried. company_total: every
        other released_funds invoice (company-flagged, unflagged, or NULL payment_method_id).
        Soft-deleted (is_active=false) flagged methods still count, mirroring
        sum_company_spent. items is JSONB — computed in Python to stay DB-agnostic.

        cash_advanced_total: rows flagged is_cash_advance — company money handed to a
        person, an internal transfer rather than a release. They are EXCLUDED from
        both company_total and personal_total (whatever their payment method) so no
        purse's "released" grows from a handover; the company purse renders them as
        spend ("incl. X cash advance").

        Invariant: company_total + personal_total == sum_funds_released(project_id).
        """
        zero = Decimal("0")
        return self.sum_funds_released_split_by_projects([project_id]).get(project_id, (zero, zero, zero))

    def sum_funds_released_split_by_projects(
        self, project_ids: List[UUID]
    ) -> dict[UUID, tuple[Decimal, Decimal, Decimal]]:
        """``sum_funds_released_split`` for many projects in one pass (S3-BE-11).

        The per-project method is this one with a single id, so the invoice-list meta and
        the company overview read one rule. Each project is classified with its own
        company's payment methods; a project with no released funds maps to zeros.
        """
        zero = Decimal("0")
        if not project_ids:
            return {}
        company_by_project = _company_by_project(self._session, project_ids)
        company_ids = {cid for cid in company_by_project.values() if cid is not None}
        personal_by_company = load_personal_method_ids(self._session, company_ids)
        company_paid_by_company = load_company_paid_method_ids(self._session, company_ids)

        sums = {pid: [zero, zero, zero] for pid in project_ids}
        rows = (
            self._session.query(InvoiceModel)
            .filter(
                InvoiceModel.project_id.in_(project_ids),
                InvoiceModel.type == InvoiceType.RELEASED_FUNDS.value,
            )
            .all()
        )
        for m in rows:
            company_id = company_by_project.get(m.project_id)
            personal_paid_ids = personal_by_company.get(company_id, set()) if company_id is not None else set()
            company_paid_ids = company_paid_by_company.get(company_id, set()) if company_id is not None else set()
            bucket = sums.setdefault(m.project_id, [zero, zero, zero])
            bucket[_RELEASE_BUCKETS[_release_purse(m, personal_paid_ids, company_paid_ids)]] += _items_total(m.items)
        return {pid: (b[0], b[1], b[2]) for pid, b in sums.items()}

    def sum_funds_released_by_source(self, project_id: UUID) -> dict[tuple[str, str], tuple[Decimal, int]]:
        """The project's releases by source and purse, with counts (S3-BE-11, gate C6).

        ``(source, purse) -> (total, count)``; source = the row's bank-credit kind
        (``client_payments``, ``releases`` for the "Giải ngân" rows typed by a user,
        ``releases_not_bank_money`` for those flagged "Không phải tiền NH" (W3-6),
        ``bank_refunds``), purse = the rule of ``sum_funds_released_split`` (``_release_purse``),
        so the cells of a purse add up to its released total. Cash advances are not releases:
        left out, as from the two released totals.
        """
        zero = Decimal("0")
        company_id = _company_by_project(self._session, [project_id]).get(project_id)
        company_ids = {company_id} if company_id is not None else set()
        personal_paid_ids = load_personal_method_ids(self._session, company_ids).get(company_id, set())
        company_paid_ids = load_company_paid_method_ids(self._session, company_ids).get(company_id, set())
        rows = (
            self._session.query(InvoiceModel)
            .filter(
                InvoiceModel.project_id == project_id,
                InvoiceModel.type == InvoiceType.RELEASED_FUNDS.value,
                InvoiceModel.is_cash_advance.is_(False),
            )
            .all()
        )
        out: dict[tuple[str, str], tuple[Decimal, int]] = {}
        for m in rows:
            entity = _model_to_entity(m)
            kind = entity.bank_credit_kind
            if kind is None:
                continue
            source = _RELEASE_SOURCES[kind]
            if kind == BankCreditKind.MANUAL and entity.is_not_bank_money:
                source = money_flow_rules.RELEASES_NOT_BANK_MONEY
            key = (source, _release_purse(m, personal_paid_ids, company_paid_ids))
            total, count = out.get(key, (zero, 0))
            out[key] = (total + _items_total(m.items), count + 1)
        return out

    def count_cash_advances(self, project_id: UUID) -> int:
        """The project's cash advances, counted (S3-BE-11, the money flow): the released_funds
        rows flagged ``is_cash_advance``, the rows ``sum_funds_released_split`` adds up into
        ``cash_advanced_total``."""
        return int(
            self._session.query(func.count(InvoiceModel.id))
            .filter(
                InvoiceModel.project_id == project_id,
                InvoiceModel.type == InvoiceType.RELEASED_FUNDS.value,
                InvoiceModel.is_cash_advance.is_(True),
            )
            .scalar()
            or 0
        )

    def sum_spent_split(self, project_id: UUID) -> tuple[Decimal, Decimal]:
        """Compute (company_spent_total, personal_spent_total) in a single scan.

        Merges the sum_company_spent and sum_personal_spent rules clause-by-clause
        over one query of the project's non-released_funds invoices instead of two
        (each method previously issued its own identical scan). Each bucket keeps
        its own independent rule set and floor-at-0 exactly as documented on
        sum_company_spent / sum_personal_spent — see those docstrings for the
        full per-bucket rules (refund-nets-down, is_active ignored, etc.).
        """
        zero = Decimal("0")
        return self.sum_spent_split_by_projects([project_id]).get(project_id, (zero, zero))

    def sum_spent_split_by_projects(self, project_ids: List[UUID]) -> dict[UUID, tuple[Decimal, Decimal]]:
        """``sum_spent_split`` for many projects in one pass (S3-BE-11).

        The per-project method is this one with a single id. Same clauses per row, each
        project with its own company's payment methods, each bucket floored at 0 per project.
        """
        zero = Decimal("0")
        if not project_ids:
            return {}
        company_by_project = _company_by_project(self._session, project_ids)
        company_ids = {cid for cid in company_by_project.values() if cid is not None}
        company_paid_by_company = load_company_paid_method_ids(self._session, company_ids)
        personal_by_company = load_personal_method_ids(self._session, company_ids)

        sums = {pid: [zero, zero] for pid in project_ids}
        rows = (
            self._session.query(InvoiceModel)
            .filter(
                InvoiceModel.project_id.in_(project_ids),
                InvoiceModel.type != InvoiceType.RELEASED_FUNDS.value,
            )
            .all()
        )
        for m in rows:
            company_id = company_by_project.get(m.project_id)
            company_paid_ids = company_paid_by_company.get(company_id, set()) if company_id is not None else set()
            personal_paid_ids = personal_by_company.get(company_id, set()) if company_id is not None else set()
            bucket = sums.setdefault(m.project_id, [zero, zero])
            # Company bucket: same predicate as sum_company_spent's is_company_paid gate.
            if is_company_paid(
                payment_method_id=m.payment_method_id,
                refundable_status=m.refundable_status,
                refunded_by=m.refunded_by,
                company_paid_ids=company_paid_ids,
            ):
                bucket[0] += _items_total(m.items)

            # Personal bucket: same predicate as sum_personal_spent (personal-flagged
            # method, excluding company-reimbursed rows; bank-only refunds still count).
            if _in_personal_bucket(m, personal_paid_ids):
                bucket[1] += _items_total(m.items)

        # Never report a negative spent total; refunds can exceed spend per bucket.
        return {pid: (max(b[0], zero), max(b[1], zero)) for pid, b in sums.items()}

    def personal_spend_rows_by_projects(self, project_ids: List[UUID]) -> dict[UUID, list[dict]]:
        """The rows behind the personal bucket of ``sum_spent_split_by_projects``, per project.

        Read only, for the company page's list "Chi bằng tiền cá nhân": the same scan and the
        same predicate (``_in_personal_bucket``), so the amounts of a project's rows add up to
        its personal total before the floor at 0. A credit note paid out through a personal
        method is a row with a negative amount. Projects without such a row are absent.
        """
        if not project_ids:
            return {}
        company_by_project = _company_by_project(self._session, project_ids)
        company_ids = {cid for cid in company_by_project.values() if cid is not None}
        personal_by_company = load_personal_method_ids(self._session, company_ids)
        rows = (
            self._session.query(InvoiceModel)
            .filter(
                InvoiceModel.project_id.in_(project_ids),
                InvoiceModel.type != InvoiceType.RELEASED_FUNDS.value,
            )
            .all()
        )
        out: dict[UUID, list[dict]] = {}
        for m in rows:
            company_id = company_by_project.get(m.project_id)
            personal_paid_ids = personal_by_company.get(company_id, set()) if company_id is not None else set()
            if not _in_personal_bucket(m, personal_paid_ids):
                continue
            out.setdefault(m.project_id, []).append(
                {
                    "id": m.id,
                    "invoice_number": m.invoice_number,
                    "type": m.type,
                    "issue_date": m.issue_date,
                    "recipient_name": m.recipient_name,
                    "payment_method_label": m.payment_method_label,
                    "refundable_status": m.refundable_status,
                    "refunded_by": m.refunded_by,
                    "amount": _items_total(m.items),
                }
            )
        return out

    def sum_spent_by_purse_and_type(self, project_id: UUID) -> dict[str, dict]:
        """Spend of one project by purse and by kind, in one scan (S3-BE-11).

        Each non-released_funds invoice goes to the purse ``spend_purse`` gives it (the
        projects reader's split: company, personal, or no purse). An expense adds to its
        own kind and counts once; a credit note (type ``return``) nets the kind of the
        invoice it refunds or is applied to (else materials_services), counts in no kind,
        and is listed under ``credit_notes`` (the web's "Chi theo loại" and unassigned
        rules). Answer: ``{purse: {"by_type": {kind: (total, count)}, "credit_notes":
        (total, count)}}``, signed, no floor: the caller floors the purse total.
        """
        zero = Decimal("0")
        company_id = _company_by_project(self._session, [project_id]).get(project_id)
        company_ids = {company_id} if company_id is not None else set()
        company_paid_ids = load_company_paid_method_ids(self._session, company_ids).get(company_id, set())
        personal_ids = load_personal_method_ids(self._session, company_ids).get(company_id, set())
        out: dict[str, dict] = {
            purse: {"by_type": {kind: (zero, 0) for kind in SPEND_TYPES}, "credit_notes": (zero, 0)}
            for purse in SPEND_PURSES
        }
        rows = (
            self._session.query(
                InvoiceModel.id,
                InvoiceModel.type,
                InvoiceModel.items,
                InvoiceModel.payment_method_id,
                InvoiceModel.refundable_status,
                InvoiceModel.refunded_by,
                InvoiceModel.refunds_invoice_id,
                InvoiceModel.applied_to_invoice_id,
            )
            .filter(
                InvoiceModel.project_id == project_id,
                InvoiceModel.type != InvoiceType.RELEASED_FUNDS.value,
            )
            .all()
        )
        type_by_id = {row.id: row.type for row in rows}
        for row in rows:
            purse = out[
                spend_purse(
                    payment_method_id=row.payment_method_id,
                    refundable_status=row.refundable_status,
                    refunded_by=row.refunded_by,
                    company_paid_ids=company_paid_ids,
                    personal_ids=personal_ids,
                )
            ]
            amount = items_total(row.items)
            if row.type == InvoiceType.RETURN.value:
                source = row.refunds_invoice_id or row.applied_to_invoice_id
                kind = type_by_id.get(source) if source is not None else None
                if kind not in SPEND_TYPES:
                    kind = InvoiceType.MATERIALS_SERVICES.value
                total, count = purse["by_type"][kind]
                purse["by_type"][kind] = (total + amount, count)
                notes_total, notes_count = purse["credit_notes"]
                purse["credit_notes"] = (notes_total + amount, notes_count + 1)
            else:
                total, count = purse["by_type"].get(row.type, (zero, 0))
                purse["by_type"][row.type] = (total + amount, count + 1)
        return out

    def sum_company_spent(self, project_id: UUID) -> Decimal:
        """Sum amounts the company spent (net) directly on a project.

        Counts any non-released_funds invoice where either:
          - refundable_status == 'refunded' AND refunded_by is 'company' or NULL
            (the company itself reimbursed the expense, alone or with the bank —
            'bank' rows are refunded by the bank to the payer, not company spend;
            NULL refunded_by is legacy and counts as company), OR
          - payment_method_id belongs to a method flagged is_company_payment
            (invoice was paid directly with company funds, any non-released_funds type).

        Refund-type invoices follow the SAME company-payment rule: a refund the
        company itself issues (paid via a company-flagged method) carries negative
        line amounts, so it nets the total DOWN — the company got that money back.
        A supplier refund (no company-flagged method) fails the is_company_paid
        gate and is ignored here; it only affects the signed total-expenses figure
        computed elsewhere.

        The result is floored at 0: company refunds can exceed what the company
        spent (e.g. a refund of a client-fronted expense that was never counted
        here), but a negative "spent by company" is meaningless for the KPI.

        Soft-deleted (is_active=false) company-payment methods still count — the
        expense occurred and should not vanish from the total if a method is later
        deactivated.  items is JSONB — we compute in Python to stay DB-agnostic.

        Thin delegate over sum_spent_split, which computes both buckets in one scan.
        """
        company_total, _ = self.sum_spent_split(project_id)
        return company_total

    def sum_personal_spent(self, project_id: UUID) -> Decimal:
        """Sum amounts spent personally (out-of-pocket, non-company) on a project.

        Counts non-released_funds invoices paid via a method flagged
        is_personal_payment, EXCLUDING rows where the company already reimbursed
        the expense (refundable_status == 'refunded' AND refunded_by is 'company',
        'both', or NULL; NULL is legacy, same convention as sum_company_spent). Rows
        refunded by the bank alone still count — their bank refund is a release into
        this same purse, so the spend must stay here to balance it.

        Refund-type invoices follow the same personal-payment gate: a refund paid
        out via a personal-flagged method carries negative line amounts, so it
        nets the total down. Result is floored at 0.

        Soft-deleted (is_active=false) personal-payment methods still count — the
        expense occurred and should not vanish from the total if a method is later
        deactivated. items is JSONB — computed in Python to stay DB-agnostic.

        Thin delegate over sum_spent_split, which computes both buckets in one scan.
        """
        _, personal_total = self.sum_spent_split(project_id)
        return personal_total

    def sum_refunds_for_source(self, source_id: UUID, exclude_invoice_id: "UUID | None" = None) -> Decimal:
        """Sum total_amount of all refund invoices linked to source_id.

        Only counts invoices of type 'refund' whose refunds_invoice_id == source_id.
        When exclude_invoice_id is provided, that invoice's own row is excluded
        from the sum — used on update to avoid self-double-counting.
        items is JSONB — computed in Python to stay DB-agnostic.
        """
        query = self._session.query(InvoiceModel).filter(
            InvoiceModel.type == InvoiceType.RETURN.value,
            InvoiceModel.refunds_invoice_id == source_id,
        )
        if exclude_invoice_id is not None:
            query = query.filter(InvoiceModel.id != exclude_invoice_id)
        rows = query.all()
        total = Decimal("0")
        for m in rows:
            total += _items_total(m.items)
        return total

    def sum_applied_for_target(self, target_id: UUID, exclude_invoice_id: "UUID | None" = None) -> Decimal:
        """Sum total_amount of all avoir return invoices applied to target_id.

        Only counts invoices of type 'return' whose applied_to_invoice_id == target_id.
        When exclude_invoice_id is provided, that invoice's own row is excluded from the
        sum — used on update to avoid self-double-counting.
        items is JSONB — computed in Python to stay DB-agnostic.
        """
        query = self._session.query(InvoiceModel).filter(
            InvoiceModel.type == InvoiceType.RETURN.value,
            InvoiceModel.applied_to_invoice_id == target_id,
        )
        if exclude_invoice_id is not None:
            query = query.filter(InvoiceModel.id != exclude_invoice_id)
        rows = query.all()
        total = Decimal("0")
        for m in rows:
            total += _items_total(m.items)
        return total

    def applied_return_summaries(self, invoice_ids: list[UUID]) -> dict[UUID, list[dict]]:
        """Return {target_invoice_id: [{"invoice_number": str, "total_amount": float}, ...]}.

        Reverse lookup powering 'paid_with_returns': for each id in invoice_ids, the
        avoir return invoices whose applied_to_invoice_id points at it. Single batch
        query (one IN clause) regardless of page size; short-circuits on empty input to
        avoid emitting an invalid ``IN ()`` clause.
        """
        if not invoice_ids:
            return {}
        rows = (
            self._session.query(
                InvoiceModel.applied_to_invoice_id,
                InvoiceModel.invoice_number,
                InvoiceModel.items,
            )
            .filter(
                InvoiceModel.type == InvoiceType.RETURN.value,
                InvoiceModel.applied_to_invoice_id.in_(invoice_ids),
            )
            .all()
        )
        result: dict[UUID, list[dict]] = {}
        for target_id, invoice_number, items in rows:
            result.setdefault(target_id, []).append(
                {"invoice_number": invoice_number, "total_amount": money(_items_total(items))}
            )
        return result

    def refund_source_ids(self, source_ids: list[UUID]) -> set[UUID]:
        """Return the subset of source_ids that have ≥1 linked CASH refund invoice.

        Avoir-settled returns are excluded: an avoir is a credit note applied to
        another invoice (applied_to_invoice_id), so no money came back and the
        expense is not "refunded by bank". Only cash returns count. Legacy rows
        predate settled_via and carry NULL — those are cash, hence the explicit
        NULL branch (``settled_via != 'avoir'`` alone would drop them, since SQL
        comparisons against NULL yield NULL, not TRUE).

        Single DISTINCT query over refunds_invoice_id; short-circuits on empty
        input to avoid emitting an invalid ``IN ()`` clause.
        """
        if not source_ids:
            return set()
        rows = (
            self._session.query(InvoiceModel.refunds_invoice_id)
            .filter(
                InvoiceModel.type == InvoiceType.RETURN.value,
                InvoiceModel.refunds_invoice_id.in_(source_ids),
                or_(
                    InvoiceModel.settled_via.is_(None),
                    InvoiceModel.settled_via != SettledVia.AVOIR.value,
                ),
            )
            .distinct()
            .all()
        )
        return {r[0] for r in rows if r[0] is not None}

    def bank_refund_release_numbers(self, source_ids: list[UUID]) -> dict[UUID, str]:
        """Return {source_id: invoice_number} for auto-generated bank-refund releases.

        Single query over (refunds_invoice_id, invoice_number) filtered to
        type == 'released_funds' AND is_auto_generated IS TRUE; short-circuits
        on empty input to avoid emitting an invalid ``IN ()`` clause. The
        partial unique index on refunds_invoice_id (uq_invoices_bank_refund_release)
        guarantees at most one release per source, so no DISTINCT is needed.
        """
        if not source_ids:
            return {}
        rows = (
            self._session.query(InvoiceModel.refunds_invoice_id, InvoiceModel.invoice_number)
            .filter(
                InvoiceModel.type == InvoiceType.RELEASED_FUNDS.value,
                InvoiceModel.is_auto_generated.is_(True),
                InvoiceModel.refunds_invoice_id.in_(source_ids),
            )
            .all()
        )
        return {source_id: number for source_id, number in rows if source_id is not None}

    def list_materials_services_by_companies(
        self,
        company_ids: list[UUID],
        refundable: Optional[bool],
        limit: int,
        offset: int,
        all_companies: bool = False,
        search: Optional[str] = None,
        channel: Optional[str] = None,
        refundable_status: Optional[str] = None,
        project_id: Optional[UUID] = None,
    ) -> tuple[list[dict], int]:
        """Return paginated materials_services invoices across all projects of given companies.

        ``channel`` (refundable=True only) narrows to what one refund channel still owes:
        'company' = status refundable/refund_pending, or refunded by the bank alone;
        'bank' = refunded_by neither 'bank' nor 'both' (the dashboard's "remboursable ·
        banque"). ``project_id`` narrows to one project.

        Single JOIN to projects avoids N+1 for project_name. Filters by company ownership
        and invoice type; optionally filters by refundable_status presence.

        all_companies=True bypasses the company_id filter (superadmin view).
        """
        from app.infrastructure.adapters.project_label_sql import project_label_expr
        from app.infrastructure.database.models.company import CompanyModel
        from app.infrastructure.database.models.project import ProjectModel

        # Name first, site address second (project_label); the address also goes out on its own.
        query = (
            self._session.query(
                InvoiceModel,
                project_label_expr(ProjectModel).label("project_name"),
                ProjectModel.company_id.label("company_id"),
                CompanyModel.legal_name.label("company_name"),
                ProjectModel.address.label("project_address"),
            )
            .join(ProjectModel, InvoiceModel.project_id == ProjectModel.id)
            .outerjoin(CompanyModel, CompanyModel.id == ProjectModel.company_id)
            .filter(
                InvoiceModel.type == InvoiceType.MATERIALS_SERVICES.value,
                # Always require a company — projects with no company are excluded
                # from cross-company expense tracking regardless of caller scope.
                ProjectModel.company_id.isnot(None),
            )
        )

        if not all_companies:
            query = query.filter(ProjectModel.company_id.in_(company_ids))

        if project_id is not None:
            query = query.filter(InvoiceModel.project_id == project_id)

        if refundable is True:
            query = query.filter(InvoiceModel.refundable_status.isnot(None))
            if channel is not None:
                query = query.filter(_refund_channel_clause(channel))
        elif refundable is False:
            # Candidates for "Add refundable expense": not tracked yet, and not
            # paid with a company payment method of the project's company — the
            # company paid those itself, so SetInvoiceRefundableStatusUseCase
            # refuses to track them and offering them is a dead end.
            from app.infrastructure.database.models.payment_method import PaymentMethodModel

            query = query.outerjoin(
                PaymentMethodModel,
                and_(
                    InvoiceModel.payment_method_id == PaymentMethodModel.id,
                    PaymentMethodModel.company_id == ProjectModel.company_id,
                ),
            ).filter(
                InvoiceModel.refundable_status.is_(None),
                or_(PaymentMethodModel.id.is_(None), PaymentMethodModel.is_company_payment.isnot(True)),
            )

        if refundable_status:
            query = query.filter(InvoiceModel.refundable_status == refundable_status)

        if search:
            # Before count and paging, so a search reaches expenses past the loaded
            # page. Accent- and case-insensitive, and also matches the project's
            # address and who paid (the payment method).
            pattern = folded_like_pattern(search)
            query = query.filter(
                or_(
                    folded(InvoiceModel.invoice_number).like(pattern, escape="\\"),
                    folded(InvoiceModel.recipient_name).like(pattern, escape="\\"),
                    folded(ProjectModel.name).like(pattern, escape="\\"),
                    folded(ProjectModel.address).like(pattern, escape="\\"),
                    folded(InvoiceModel.payment_method_label).like(pattern, escape="\\"),
                )
            )

        total: int = query.count()

        rows = (
            query.order_by(InvoiceModel.issue_date.desc(), InvoiceModel.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        # Collect invoice ids from this page so we can batch-load their attachments
        # in a single query, avoiding N+1 round-trips.
        page_invoice_ids = [row[0].id for row in rows]

        # Build a {invoice_id -> [attachment dict, ...]} map. Newest-first with an
        # id tiebreaker — mirrors the per-invoice attachments endpoint so the same
        # invoice lists files in the same order on every surface.
        from app.infrastructure.database.models.invoice_attachment import InvoiceAttachmentModel

        attachments_by_invoice: dict = {}
        if page_invoice_ids:
            att_rows = (
                self._session.query(InvoiceAttachmentModel)
                .filter(InvoiceAttachmentModel.invoice_id.in_(page_invoice_ids))
                .order_by(
                    InvoiceAttachmentModel.uploaded_at.desc(),
                    InvoiceAttachmentModel.id.desc(),
                )
                .all()
            )
            for att in att_rows:
                key = att.invoice_id
                attachments_by_invoice.setdefault(key, []).append(
                    {
                        "id": str(att.id),
                        "filename": att.filename,
                        "mime_type": att.mime_type,
                        "size_bytes": att.size_bytes,
                    }
                )

        result = []
        for inv_model, project_name, company_id, company_name, project_address in rows:
            entity = _model_to_entity(inv_model)
            result.append(
                {
                    "id": str(entity.id),
                    "project_id": str(entity.project_id),
                    "project_name": project_name,
                    "company_id": str(company_id) if company_id else None,
                    "company_name": company_name,
                    "project_address": project_address,
                    "payment_method_id": str(entity.payment_method_id) if entity.payment_method_id else None,
                    "payment_method_label": entity.payment_method_label,
                    "invoice_number": entity.invoice_number,
                    "recipient_name": entity.recipient_name,
                    "issue_date": entity.issue_date.isoformat(),
                    "total_amount": money(entity.total_amount),
                    "refundable_status": entity.refundable_status,
                    "refunded_by": entity.refunded_by,
                    "attachments": attachments_by_invoice.get(inv_model.id, []),
                }
            )
        return result, total

    def materials_services_refund_summary(
        self,
        company_ids: list[UUID],
        all_companies: bool = False,
        project_id: Optional[UUID] = None,
    ) -> dict:
        """Aggregate refund totals over the FULL materials_services filter set.

        Mirrors the exact company-scope/type filters of list_materials_services_by_companies
        (type=materials_services, ProjectModel.company_id.isnot(None), company scope,
        refundable_status.isnot(None)) but is not paginated — it sums over every matching
        invoice, not just one page.

        Line-total math mirrors InvoiceItem.total (Invoice.total_amount): sum of
        quantity * unit_price * (1 + vat_rate/100), computed in Decimal since items
        are stored as JSONB and cannot be summed in SQL portably.

        Returns floats keyed:
          refundable_amount    — what the company still owes the payer: status in
                                 ('refundable', 'refund_pending'), plus expenses refunded
                                 by the bank alone (refunded_by == 'bank'), which settles
                                 only the bank channel. Same rule as the Expense page's
                                 "Refundable · company" line.
          refunded_total       — status == 'refunded'
          refunded_by_company  — refunded AND company involved (refunded_by IS NULL,
                                 'company' or 'both'); 'both' rows count in full here
                                 AND in refunded_by_bank, so the two can exceed
                                 refunded_total — subtract refunded_by_both for
                                 exclusive figures.
          refunded_by_bank     — refunded AND bank involved ('bank' or 'both')
          refunded_by_both     — refunded AND refunded_by == 'both' (the overlap)
          bank_outstanding     — what the bank still owes: any tracked status whose
                                 refunded_by is neither 'bank' nor 'both' (the
                                 dashboard's "remboursable · banque"). Overlaps
                                 refundable_amount; never add the two.
          flagged_total        — every tracked expense once (refunded ones included): the base
                                 box "{n} khoản cần hoàn" of the refunds diagram (gate C7). Per
                                 lane, waiting + done = flagged: refundable_amount +
                                 refunded_by_company, bank_outstanding + refunded_by_bank.
        and the counts (ints) of the rows behind five of them (gate C7): refundable_count,
        bank_outstanding_count, refunded_by_company_count, refunded_by_bank_count,
        flagged_count. ``project_id`` narrows every figure to one project.
        """
        from app.infrastructure.database.models.project import ProjectModel

        query = (
            self._session.query(
                InvoiceModel.refundable_status,
                InvoiceModel.refunded_by,
                InvoiceModel.items,
            )
            .join(ProjectModel, InvoiceModel.project_id == ProjectModel.id)
            .filter(
                InvoiceModel.type == InvoiceType.MATERIALS_SERVICES.value,
                ProjectModel.company_id.isnot(None),
                InvoiceModel.refundable_status.isnot(None),
            )
        )
        if not all_companies:
            query = query.filter(ProjectModel.company_id.in_(company_ids))
        if project_id is not None:
            query = query.filter(InvoiceModel.project_id == project_id)

        refundable_amount = Decimal("0")
        bank_outstanding = Decimal("0")
        refunded_total = Decimal("0")
        refunded_by_company = Decimal("0")
        refunded_by_bank = Decimal("0")
        refunded_by_both = Decimal("0")
        flagged_total = Decimal("0")
        # Gate C7: how many rows make each figure the diagram prints.
        counts = {"refundable": 0, "bank_outstanding": 0, "refunded_by_company": 0, "refunded_by_bank": 0}

        rows = query.all()
        for status, refunded_by, items in rows:
            row_total = _items_total(items)
            flagged_total += row_total
            # The two lanes: one shared rule (app.domain.invoice.refund_channels), also read
            # by the company overview. A bank-only refund repays the payer; the company
            # still owes it.
            if bank_still_owes(status, refunded_by):
                bank_outstanding += row_total
                counts["bank_outstanding"] += 1
            if company_still_owes(status, refunded_by):
                refundable_amount += row_total
                counts["refundable"] += 1

            if status == RefundableStatus.REFUNDED.value:
                refunded_total += row_total
                # Involvement buckets: 'both' rows land in company AND bank
                # (per-source amounts are not tracked), plus the overlap bucket.
                if refunded_by in ("bank", "both"):
                    refunded_by_bank += row_total
                    counts["refunded_by_bank"] += 1
                if refunded_by in (None, "company", "both"):
                    refunded_by_company += row_total
                    counts["refunded_by_company"] += 1
                if refunded_by == "both":
                    refunded_by_both += row_total

        return {
            "refundable_amount": money(refundable_amount),
            "refunded_total": money(refunded_total),
            "refunded_by_company": money(refunded_by_company),
            "refunded_by_bank": money(refunded_by_bank),
            "refunded_by_both": money(refunded_by_both),
            "bank_outstanding": money(bank_outstanding),
            "refundable_count": counts["refundable"],
            "bank_outstanding_count": counts["bank_outstanding"],
            "refunded_by_company_count": counts["refunded_by_company"],
            "refunded_by_bank_count": counts["refunded_by_bank"],
            "flagged_total": money(flagged_total),
            "flagged_count": len(rows),
        }

    def materials_services_refund_by_projects(self, project_ids: List[UUID]) -> dict[UUID, RefundLanes]:
        """The two refund lanes per project, amounts and counts (S3-BE-11).

        Same rows as ``materials_services_refund_summary`` (tracked materials and services
        expenses of projects that have a company), grouped by project. Each row is put in a
        lane by the SQL clause of the list filter ``channel=company|bank``
        (``_refund_channel_clause``), so a tile's count is the ``total`` of the list it opens;
        ``app.domain.invoice.refund_channels`` states the same rule in Python for the summary.
        Every id maps to its ``RefundLanes``, zeros when nothing waits. The two lanes are
        never added.
        """
        from app.infrastructure.database.models.project import ProjectModel

        out: dict[UUID, RefundLanes] = {pid: RefundLanes() for pid in project_ids}
        if not project_ids:
            return out
        rows = (
            self._session.query(
                InvoiceModel.project_id,
                case((_refund_channel_clause("company"), True), else_=False),
                case((_refund_channel_clause("bank"), True), else_=False),
                InvoiceModel.items,
            )
            .join(ProjectModel, InvoiceModel.project_id == ProjectModel.id)
            .filter(
                InvoiceModel.project_id.in_(project_ids),
                InvoiceModel.type == InvoiceType.MATERIALS_SERVICES.value,
                ProjectModel.company_id.isnot(None),
                InvoiceModel.refundable_status.isnot(None),
            )
            .all()
        )
        for project_id, owes_company, owes_bank, items in rows:
            out.setdefault(project_id, RefundLanes()).add_to_lanes(
                bool(owes_company), bool(owes_bank), _items_total(items)
            )
        return out

    def next_invoice_number(self, project_id: UUID) -> str:
        """Generate next sequential invoice number: PREFIX-YYYY-NNNN.

        Reads the project's custom invoice_prefix (falls back to "INV").
        """
        from app.infrastructure.database.models.project import ProjectModel

        project_row = self._session.query(ProjectModel.invoice_prefix).filter_by(id=project_id).first()
        tag = project_row[0] if project_row and project_row[0] else "INV"

        year = business_today().year  # the Paris year, not UTC's
        return self._claim_number(project_id, f"{tag}-{year}-")

    def _claim_number(self, project_id: UUID, prefix: str) -> str:
        """Claim the next number for `prefix` from the project's persisted counter.

        One upsert on invoice_number_counters, inside the caller's transaction:
        concurrent claims serialize on the row (Postgres row lock until commit),
        and a deleted number is never handed out again. The stored counter is
        never allowed to fall behind the highest number already in use (rows
        from before the counter existed, or a prefix reused later), compared
        numerically so NNNN past 9999 still sorts right.
        """
        rows = (
            self._session.query(InvoiceModel.invoice_number)
            .filter(InvoiceModel.project_id == project_id, InvoiceModel.invoice_number.like(f"{prefix}%"))
            .all()
        )
        suffixes = [r[0][len(prefix) :] for r in rows]
        highest = max((int(s) for s in suffixes if s.isdigit()), default=0)

        dialect = self._session.get_bind().dialect.name
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert

        counter = InvoiceNumberCounterModel.__table__
        stmt = insert(counter).values(project_id=project_id, prefix=prefix, next_value=highest + 2)
        # On conflict the claim is max(stored next_value, highest in use + 1).
        floor = stmt.excluded.next_value - 1
        stmt = stmt.on_conflict_do_update(
            index_elements=["project_id", "prefix"],
            set_={"next_value": case((counter.c.next_value > floor, counter.c.next_value), else_=floor) + 1},
        ).returning(counter.c.next_value)
        claimed = self._session.execute(stmt).scalar_one() - 1
        return f"{prefix}{claimed:04d}"
