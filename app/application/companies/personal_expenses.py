"""The company's expenses paid with personal money, grouped by site (sprint 5, owner card A).

The list behind the company page's tile "Chi bằng tiền cá nhân": every expense that counts in
a site's personal purse (``sum_spent_split``'s personal bucket: paid with a method flagged
personal, not reimbursed by the company; a bank-only refund still counts), one group per site.

Read only, and no second copy of the rule: the rows come from the reader that applies the
bucket's own predicate. A site's ``total`` is its rows added up and floored at 0, as its
personal total is everywhere else; the company ``total`` adds the sites' totals, so it is the
tile's figure (``totals.personal_spent.total`` of the overview) to the cent. Sites without such
an expense are absent. Sites by name, rows newest first.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List
from uuid import UUID

from app.application.companies.overview import OverviewSite

ZERO = Decimal("0")


class CompanyPersonalExpensesReaderPort(ABC):
    @abstractmethod
    def sites(self, company_id: UUID) -> List[OverviewSite]: ...

    @abstractmethod
    def personal_expenses(self, project_ids: List[UUID]) -> Dict[UUID, List[Dict[str, Any]]]:
        """{site id: rows of its personal purse's spend}; a site without one is absent."""


@dataclass
class CompanyPersonalExpenses:
    company_id: UUID
    total: Decimal
    count: int
    sites: List[Dict[str, Any]]


class ListCompanyPersonalExpensesUseCase:
    def __init__(self, reader: CompanyPersonalExpensesReaderPort) -> None:
        self._reader = reader

    def execute(self, company_id: UUID) -> CompanyPersonalExpenses:
        sites = sorted(self._reader.sites(company_id), key=lambda s: (s.name.casefold(), str(s.id)))
        rows_by_site = self._reader.personal_expenses([s.id for s in sites])
        groups: List[Dict[str, Any]] = []
        total, count = ZERO, 0
        for site in sites:
            rows = rows_by_site.get(site.id) or []
            if not rows:
                continue
            rows = sorted(rows, key=lambda r: (r["issue_date"], r["invoice_number"] or ""), reverse=True)
            site_total = max(sum((r["amount"] for r in rows), ZERO), ZERO)
            groups.append(
                {"id": str(site.id), "name": site.name, "total": site_total, "count": len(rows), "expenses": rows}
            )
            total += site_total
            count += len(rows)
        return CompanyPersonalExpenses(company_id=company_id, total=total, count=count, sites=groups)
