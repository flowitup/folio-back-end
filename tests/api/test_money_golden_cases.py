"""Golden money cases: the owner's decided money rules, replayed through the API.

``tests/fixtures/money_golden_cases.json`` describes a few small projects: what is entered
(``setup``), what the API answers for them (``api``) and the figures the screens must show
under the decided rule (``expected``). This module builds every case through the HTTP API
on a fresh app, checks the answers against ``api``, then derives ``expected`` from those
answers with the rule written out below in plain Decimal arithmetic.

The web (Vitest) and mobile (Jest) apps are to replay the same file through their own
helpers in a later wave, so that the three layers cannot drift apart unnoticed; that replay
is not wired yet (README, "Money golden cases"). Only decided rules belong in the file:
refund totals are an open owner question and stay out. The project-level ``labor_unpaid``
adds up the months still owed (owner, Part B line 7, 2026-12-08, T-03); the same answer says
a payment without a service month settles no month, which ``test_project_spent_breakdown.py``
covers (no golden case yet).
"""

from __future__ import annotations

import calendar
import json
from collections.abc import Callable, Iterator
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from flask import Flask

from tests.auth_login_helper import mint_access_token

GOLDEN_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "money_golden_cases.json"
Json = dict[str, Any]
GOLDEN: Json = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))
CASES: list[Json] = GOLDEN["cases"]

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
EXPENSE_TYPES = ("labor", "materials_services", "others")
OWNER_EMAIL = "owner@golden-money.test"


def eur(value: Any) -> Decimal:
    """A money figure on the cent, from a JSON number, a float or a decimal string."""
    return Decimal(str(value)).quantize(CENT)


# ---------------------------------------------------------------------------
# App: a fully wired app with one company whose owner is its admin
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def golden_app() -> Iterator[Flask]:
    from app import create_app, db
    from app.infrastructure.database.models import UserModel
    from app.infrastructure.database.models.company import CompanyModel
    from app.infrastructure.database.models.user_company_access import UserCompanyAccessModel
    from config import TestingConfig

    class GoldenConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ("headers", "cookies")
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    app = create_app(GoldenConfig)
    with app.app_context():
        db.create_all()
        now = datetime.now(timezone.utc)
        owner = UserModel(email=OWNER_EMAIL, is_active=True, display_name="Minh An")
        db.session.add(owner)
        db.session.flush()
        company = CompanyModel(
            legal_name="Golden Money SARL",
            address="1 rue des Tests",
            created_by=owner.id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(company)
        db.session.flush()
        db.session.add(
            UserCompanyAccessModel(
                user_id=owner.id, company_id=company.id, role="admin", is_primary=True, attached_at=now
            )
        )
        db.session.commit()
        app.config["_golden_company_id"] = str(company.id)

        yield app

        db.session.remove()
        db.drop_all()


class Api:
    """The owner's HTTP session: every call must answer the status it is expected to."""

    def __init__(self, app: Flask) -> None:
        self.client = app.test_client()
        self.headers = {"Authorization": f"Bearer {mint_access_token(self.client, OWNER_EMAIL)}"}

    def call(self, method: str, url: str, body: Json | None = None, expect: int = 200) -> Any:
        resp = self.client.open(url, method=method, json=body, headers=self.headers)
        assert resp.status_code == expect, f"{method} {url} -> {resp.status_code}: {resp.get_data(as_text=True)}"
        return resp.get_json()


@pytest.fixture(scope="module")
def world(golden_app: Flask) -> Json:
    """The owner's session plus the payment methods every case shares, keyed as in the file."""
    api = Api(golden_app)
    company_id = golden_app.config["_golden_company_id"]
    methods: dict[str, str] = {}
    for key, method in GOLDEN["payment_methods"].items():
        created = api.call(
            "POST",
            f"/api/v1/companies/{company_id}/payment-methods",
            {
                "label": method["label"],
                "is_company_payment": method["purse"] == "company",
                "is_personal_payment": method["purse"] == "personal",
            },
            expect=201,
        )
        methods[key] = created["id"]
    return {"api": api, "company_id": company_id, "methods": methods}


# ---------------------------------------------------------------------------
# Building a case through the API
# ---------------------------------------------------------------------------


def _weekdays(month: str, count: int, skip: int = 0) -> list[date]:
    """The weekdays of a "YYYY-MM" month from the (skip+1)-th on, `count` of them."""
    year, mon = (int(part) for part in month.split("-"))
    days = [date(year, mon, d) for d in range(1, calendar.monthrange(year, mon)[1] + 1)]
    weekdays = [d for d in days if d.weekday() < 5]
    assert skip + count <= len(weekdays), f"{month} has only {len(weekdays)} weekdays"
    return weekdays[skip : skip + count]


def build_case(world: Json, case: Json) -> Json:
    """Enter a case's setup through the API; return the ids it was given, by key."""
    api: Api = world["api"]
    setup = case["setup"]
    project = api.call(
        "POST",
        "/api/v1/projects",
        {
            "name": setup["project"]["name"],
            "address": setup["project"]["address"],
            "budget": str(setup["project"]["budget"]),
            "company_id": world["company_id"],
        },
        expect=201,
    )
    pid = project["id"]

    workers: dict[str, str] = {}
    for worker in setup.get("workers", []):
        created = api.call(
            "POST",
            f"/api/v1/projects/{pid}/workers",
            {"name": worker["name"], "daily_rate": worker["daily_rate"]},
            expect=201,
        )
        workers[worker["key"]] = created["id"]

    for block in setup.get("attendance", []):
        full = _weekdays(block["month"], block["full_days"])
        half = _weekdays(block["month"], block["half_days"], skip=block["full_days"])
        for day, shift in [(d, "full") for d in full] + [(d, "half") for d in half]:
            api.call(
                "POST",
                f"/api/v1/projects/{pid}/labor-entries",
                {"worker_id": workers[block["worker"]], "date": day.isoformat(), "shift_type": shift},
                expect=201,
            )

    for row in setup.get("ledger", []):
        body = {
            "type": row["type"],
            "issue_date": row["issue_date"],
            "recipient_name": row["recipient_name"],
            "items": row["items"],
            "payment_method_id": world["methods"][row["payment_method"]] if row["payment_method"] else None,
        }
        if "worker" in row:
            body["worker_id"] = workers[row["worker"]]
        if "service_month" in row:
            body["service_month"] = f"{row['service_month']}-01"
        api.call("POST", f"/api/v1/projects/{pid}/invoices", body, expect=201)

    factures: dict[str, str] = {}
    for facture in setup.get("factures", []):
        created = api.call(
            "POST",
            "/api/v1/billing-documents",
            {
                "kind": "facture",
                "recipient_name": facture["recipient_name"],
                "company_id": world["company_id"],
                "project_id": pid,
                "issue_date": facture["issue_date"],
                "items": facture["items"],
            },
            expect=201,
        )
        steps = {"sent": ["sent"], "paid": ["sent", "paid"]}[facture["status"]]
        for status in steps:
            api.call("PATCH", f"/api/v1/billing-documents/{created['id']}/status", {"new_status": status})
        factures[facture["key"]] = created["id"]

    return {"project": pid, "workers": workers, "factures": factures}


# ---------------------------------------------------------------------------
# Reading the API's answers in the file's shape
# ---------------------------------------------------------------------------

_ROW_FIELDS: dict[str, Callable[[Json, Json], Any]] = {
    "type": lambda row, ids: row["type"],
    "total_amount": lambda row, ids: eur(row["total_amount"]),
    "worker": lambda row, ids: ids["worker_keys"].get(row["worker_id"]),
    "service_month": lambda row, ids: row["service_month"],
    "source_billing_document": lambda row, ids: ids["facture_keys"].get(row["source_billing_document_id"]),
    "is_cash_advance": lambda row, ids: bool(row["is_cash_advance"]),
    "paid_by_company": lambda row, ids: bool(row["paid_by_company"]),
    "paid_by_personal": lambda row, ids: bool(row["paid_by_personal"]),
}


def _sorted_rows(rows: list[Json]) -> list[Json]:
    return sorted(rows, key=lambda r: json.dumps(r, sort_keys=True, default=str))


def _money_or_value(value: Any) -> Any:
    return eur(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value


def normalized(block: Any) -> Any:
    """The file's block with every number on the cent and every row list in a stable order."""
    if isinstance(block, dict):
        return {k: (_sorted_rows(normalized(v)) if k == "rows" else normalized(v)) for k, v in block.items()}
    if isinstance(block, list):
        return [normalized(v) for v in block]
    return _money_or_value(block)


def read_answers(world: Json, built: Json, want: Json) -> Json:
    """What the API answers for the case, limited to the fields the file lists under ``api``."""
    api: Api = world["api"]
    pid = built["project"]
    ids = {
        "worker_keys": {v: k for k, v in built["workers"].items()},
        "facture_keys": {v: k for k, v in built["factures"].items()},
    }
    answers: Json = {}

    if "project" in want:
        project = api.call("GET", f"/api/v1/projects/{pid}")
        answers["project"] = {field: eur(project[field]) for field in want["project"]}

    if "invoices" in want:
        listing = api.call("GET", f"/api/v1/projects/{pid}/invoices")
        block: Json = {k: eur(listing[k]) for k in want["invoices"] if k != "rows"}
        fields = sorted({f for row in want["invoices"]["rows"] for f in row})
        block["rows"] = _sorted_rows([{f: _ROW_FIELDS[f](row, ids) for f in fields} for row in listing["invoices"]])
        answers["invoices"] = block

    if "billing_documents" in want:
        answers["billing_documents"] = {}
        for key, doc_id in built["factures"].items():
            doc = api.call("GET", f"/api/v1/billing-documents/{doc_id}")
            answers["billing_documents"][key] = {"status": doc["status"], "total_ttc": eur(doc["total_ttc"])}

    if "labor_monthly_summary" in want:
        rows = api.call("GET", f"/api/v1/projects/{pid}/labor-monthly-summary")["rows"]
        answers["labor_monthly_summary"] = sorted(
            (
                {
                    "year": r["year"],
                    "month": r["month"],
                    "workers": [
                        {
                            "worker": ids["worker_keys"][w["worker_id"]],
                            "days_worked": eur(w["days_worked"]),
                            "total_cost": eur(w["total_cost"]),
                        }
                        for w in r["workers"]
                    ],
                }
                for r in rows
            ),
            key=lambda r: (r["year"], r["month"]),
        )

    if "labor_payments_summary" in want:
        months = api.call("GET", f"/api/v1/projects/{pid}/labor-payments-summary")["months"]
        # Every golden payment carries a service month: a bucket without one would be a
        # disputed case (owner question Q1), never a silent extra.
        assert all(m["year"] is not None for m in months), months
        answers["labor_payments_summary"] = sorted(
            (
                {
                    "year": m["year"],
                    "month": m["month"],
                    "workers": [
                        {"worker": ids["worker_keys"][w["worker_id"]], "paid": eur(w["paid"])} for w in m["workers"]
                    ],
                }
                for m in months
            ),
            key=lambda m: (m["year"], m["month"]),
        )

    if "labor_owed_workers" in want:
        body = api.call("GET", f"/api/v1/projects/{pid}/labor-owed-workers")
        answers["labor_owed_workers"] = {
            "workers": [
                {"worker": ids["worker_keys"][w["worker_id"]], "owed": eur(w["owed"]), "overpaid": eur(w["overpaid"])}
                for w in body["workers"]
            ],
            "total_owed": eur(body["total_owed"]),
        }

    return answers


# ---------------------------------------------------------------------------
# The decided rules, written out
# ---------------------------------------------------------------------------


def bank_credit_remaining(api: Json) -> Json:
    """Owner, 2026-11-24: credit − every release, the 'Khách đã trả' rows of paid factures included."""
    credit = api["project"]["budget"]
    releases = [r for r in api["invoices"]["rows"] if r["type"] == "released_funds" and not r["is_cash_advance"]]
    released = api["invoices"]["funds_released_total"]
    # The API's released total is every release row: the client-payment rows are in it.
    assert released == sum((r["total_amount"] for r in releases), ZERO)
    client_paid = sum((r["total_amount"] for r in releases if r["source_billing_document"]), ZERO)
    # A 'Khách đã trả' row is the paid facture's TTC, and only a paid facture books one.
    docs = api.get("billing_documents", {})
    assert client_paid == sum((d["total_ttc"] for d in docs.values() if d["status"] == "paid"), ZERO)
    return {"credit": credit, "released": released, "client_paid": client_paid, "remaining": credit - released}


def budget_remaining(api: Json) -> Json:
    """Owner: budget − every expense whoever paid it; labor counts once paid as an invoice."""
    budget = api["project"]["budget"]
    spent = sum((r["total_amount"] for r in api["invoices"]["rows"] if r["type"] in EXPENSE_TYPES), ZERO)
    project = api["project"]
    assert spent == project["spent_invoiced"]
    # Company, personal and no-purse spend together are all of it: none is left out.
    assert project["spent_by_credits"] + project["spent_personal"] + project["spent_unassigned"] == spent
    return {"budget": budget, "spent": spent, "remaining": budget - spent}


def wages_month_by_month(api: Json) -> Json:
    """Owner, 2026-10-18: each month stands alone; an overpaid month never settles another."""
    earned: dict[tuple[str, str], Decimal] = {}
    for row in api["labor_monthly_summary"]:
        for w in row["workers"]:
            earned[(w["worker"], f"{row['year']}-{row['month']:02d}")] = w["total_cost"]
    paid: dict[tuple[str, str], Decimal] = {}
    for bucket in api["labor_payments_summary"]:
        for w in bucket["workers"]:
            paid[(w["worker"], f"{bucket['year']}-{bucket['month']:02d}")] = w["paid"]
    # The payments summary is the labor invoices added up per worker and service month.
    from_rows: dict[tuple[str, str], Decimal] = {}
    for r in (r for r in api["invoices"]["rows"] if r["type"] == "labor"):
        key = (r["worker"], r["service_month"][:7])
        from_rows[key] = from_rows.get(key, ZERO) + r["total_amount"]
    assert from_rows == paid

    workers: dict[str, Json] = {}
    for worker, month in sorted(set(earned) | set(paid)):
        e, p = earned.get((worker, month), ZERO), paid.get((worker, month), ZERO)
        entry = workers.setdefault(worker, {"months": []})
        entry["months"].append(
            {"month": month, "earned": e, "paid": p, "owed": max(e - p, ZERO), "overpaid": max(p - e, ZERO)}
        )
    for entry in workers.values():
        months = entry["months"]
        entry["totals"] = {
            field: sum((m[field] for m in months), ZERO) for field in ("earned", "paid", "owed", "overpaid")
        }
    result: Json = {"workers": workers}
    if "project" in api:
        # Part B line 7 (2026-12-08, T-03): the project's "Lương chưa trả" follows the same
        # rule, the months still owed added up, never the earned − paid of the whole project.
        project = api["project"]
        assert project["labor_accrued"] == sum((e["totals"]["earned"] for e in workers.values()), ZERO)
        assert project["labor_paid"] == sum((e["totals"]["paid"] for e in workers.values()), ZERO)
        result["labor_unpaid"] = sum((e["totals"]["owed"] for e in workers.values()), ZERO)
        assert project["labor_unpaid"] == result["labor_unpaid"], "the project's labor_unpaid nets months"
    return result


def wages_owed_list(api: Json) -> Json:
    """Owner card C4 = A (2026-12-08), on the rule of 2026-10-18: who is still owed, largest first.

    A worker is owed the sum of the months they are owed under ``wages_month_by_month`` and is
    listed only when that is above 0; an overpaid month stays apart. The list endpoint must give
    the very lines the two summaries give when worked out by hand.
    """
    per_worker = wages_month_by_month(api)["workers"]
    lines = sorted(
        (
            {"worker": worker, "owed": entry["totals"]["owed"], "overpaid": entry["totals"]["overpaid"]}
            for worker, entry in per_worker.items()
            if entry["totals"]["owed"] > ZERO
        ),
        # Largest first; equal amounts go by name, which no golden case needs yet.
        key=lambda line: (-line["owed"], line["worker"]),
    )
    owed_list = {"workers": lines, "total_owed": sum((line["owed"] for line in lines), ZERO)}
    assert api["labor_owed_workers"] == owed_list, "GET labor-owed-workers disagrees with the two summaries"
    if "project" in api:
        # Since T-03 (Part B line 7) the list adds up to the project's "Lương chưa trả".
        assert api["project"]["labor_unpaid"] == owed_list["total_owed"], "list total != project labor_unpaid"
    return owed_list


RULES: dict[str, Callable[[Json], Json]] = {
    "bank_credit_remaining": bank_credit_remaining,
    "budget_remaining": budget_remaining,
    "wages_month_by_month": wages_month_by_month,
    "wages_owed_list": wages_owed_list,
}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_the_file_holds_decided_rules_only() -> None:
    """Every case names a decided rule; none carries a field of an open question."""
    assert {c["rule"] for c in CASES} == set(GOLDEN["rules"]) == set(RULES)
    assert len({c["id"] for c in CASES}) == len(CASES)
    for case in CASES:
        text = json.dumps(case)
        for disputed in ("refundable", "refunded_by", 'is_cash_advance": true'):
            assert disputed not in text, f"{case['id']} touches an open question ({disputed})"
        for row in case["setup"].get("ledger", []):
            if row["type"] == "labor":
                # The month-by-month rule reads payments by service month; a payment without
                # one settles no month (Part B line 7) and is tested outside this file.
                assert row.get("service_month"), f"{case['id']}: a labor payment needs its service month"


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_golden_case(world: Json, case: Json) -> None:
    built = build_case(world, case)
    want = normalized(case["api"])
    answers = read_answers(world, built, want)
    assert answers == want, f"{case['id']}: the API's answers moved from the golden file"
    assert RULES[case["rule"]](answers) == normalized(case["expected"])
