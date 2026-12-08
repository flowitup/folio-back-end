"""The two review cases the realistic QA seed adds last (T-31), checked without a database.

The seed checks the overpaid-month case through the API before adding anything (the month
exactly settled, the next one unpaid) and stops with SeedError otherwise. These tests keep
the content it relies on from drifting: photo rounds that fill a row of the 3-column photo
grid on two sites, and one company-A worker on the same site in both months.
"""

from __future__ import annotations

import calendar
from datetime import date

from scripts import seed_realistic_content as C

PHOTO_GRID_COLUMNS = 3  # mobile projects/[id]/photos.tsx
PROJECTS_A = {p["key"]: p for p in C.PROJECTS_A}


def _working_day(day: date) -> bool:
    return day.weekday() < 5 and day not in C.HOLIDAYS and day < C.TODAY


def test_photo_rounds_fill_a_grid_row_on_two_sites() -> None:
    assert len({site for site, *_ in C.SAME_DAY_PHOTOS}) >= 2
    for site, persona, day, shots in C.SAME_DAY_PHOTOS:
        project = PROJECTS_A[site]
        assert persona == (project["manager"] or "owner"), f"{site}: posted by someone who does not run the site"
        assert _working_day(day) and project["start"] <= day, f"{site}: {day} is not a working day of the site"
        assert len(shots) > PHOTO_GRID_COLUMNS, f"{site}: {len(shots)} photos do not fill a row"
        times = [(hour, minute) for hour, minute, _caption in shots]
        assert times == sorted(set(times)), f"{site}: photo times must be distinct and in order"
        assert len({caption for *_time, caption in shots}) == len(shots), f"{site}: repeated caption"


def test_overpaid_month_sits_next_to_an_unpaid_month_on_one_site() -> None:
    case = C.OVERPAID_MONTH_A
    assert case.site in PROJECTS_A
    schedules = [schedule for name, _role, _rate, _phone, schedule in C.WORKERS_A if name == case.worker]
    assert len(schedules) == 1 and isinstance(schedules[0], list), f"{case.worker} needs a fixed schedule"
    on_site = [(first, last) for site, first, last in schedules[0] if site == case.site]

    def works_on_site_in(year: int, month: int) -> bool:
        first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        return any(start <= last and end >= first for start, end in on_site)

    assert case.month < case.unpaid_month
    assert works_on_site_in(*case.month) and works_on_site_in(*case.unpaid_month)
    assert (case.advance_day.year, case.advance_day.month) == case.month and _working_day(case.advance_day)
    assert case.advance > 0
    assert f"{case.advance:.0f} €" in case.note.format(advance=case.advance, salary=1000.0)
