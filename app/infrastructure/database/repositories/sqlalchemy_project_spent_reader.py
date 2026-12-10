"""SQLAlchemy adapter implementing ProjectSpentReaderPort.

Aggregates project spend, split by funding source:

    labor_unpaid(project) = Σ over (worker, month) of max(0, accrued_wm − paid_wm)
    total(project)        = labor_paid + labor_unpaid
                            + Σ(invoice totals except released_funds and labor)
    invoiced(project)     = Σ(invoice totals except released_funds)
    by_credits(project)   = Σ(invoice totals funded with company money, except released_funds)
    personal(project)     = Σ(invoice totals paid with a personal-flagged method and not
                              reimbursed by the company, except released_funds)
    unassigned(project)   = Σ(every other invoice total except released_funds: no payment
                              method, or a method flagged neither company nor personal)

The three-way split is the Expense page's purse rule (``sum_spent_split``): an expense lands
in the personal purse only when its method says so. Folding "no purse" spend into personal
made the projects card read a different personal figure from the Expense page and Overview.

Labor is accrued from attendance entries and settled by labor-type invoices. Those invoices
say *who paid* rather than adding cost, so they are excluded from ``total`` — counting the
accrual and the payment would bill the same work twice. They still classify into
by_credits/personal, because that money really did leave someone's account.

What is owed is owed **per worker and per month** (the owner's wages rule: each month stands
alone). Paying one worker twice over never settles another worker's days, and a month paid
too much never settles another month of the same worker, so each (worker, month) shortfall
is floored at zero on its own and the shortfalls are summed. Attendance belongs to the
calendar month of its date; a payment belongs to its ``service_month``. A labor invoice with
no ``worker_id``, or with a worker but no ``service_month``, settles nothing — there is no
month of anyone's to credit it to (the web labor page lists it to be given a month; the
mobile wages card counts it as paid without settling a month) — so it raises
``labor_paid`` and ``total`` without reducing what anyone is owed. ``labor_unpaid``
therefore no longer equals ``labor_accrued − labor_paid``; that difference is exactly the
money paid out beyond, or beside, what was logged.

Invariant: ``by_credits + personal + unassigned + labor_unpaid == total``.

``invoiced`` is the same ledger the invoice list adds up client-side: every spend invoice
plus every credit note, and nothing accrued. It sits alongside ``total`` rather than
replacing it, because the two answer different questions — what the project has been
billed, versus what the work has cost including wages nobody has paid yet.

Labor cost uses the effective_cost expression shared with the labor summary endpoints:
  - shift_type IS NULL  → 0 (supplement-only rows contribute no cost)
  - shift_type = 'half' → daily_rate * 0.5
  - shift_type = 'overtime' → daily_rate * 1.5
  - else               → daily_rate * 1.0
  - amount_override coalesced over the computed value
plus the bonus days earned by banked supplement hours, priced per calendar month as the
labor summary prices them, so ``labor_accrued`` equals the labor summary's total cost.

``daily_rate`` there is the rate in force on the entry's own date — the worker's latest
rate change effective on or before that date, falling back to the worker's base rate.
A back-dated rate change therefore moves this total exactly as it moves attendance and
salary figures, instead of leaving spend on the base rate.

Invoice totals go through the shared ``items_total`` (TTC) and ``is_company_paid`` rules so
this breakdown always agrees with the Expense-page KPIs — same helpers, same numbers.
Computed in Python because JSONB item arithmetic varies by dialect.

Refund invoices carry negative line items and net down both totals automatically.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy import Numeric, cast, case as sa_case, func, select
from sqlalchemy.orm import Session

from app.application.projects.ports import ProjectSpent, ProjectSpentReaderPort
from app.domain.labor.banked_hours_bonus import bonus_for_banked_hours
from app.infrastructure.adapters.sqlalchemy_labor_entry import bonus_rates_by_worker_month
from app.infrastructure.database.invoice_spend_rules import (
    items_total,
    load_company_paid_method_ids,
    load_personal_method_ids,
    spend_purse,
)
from app.infrastructure.database.models.invoice import InvoiceModel
from app.infrastructure.database.models.labor_entry import LaborEntryModel
from app.infrastructure.database.models.project import ProjectModel
from app.infrastructure.database.models.worker import WorkerModel
from app.infrastructure.database.models.worker_rate_change import WorkerRateChangeModel

# A worker's month: (worker id, (year, month)).
_WorkerMonth = tuple[UUID, tuple[int, int]]


class SqlAlchemyProjectSpentReader(ProjectSpentReaderPort):
    """Batch-reads labor + invoice totals for a list of project UUIDs."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def sum_spent_by_projects(self, project_ids: list[UUID]) -> dict[UUID, ProjectSpent]:
        """Return {project_id: ProjectSpent} for each id; missing projects map to zero."""
        if not project_ids:
            return {}

        zero = Decimal("0")
        # Labor is reconciled per worker and per month (each month's wages stand alone), so
        # both sides are keyed by (worker id, (year, month)). Labor invoices that name no
        # worker or no service month settle no month and live in their own bucket.
        accrued_by_month: dict[UUID, dict[_WorkerMonth, Decimal]] = {pid: {} for pid in project_ids}
        paid_by_month: dict[UUID, dict[_WorkerMonth, Decimal]] = {pid: {} for pid in project_ids}
        labor_paid_settling_no_month: dict[UUID, Decimal] = {pid: zero for pid in project_ids}
        non_labor_invoices: dict[UUID, Decimal] = {pid: zero for pid in project_ids}
        credits: dict[UUID, Decimal] = {pid: zero for pid in project_ids}
        personal: dict[UUID, Decimal] = {pid: zero for pid in project_ids}
        personal_by_type: dict[UUID, dict[str, Decimal]] = {pid: {} for pid in project_ids}
        unassigned: dict[UUID, Decimal] = {pid: zero for pid in project_ids}
        unassigned_by_type: dict[UUID, dict[str, Decimal]] = {pid: {} for pid in project_ids}

        # ------------------------------------------------------------------
        # Query 1: labor cost grouped by project_id
        # labor_entries has no project_id column; must join via workers.
        # Same effective_cost case expression as the labor summary rollups.
        # ------------------------------------------------------------------
        shift_multiplier = sa_case(
            (LaborEntryModel.shift_type == "half", Decimal("0.5")),
            (LaborEntryModel.shift_type == "overtime", Decimal("1.5")),
            else_=Decimal("1.0"),
        )
        # The rate in force on the entry's own date: the rate-change row with the greatest
        # effective_date <= that date, else the worker's base rate. Correlated scalar
        # subqueries are excluded from GROUP BY, so grouping stays on project, worker and month.
        # Mirrors get_summary in sqlalchemy_labor_entry.py — the two must agree or a
        # back-dated raise moves salaries without moving project spend.
        eff_rate = func.coalesce(
            select(WorkerRateChangeModel.daily_rate)
            .where(WorkerRateChangeModel.worker_id == LaborEntryModel.worker_id)
            .where(WorkerRateChangeModel.effective_date <= LaborEntryModel.date)
            .where(WorkerRateChangeModel.daily_rate > 0)
            .order_by(WorkerRateChangeModel.effective_date.desc())
            .limit(1)
            .correlate(LaborEntryModel, WorkerModel)
            .scalar_subquery(),
            WorkerModel.daily_rate,
        )
        shift_cost = func.coalesce(
            LaborEntryModel.amount_override,
            # Each entry rounded to the cent, as LaborEntry.effective_cost does.
            func.round(cast(eff_rate * shift_multiplier, Numeric(14, 4)), 2),
        )
        effective_cost = sa_case(
            (LaborEntryModel.shift_type.is_(None), 0),
            else_=shift_cost,
        )

        # Attendance belongs to the calendar month of its date, as in the labor summary.
        year_expr = func.extract("year", LaborEntryModel.date)
        month_expr = func.extract("month", LaborEntryModel.date)
        labor_rows = (
            self._session.query(
                WorkerModel.project_id.label("project_id"),
                WorkerModel.id.label("worker_id"),
                year_expr.label("year"),
                month_expr.label("month"),
                func.sum(effective_cost).label("labor_cost"),
            )
            .join(LaborEntryModel, LaborEntryModel.worker_id == WorkerModel.id)
            .filter(WorkerModel.project_id.in_(project_ids), LaborEntryModel.status == "validated")
            .group_by(WorkerModel.project_id, WorkerModel.id, year_expr, month_expr)
            .all()
        )

        for row in labor_rows:
            cost = Decimal(str(row.labor_cost)) if row.labor_cost is not None else zero
            by_month = accrued_by_month.setdefault(row.project_id, {})
            key = (row.worker_id, (int(row.year), int(row.month)))
            by_month[key] = by_month.get(key, zero) + cost

        # ------------------------------------------------------------------
        # Query 1b: banked supplement hours per (worker, calendar month), paid as
        # bonus days. Priced exactly as the labor summary does (hours do not carry
        # over between months; rate in force on the month's last day), so a
        # project's labor_accrued equals the labor summary's total_cost.
        # ------------------------------------------------------------------
        banked_rows = (
            self._session.query(
                WorkerModel.project_id.label("project_id"),
                WorkerModel.id.label("worker_id"),
                WorkerModel.daily_rate.label("base_rate"),
                year_expr.label("year"),
                month_expr.label("month"),
                func.sum(LaborEntryModel.supplement_hours).label("banked_hours"),
            )
            .join(LaborEntryModel, LaborEntryModel.worker_id == WorkerModel.id)
            .filter(WorkerModel.project_id.in_(project_ids), LaborEntryModel.status == "validated")
            .group_by(WorkerModel.project_id, WorkerModel.id, WorkerModel.daily_rate, year_expr, month_expr)
            .having(func.sum(LaborEntryModel.supplement_hours) > 0)
            .all()
        )
        bonus_rates = bonus_rates_by_worker_month(self._session, banked_rows)
        for row in banked_rows:
            key = (row.worker_id, (int(row.year), int(row.month)))
            bonus = bonus_for_banked_hours(int(row.banked_hours), bonus_rates[key]).cost
            by_month = accrued_by_month.setdefault(row.project_id, {})
            by_month[key] = by_month.get(key, zero) + bonus

        # ------------------------------------------------------------------
        # Query 2 + 3: resolve each project's company, then that company's
        # company-payment method ids. Projects in one list may span companies,
        # so the lookup is keyed per company — a method never leaks across them.
        # ------------------------------------------------------------------
        company_by_project: dict[UUID, UUID | None] = {
            row.id: row.company_id
            for row in self._session.query(ProjectModel.id, ProjectModel.company_id)
            .filter(ProjectModel.id.in_(project_ids))
            .all()
        }
        company_ids = {cid for cid in company_by_project.values() if cid is not None}
        methods_by_company = load_company_paid_method_ids(self._session, company_ids)
        personal_methods_by_company = load_personal_method_ids(self._session, company_ids)

        # ------------------------------------------------------------------
        # Query 4: invoice totals grouped by project_id, classified by funding source.
        # Excludes released_funds (budget inflow, not construction expense).
        # ------------------------------------------------------------------
        invoice_rows = (
            self._session.query(
                InvoiceModel.project_id,
                InvoiceModel.type,
                InvoiceModel.items,
                InvoiceModel.payment_method_id,
                InvoiceModel.refundable_status,
                InvoiceModel.refunded_by,
                InvoiceModel.worker_id,
                InvoiceModel.service_month,
            )
            .filter(
                InvoiceModel.project_id.in_(project_ids),
                InvoiceModel.type != "released_funds",
            )
            .all()
        )

        for row in invoice_rows:
            pid = row.project_id
            amount = items_total(row.items)

            if row.type == "labor":
                # A settlement of accrued labor, not new cost: it decides who funded the
                # work. Adding it to `total` on top of the accrual would double-bill it.
                # Only a payment naming the worker and the service month settles that
                # worker's month; any other is money out with no month's accrual to cancel.
                if row.worker_id is None or row.service_month is None:
                    labor_paid_settling_no_month[pid] = labor_paid_settling_no_month.get(pid, zero) + amount
                else:
                    by_month = paid_by_month.setdefault(pid, {})
                    key = (row.worker_id, (row.service_month.year, row.service_month.month))
                    by_month[key] = by_month.get(key, zero) + amount
            else:
                non_labor_invoices[pid] = non_labor_invoices.get(pid, zero) + amount

            company_id = company_by_project.get(pid)
            company_paid_ids = methods_by_company.get(company_id, set()) if company_id else set()
            personal_ids = personal_methods_by_company.get(company_id, set()) if company_id else set()
            purse = spend_purse(
                payment_method_id=row.payment_method_id,
                refundable_status=row.refundable_status,
                refunded_by=row.refunded_by,
                company_paid_ids=company_paid_ids,
                personal_ids=personal_ids,
            )
            if purse == "company":
                credits[pid] = credits.get(pid, zero) + amount
            elif purse == "personal":
                # Same personal-purse predicate as sum_spent_split (a company-reimbursed row
                # was already taken by the company branch above).
                personal[pid] = personal.get(pid, zero) + amount
                by_type = personal_by_type[pid]
                by_type[row.type] = by_type.get(row.type, zero) + amount
            else:
                unassigned[pid] = unassigned.get(pid, zero) + amount
                by_type = unassigned_by_type[pid]
                by_type[row.type] = by_type.get(row.type, zero) + amount

        result: dict[UUID, ProjectSpent] = {}
        for pid in project_ids:
            accrued_m = accrued_by_month.get(pid, {})
            paid_m = paid_by_month.get(pid, {})
            accrued = sum(accrued_m.values(), zero)
            paid = sum(paid_m.values(), zero) + labor_paid_settling_no_month.get(pid, zero)
            # Per worker and per month, and only then summed: overpaying one worker must not
            # cancel what another is still owed, a month paid too much must not cancel another
            # month of the same worker, and no shortfall may go negative.
            unpaid_by_month: dict[str, Decimal] = {}
            unpaid_by_worker: dict[UUID, dict[str, Decimal]] = {}
            for (worker_id, (year, month)), cost in accrued_m.items():
                shortfall = max(cost - paid_m.get((worker_id, (year, month)), zero), zero)
                if shortfall > 0:
                    key_month = f"{year:04d}-{month:02d}"
                    unpaid_by_month[key_month] = unpaid_by_month.get(key_month, zero) + shortfall
                    worker_months = unpaid_by_worker.setdefault(worker_id, {})
                    worker_months[key_month] = worker_months.get(key_month, zero) + shortfall
            unpaid = sum(unpaid_by_month.values(), zero)
            # Labor costs what was paid out plus what is still owed. Where a worker was
            # paid more than they logged in a month — wages paid without the attendance
            # recorded, or a payment tagged to no worker or no month — the extra really did
            # leave someone's account, so it counts as spend rather than vanishing. This is
            # also what keeps `by_credits + personal + unassigned + labor_unpaid == total`
            # true: by_credits + personal already contains every labor invoice.
            result[pid] = ProjectSpent(
                total=paid + unpaid + non_labor_invoices.get(pid, zero),
                invoiced=paid + non_labor_invoices.get(pid, zero),
                # Company refunds can exceed company spend; a negative "spent by credit"
                # is meaningless for the KPI, so floor it exactly as sum_company_spent does.
                by_credits=max(credits.get(pid, zero), zero),
                personal=max(personal.get(pid, zero), zero),
                labor_accrued=accrued,
                labor_paid=paid,
                labor_unpaid=unpaid,
                personal_by_type={k: v for k, v in personal_by_type[pid].items()},
                unassigned=max(unassigned.get(pid, zero), zero),
                unassigned_by_type={k: v for k, v in unassigned_by_type[pid].items()},
                labor_unpaid_by_month=dict(sorted(unpaid_by_month.items())),
                labor_unpaid_by_worker={w: dict(sorted(m.items())) for w, m in unpaid_by_worker.items()},
            )
        return result
