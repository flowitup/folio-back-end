"""Who worked on which site, on which days, for a month (company admin, read only).

One row per person of the company; under it one entry per site with the dates worked
(validated days only, as the wages count them) and the shift of each. The person is found
as the company overview finds it (``GetCompanyOverviewUseCase._person_of``), so a worker
who has a row on several sites is one line.
"""

from __future__ import annotations

import calendar
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import UUID

from app.application.companies.overview import (
    CompanyOverviewReaderPort,
    GetCompanyOverviewUseCase,
    OverviewWorker,
    person_key,
)
from app.domain.time import business_today


@dataclass(frozen=True)
class LaborDay:
    site_id: UUID
    worker_id: UUID
    day: date
    shift_type: Optional[str]
    supplement_hours: int


class CompanyLaborDaysReaderPort(CompanyOverviewReaderPort, ABC):
    @abstractmethod
    def labor_days(self, project_ids: List[UUID], start: date, end: date) -> List[LaborDay]:
        """Validated labor entries of the sites' workers from ``start`` to ``end`` included."""


def month_bounds(month: str) -> Tuple[date, date]:
    year, mon = int(month[:4]), int(month[5:7])
    return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])


@dataclass
class _SiteDays:
    days: Dict[date, Tuple[Optional[str], int]] = field(default_factory=dict)


class GetCompanyLaborDaysUseCase:
    def __init__(self, reader: CompanyLaborDaysReaderPort, today: Callable[[], date] = business_today) -> None:
        self._reader = reader
        self._today = today

    def execute(self, company_id: UUID, month: Optional[str]) -> Dict[str, Any]:
        month = month or self._today().strftime("%Y-%m")
        start, end = month_bounds(month)
        sites = sorted(self._reader.sites(company_id), key=lambda s: (s.name.casefold(), str(s.id)))
        ids = [s.id for s in sites]
        names = self._reader.workers(ids)
        persons_by_key: Dict[str, List[Tuple[str, str]]] = {}
        for pid, pname in self._reader.company_persons(company_id):
            persons_by_key.setdefault(person_key(pname), []).append((pid, pname))
        people: Dict[str, Dict[str, Any]] = {}
        for row in self._reader.labor_days(ids, start, end):
            who: Optional[OverviewWorker] = names.get(row.site_id, {}).get(row.worker_id)
            if who is None:
                continue
            key, name = GetCompanyOverviewUseCase._person_of(who, persons_by_key)
            person = people.setdefault(key, {"key": key, "name": name, "sites": {}})
            site = person["sites"].setdefault(str(row.site_id), _SiteDays())
            site.days[row.day] = (row.shift_type, row.supplement_hours)
        site_name = {str(s.id): s.name for s in sites}
        out_people = []
        for person in people.values():
            site_rows = []
            for sid, sd in person["sites"].items():
                site_rows.append(
                    {
                        "site_id": sid,
                        "site_name": site_name[sid],
                        "day_count": len(sd.days),
                        "days": [
                            {"date": d.isoformat(), "shift": shift, "supplement_hours": hours}
                            for d, (shift, hours) in sorted(sd.days.items())
                        ],
                    }
                )
            site_rows.sort(key=lambda r: (r["site_name"].casefold(), r["site_id"]))
            out_people.append(
                {
                    "key": person["key"],
                    "name": person["name"],
                    "day_count": sum(r["day_count"] for r in site_rows),
                    "sites": site_rows,
                }
            )
        out_people.sort(key=lambda p: (p["name"].casefold(), p["key"]))
        return {
            "company_id": str(company_id),
            "month": month,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "people": out_people,
        }
