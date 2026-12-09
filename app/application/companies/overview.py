"""The company overview: tiles, one row per site and the total row in one answer (S3-BE-11).

Owner card 1 = A (2026-12-08 15:08Z), ``po.md`` §17.4 and §17.5, Tech Lead ``plan.md`` §13.1:
one read-only answer for the administrator's company page, computed with the same functions
as the site routes, never a second copy of a money rule:

- spend, budget and wages still owed: ``ProjectSpentReaderPort.sum_spent_by_projects`` (the
  reader of ``GET /projects``), ``labor_unpaid_by_month`` from the same (worker, month) loop;
- the workers still owed ("Thợ chờ lương nhiều nhất", Tech Lead 02:12Z and 02:16Z, 2026-12-09):
  the same (worker, month) shortfalls, kept per worker row (``labor_unpaid_by_worker``) and
  gathered per person over the sites. One person (PO W7-2): (a) the rows of one person
  (``workers.person_id``); (b) rows without a person, joined by name inside the company with
  the web's ``personKey`` (NFC, trimmed, inner spaces made one, lower case); (c) a row without
  a person whose name is the name of exactly one person of the company (``company_persons``)
  joins that person; with two or more persons of that name it stands alone. Two rows of two
  different persons are never joined. Keys never meet: a person's id, ``"name:"`` + the
  name key, ``"row:"`` + the row's id. The rows add up to ``totals.labor_unpaid.total``
  exactly: the web adds nothing up;
- the purses (question 1): the grouped forms of ``sum_funds_released_split`` and
  ``sum_spent_split`` behind the invoice-list meta. Company purse = released to the company −
  spent by the company − cash advanced to people; personal purse = released to the personal
  purse − spent personally (the web's ``buildPurseViews``). Each balance is split above and
  below zero over the sites; the net of the purses is never computed;
- the two refund lanes: the SQL clause of the list filter ``channel=company|bank``, so a
  tile's count is the ``total`` of the list it opens;
- client invoices: ``app.domain.billing.receivables`` (B12 overdue rule; a sent facture
  without a due date is not due). "Chưa lập hóa đơn" (question 3) stays on the site list.

The sites are the projects whose company is this one, every status included, as
``GET /projects`` lists them to the company's administrator.

Every grouped read runs once for all the sites. If it raises, it runs again one site at a
time to find the site(s) it cannot compute. Such a site is **failed, never counted as
zero**: its row keeps its name and no figure, it is listed in ``failed_sites``, and the
totals are withheld (``None``) until every site is computed (``po.md`` §17.2 rule 8).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, TypeVar
from uuid import UUID

from app.application.projects.ports import ProjectSpent
from app.domain.billing.receivables import DOCUMENT_STEPS, document_step, document_steps, overdue_days
from app.domain.invoice.purses import company_purse_balance, personal_purse_balance
from app.domain.invoice.refund_channels import RefundLanes
from app.domain.time import business_today

logger = logging.getLogger(__name__)

ZERO = Decimal("0")
CENT = Decimal("0.01")

T = TypeVar("T")


@dataclass(frozen=True)
class OverviewSite:
    """One site of the company, as stored."""

    id: UUID
    name: str
    budget: Optional[Decimal]


@dataclass(frozen=True)
class OverviewWorker:
    """One worker row of a site, as stored: its id, its person (``workers.person_id``) if any,
    and the name to print (the person's name, else the row's)."""

    row_id: str
    person_id: Optional[str]
    name: str


# ECMAScript's WhiteSpace and LineTerminator: what the web's ``trim()`` and ``/\s/`` match
# (Python's own ``strip()`` and ``\s`` also take U+001C–U+001F and U+0085, and miss U+FEFF).
_JS_SPACE = "[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"
_JS_TRIM = re.compile(f"^{_JS_SPACE}+|{_JS_SPACE}+$")
_JS_SPACES = re.compile(f"{_JS_SPACE}+")


def person_key(name: str) -> str:
    r"""The web's ``personKey`` (``src/lib/projects/company-labor.ts``) to the letter:
    ``name.normalize("NFC").trim().replace(/\s+/g, " ").toLowerCase()``. Not
    ``Person.normalize`` (trimmed and lower case only, no NFC, inner spaces kept)."""
    return _JS_SPACES.sub(" ", _JS_TRIM.sub("", unicodedata.normalize("NFC", name))).lower()


@dataclass(frozen=True)
class PurseSums:
    """The invoice-list meta of one site: released and spent per purse, cash advanced."""

    released_company: Decimal
    released_personal: Decimal
    cash_advanced: Decimal
    spent_company: Decimal
    spent_personal: Decimal

    @property
    def company_balance(self) -> Decimal:
        return company_purse_balance(self.released_company, self.spent_company, self.cash_advanced)

    @property
    def personal_balance(self) -> Decimal:
        return personal_purse_balance(self.released_personal, self.spent_personal)


class CompanyOverviewReaderPort(ABC):
    """Grouped reads for the company overview; every method takes the sites' ids."""

    @abstractmethod
    def sites(self, company_id: UUID) -> List[OverviewSite]: ...

    @abstractmethod
    def spend(self, project_ids: List[UUID]) -> Dict[UUID, ProjectSpent]: ...

    @abstractmethod
    def purses(self, project_ids: List[UUID]) -> Dict[UUID, PurseSums]: ...

    @abstractmethod
    def refunds(self, project_ids: List[UUID]) -> Dict[UUID, RefundLanes]: ...

    @abstractmethod
    def documents(self, project_ids: List[UUID]) -> Dict[UUID, List[Any]]: ...

    @abstractmethod
    def workers(self, project_ids: List[UUID]) -> Dict[UUID, Dict[UUID, OverviewWorker]]:
        """{site id: {worker row id: OverviewWorker}} for every worker row of the sites."""

    @abstractmethod
    def company_persons(self, company_id: UUID) -> List[Tuple[str, str]]:
        """(person id, name) of every person of the company (``company_persons``)."""

    def reset(self) -> None:
        """Undo a failed read (a database rollback), so the next read can run."""


@dataclass
class CompanyOverview:
    company_id: UUID
    as_of: date
    sites: List[Dict[str, Any]]
    failed_sites: List[Dict[str, str]]
    totals: Optional[Dict[str, Any]]


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _pct(part: Decimal, whole: Decimal) -> Optional[Decimal]:
    if whole <= 0:
        return None
    return (part / whole * Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class _OwedWorker:
    """One person still owed, over the sites: his debts site by site and month by month."""

    key: str
    name: str
    site_ids: List[str] = field(default_factory=list)
    months: Set[str] = field(default_factory=set)
    amount: Decimal = ZERO


@dataclass
class _Totals:
    budget_total: Decimal = ZERO
    spent: Decimal = ZERO
    spent_on_budgeted: Decimal = ZERO
    budgeted_sites: int = 0
    personal: Decimal = ZERO
    personal_sites: int = 0
    unpaid_by_month: Dict[str, Decimal] = field(default_factory=dict)
    owed_workers: Dict[str, _OwedWorker] = field(default_factory=dict)
    overdue_count: int = 0
    overdue_total: Decimal = ZERO
    not_due_count: int = 0
    not_due_total: Decimal = ZERO
    refunds: RefundLanes = field(default_factory=RefundLanes)
    company_refund_sites: int = 0
    bank_refund_sites: int = 0
    company_above: Tuple[Decimal, int] = (ZERO, 0)
    company_below: Tuple[Decimal, int] = (ZERO, 0)
    personal_above: Tuple[Decimal, int] = (ZERO, 0)
    personal_below: Tuple[Decimal, int] = (ZERO, 0)
    steps: Dict[str, Tuple[Decimal, int]] = field(default_factory=lambda: {s: (ZERO, 0) for s in DOCUMENT_STEPS})


def _add(pair: Tuple[Decimal, int], amount: Decimal) -> Tuple[Decimal, int]:
    return (pair[0] + amount, pair[1] + 1)


class GetCompanyOverviewUseCase:
    """The company page in one answer; failed sites are named, never counted as zero."""

    def __init__(self, reader: CompanyOverviewReaderPort, today: Callable[[], date] = business_today) -> None:
        self._reader = reader
        self._today = today

    # -- grouped reads, isolated per site on failure ------------------------------------

    def _grouped(
        self, read: Callable[[List[UUID]], Dict[UUID, T]], ids: List[UUID], failed: Set[UUID]
    ) -> Dict[UUID, T]:
        ok_ids = [pid for pid in ids if pid not in failed]
        if not ok_ids:
            return {}
        try:
            return read(ok_ids)
        except Exception:  # noqa: BLE001 — a read that fails for one site must not blank the page
            logger.exception("company overview: grouped read failed, retrying site by site")
            self._reader.reset()
        out: Dict[UUID, T] = {}
        for pid in ok_ids:
            try:
                out.update(read([pid]))
            except Exception:  # noqa: BLE001
                logger.exception("company overview: site %s cannot be computed", pid)
                self._reader.reset()
                failed.add(pid)
        return out

    # -- the answer ---------------------------------------------------------------------

    def execute(self, company_id: UUID) -> CompanyOverview:
        today = self._today()
        sites = sorted(self._reader.sites(company_id), key=lambda s: (s.name.casefold(), str(s.id)))
        ids = [s.id for s in sites]
        failed: Set[UUID] = set()

        spend = self._grouped(self._reader.spend, ids, failed)
        purses = self._grouped(self._reader.purses, ids, failed)
        refunds = self._grouped(self._reader.refunds, ids, failed)
        documents = self._grouped(self._reader.documents, ids, failed)
        workers = self._grouped(self._reader.workers, ids, failed)
        persons_by_key: Dict[str, List[Tuple[str, str]]] = {}
        for person_id, person_name in self._reader.company_persons(company_id):
            persons_by_key.setdefault(person_key(person_name), []).append((person_id, person_name))

        rows: List[Dict[str, Any]] = []
        totals = _Totals()
        for site in sites:
            row: Optional[Dict[str, Any]] = None
            if site.id not in failed:
                try:
                    row = self._site_row(
                        site, spend[site.id], purses[site.id], refunds[site.id], documents.get(site.id, []), today
                    )
                    self._accumulate(totals, row, documents.get(site.id, []), today)
                    self._accumulate_workers(totals, site, spend[site.id], workers.get(site.id, {}), persons_by_key)
                except Exception:  # noqa: BLE001
                    logger.exception("company overview: site %s cannot be assembled", site.id)
                    failed.add(site.id)
                    row = None
            rows.append(row if row is not None else _failed_row(site))

        failed_sites = [{"id": str(s.id), "name": s.name} for s in sites if s.id in failed]
        return CompanyOverview(
            company_id=company_id,
            as_of=today,
            sites=rows,
            failed_sites=failed_sites,
            totals=None if failed_sites else self._totals(totals, len(sites)),
        )

    @staticmethod
    def _site_row(
        site: OverviewSite,
        spent: ProjectSpent,
        purse: PurseSums,
        lanes: RefundLanes,
        docs: Sequence[Any],
        today: date,
    ) -> Dict[str, Any]:
        has_budget = site.budget is not None and site.budget > 0
        spent_total = spent.invoiced
        overdue_count, overdue_total, max_days = 0, ZERO, None
        not_due_count, not_due_total = 0, ZERO
        for doc in docs:
            step = document_step(doc, today)
            if step == "overdue":
                overdue_count += 1
                overdue_total += doc.total_ttc
                days = overdue_days(doc.kind, doc.status, doc.payment_due_date, today) or 0
                max_days = days if max_days is None else max(max_days, days)
            elif step == "sent_not_due":
                not_due_count += 1
                not_due_total += doc.total_ttc
        return {
            "id": str(site.id),
            "name": site.name,
            "status": "ok",
            "budget": {
                "total": site.budget if has_budget else None,
                "spent": spent_total,
                "remaining": (site.budget - spent_total) if has_budget else None,
                "used_pct": _pct(spent_total, site.budget) if has_budget else None,
            },
            "personal_spent": spent.personal,
            "labor_unpaid": {
                "total": spent.labor_unpaid,
                "by_month": [{"month": m, "amount": a} for m, a in sorted(spent.labor_unpaid_by_month.items())],
            },
            "client_owed": {
                "overdue": {"count": overdue_count, "total": overdue_total, "max_days": max_days},
                "not_due": {"count": not_due_count, "total": not_due_total},
                "all": {"count": overdue_count + not_due_count, "total": overdue_total + not_due_total},
            },
            "refunds": {
                "company_owes": {"total": lanes.company_owes, "count": lanes.company_count},
                "bank_owes": {"total": lanes.bank_owes, "count": lanes.bank_count},
            },
            "purses": {"company": purse.company_balance, "personal": purse.personal_balance},
        }

    @staticmethod
    def _accumulate(t: _Totals, row: Dict[str, Any], docs: Iterable[Any], today: date) -> None:
        budget = row["budget"]
        t.spent += budget["spent"]
        if budget["total"] is not None:
            t.budget_total += budget["total"]
            t.spent_on_budgeted += budget["spent"]
            t.budgeted_sites += 1
        if row["personal_spent"] > 0:
            t.personal += row["personal_spent"]
            t.personal_sites += 1
        for item in row["labor_unpaid"]["by_month"]:
            t.unpaid_by_month[item["month"]] = t.unpaid_by_month.get(item["month"], ZERO) + item["amount"]
        owed = row["client_owed"]
        t.overdue_count += owed["overdue"]["count"]
        t.overdue_total += owed["overdue"]["total"]
        t.not_due_count += owed["not_due"]["count"]
        t.not_due_total += owed["not_due"]["total"]
        company_lane, bank_lane = row["refunds"]["company_owes"], row["refunds"]["bank_owes"]
        t.refunds.company_owes += company_lane["total"]
        t.refunds.company_count += company_lane["count"]
        t.refunds.bank_owes += bank_lane["total"]
        t.refunds.bank_count += bank_lane["count"]
        t.company_refund_sites += 1 if company_lane["count"] else 0
        t.bank_refund_sites += 1 if bank_lane["count"] else 0
        company, personal = row["purses"]["company"], row["purses"]["personal"]
        if company > 0:
            t.company_above = _add(t.company_above, company)
        elif company < 0:
            t.company_below = _add(t.company_below, company)
        if personal > 0:
            t.personal_above = _add(t.personal_above, personal)
        elif personal < 0:
            t.personal_below = _add(t.personal_below, personal)
        for name, (total, count) in document_steps(docs, today).items():
            t.steps[name] = (t.steps[name][0] + total, t.steps[name][1] + count)

    @staticmethod
    def _person_of(who: OverviewWorker, persons_by_key: Dict[str, List[Tuple[str, str]]]) -> Tuple[str, str]:
        """The key and the name of the person a worker row belongs to (PO W7-2 (a), (b), (c))."""
        if who.person_id is not None:
            return who.person_id, who.name  # (a)
        name_key = person_key(who.name)
        same_name = persons_by_key.get(name_key, [])
        if len(same_name) == 1:
            return same_name[0]  # (c) the one person of the company with that name
        if same_name:
            return "row:" + who.row_id, who.name.strip()  # two or more persons of that name: alone
        return "name:" + name_key, who.name.strip()  # (b) with the other rows of that name

    @staticmethod
    def _accumulate_workers(
        t: _Totals,
        site: OverviewSite,
        spent: ProjectSpent,
        names: Dict[UUID, OverviewWorker],
        persons_by_key: Dict[str, List[Tuple[str, str]]],
    ) -> None:
        """Each (worker, month) shortfall of the site goes to its person, never set off.

        A shortfall whose worker row is not among the site's rows raises: the site is then
        failed and the totals withheld, rather than a row without a name.
        """
        for worker_id, months in spent.labor_unpaid_by_worker.items():
            key, name = GetCompanyOverviewUseCase._person_of(names[worker_id], persons_by_key)
            owed = t.owed_workers.setdefault(key, _OwedWorker(key=key, name=name))
            for month, amount in months.items():
                if amount <= 0:
                    continue
                owed.amount += amount
                owed.months.add(month)
                if str(site.id) not in owed.site_ids:
                    owed.site_ids.append(str(site.id))

    @staticmethod
    def _owed_workers(t: _Totals) -> List[Dict[str, Any]]:
        """Every person still owed, largest first (then by name, then by key)."""
        rows = [w for w in t.owed_workers.values() if w.amount > 0]
        rows.sort(key=lambda w: (-w.amount, w.name.casefold(), w.key))
        return [
            {"key": w.key, "name": w.name, "site_ids": w.site_ids, "months": sorted(w.months), "amount": w.amount}
            for w in rows
        ]

    @staticmethod
    def _totals(t: _Totals, site_count: int) -> Dict[str, Any]:
        def pair(p: Tuple[Decimal, int]) -> Dict[str, Any]:
            return {"total": p[0], "site_count": p[1]}

        def step(p: Tuple[Decimal, int]) -> Dict[str, Any]:
            return {"count": p[1], "total": p[0]}

        unpaid_total = sum(t.unpaid_by_month.values(), ZERO)
        owed_workers = GetCompanyOverviewUseCase._owed_workers(t)
        return {
            "site_count": site_count,
            "budget": {
                "total": t.budget_total,
                "spent": t.spent,
                "spent_on_budgeted": t.spent_on_budgeted,
                "remaining": t.budget_total - t.spent_on_budgeted,
                "used_pct": _pct(t.spent_on_budgeted, t.budget_total),
                "site_count": site_count,
                "budgeted_site_count": t.budgeted_sites,
            },
            "personal_spent": {"total": t.personal, "site_count": t.personal_sites},
            "labor_unpaid": {
                "total": unpaid_total,
                "by_month": [{"month": m, "amount": a} for m, a in sorted(t.unpaid_by_month.items())],
                "worker_count": len(owed_workers),
                "workers": owed_workers,
            },
            "client_owed": {
                "overdue": {"count": t.overdue_count, "total": t.overdue_total},
                "not_due": {"count": t.not_due_count, "total": t.not_due_total},
                "all": {"count": t.overdue_count + t.not_due_count, "total": t.overdue_total + t.not_due_total},
            },
            "refunds": {
                "company_owes": {
                    "total": t.refunds.company_owes,
                    "count": t.refunds.company_count,
                    "site_count": t.company_refund_sites,
                },
                "bank_owes": {
                    "total": t.refunds.bank_owes,
                    "count": t.refunds.bank_count,
                    "site_count": t.bank_refund_sites,
                },
            },
            "fund_balances": {
                "company_purse": {"above_zero": pair(t.company_above), "below_zero": pair(t.company_below)},
                "personal_purse": {"above_zero": pair(t.personal_above), "below_zero": pair(t.personal_below)},
            },
            "documents": {name: step(t.steps[name]) for name in DOCUMENT_STEPS},
        }


def _failed_row(site: OverviewSite) -> Dict[str, Any]:
    """A site that cannot be computed: its name, no figure (never zero)."""
    return {
        "id": str(site.id),
        "name": site.name,
        "status": "failed",
        "budget": None,
        "personal_spent": None,
        "labor_unpaid": None,
        "client_owed": None,
        "refunds": None,
        "purses": None,
    }
