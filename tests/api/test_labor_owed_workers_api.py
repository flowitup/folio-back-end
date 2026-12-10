"""API tests for GET /projects/<id>/labor-owed-workers (owner card C4; the C2 preview).

Each month stands alone (owner, 2026-10-18): a worker is owed the months whose balance is
above 0, an overpaid month is reported on its own and never netted, and a labor payment with
no service month settles no month.

The project below (rates in €/day, months 2026):

| Worker | Months | Expected |
|---|---|---|
| Hoàng Văn Sơn (120) | Sep 2 520 / 2 520, Oct 2 640 / 3 140, Nov 1 200 / 0 | owed 1 200, overpaid 500 (never 700) |
| Bao (100) | Nov 500 / 200; 150 paid with no month | owed 300, unassigned 150 |
| Dung (100, inactive) | Oct 300 / 0 | owed 300, still listed |
| Cuong (90, the member's own worker) | Nov 180 / 100 | owed 80 |
| Eve (100) | Sep 100 / 100 | settled |
| Finn (100) | nothing | settled |
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from app.domain.time import business_today
from app.infrastructure.database.models import ProjectModel, UserModel
from app.infrastructure.database.models.company_member_grant import CompanyMemberGrantModel
from app.infrastructure.database.models.labor_entry import LaborEntryModel
from app.infrastructure.database.models.worker import WorkerModel
from tests.auth_login_helper import mint_access_token
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy


def _weekdays(month: str, count: int, skip: int = 0) -> list[date]:
    year, mon = (int(part) for part in month.split("-"))
    days = [date(year, mon, d) for d in range(1, calendar.monthrange(year, mon)[1] + 1)]
    weekdays = [d for d in days if d.weekday() < 5]
    return weekdays[skip : skip + count]


def _attend(session, worker_id, month: str, full: int, half: int = 0) -> None:
    for day in _weekdays(month, full):
        session.add(LaborEntryModel(worker_id=worker_id, date=day, shift_type="full", supplement_hours=0))
    for day in _weekdays(month, half, skip=full):
        session.add(LaborEntryModel(worker_id=worker_id, date=day, shift_type="half", supplement_hours=0))


@pytest.fixture(scope="module")
def owed_app():
    from app import create_app, db
    from config import TestingConfig

    class OwedTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(OwedTestConfig)

    with test_app.app_context():
        db.create_all()

        admin = UserModel(email="owed_admin@test.com", is_active=True, display_name="Admin An")
        manager = UserModel(email="owed_manager@test.com", is_active=True, display_name="Bob")
        member = UserModel(email="owed_member@test.com", is_active=True)
        no_pay = UserModel(email="owed_nopay@test.com", is_active=True)
        db.session.add_all([admin, manager, member, no_pay])
        db.session.flush()

        company_id = company_for_projects(db.session, admin.id)
        project = ProjectModel(name="Owed P", owner_id=admin.id, company_id=company_id)
        small = ProjectModel(name="Owed small", owner_id=admin.id, company_id=company_id)
        big = ProjectModel(name="Owed big", owner_id=admin.id, company_id=company_id)
        db.session.add_all([project, small, big])
        db.session.flush()

        son = WorkerModel(project_id=project.id, name="Hoàng Văn Sơn", daily_rate=120)
        bao = WorkerModel(project_id=project.id, name="Bao", daily_rate=100)
        dung = WorkerModel(project_id=project.id, name="Dung", daily_rate=100)
        cuong = WorkerModel(project_id=project.id, name="Cuong", daily_rate=90, user_id=member.id)
        eve = WorkerModel(project_id=project.id, name="Eve", daily_rate=100)
        finn = WorkerModel(project_id=project.id, name="Finn", daily_rate=100)
        db.session.add_all([son, bao, dung, cuong, eve, finn])
        db.session.flush()

        _attend(db.session, son.id, "2026-09", 21)
        _attend(db.session, son.id, "2026-10", 22)
        _attend(db.session, son.id, "2026-11", 9, half=2)
        _attend(db.session, bao.id, "2026-11", 5)
        _attend(db.session, dung.id, "2026-10", 3)
        _attend(db.session, cuong.id, "2026-11", 2)
        _attend(db.session, eve.id, "2026-09", 1)

        # Two more projects for the query-count test: 2 workers and 8 workers.
        for proj, count in ((small, 2), (big, 8)):
            for i in range(count):
                w = WorkerModel(project_id=proj.id, name=f"W{i}", daily_rate=100)
                db.session.add(w)
                db.session.flush()
                _attend(db.session, w.id, "2026-10", 2)
                _attend(db.session, w.id, "2026-11", 3)

        for uid in (manager.id, member.id, no_pay.id):
            db.session.execute(
                text("INSERT INTO user_projects (user_id, project_id, assigned_at) VALUES (:uid, :pid, :at)"),
                {"uid": str(uid), "pid": str(project.id), "at": datetime.now(timezone.utc)},
            )
        db.session.commit()

        test_app._ids = {
            "project": str(project.id),
            "small": str(small.id),
            "big": str(big.id),
            "son": str(son.id),
            "bao": str(bao.id),
            "dung": str(dung.id),
            "cuong": str(cuong.id),
            "eve": str(eve.id),
            "finn": str(finn.id),
        }
        test_app._no_pay_id = no_pay.id
        roles = {admin.id: "admin", manager.id: "manager", member.id: "member", no_pay.id: "manager"}

    seed_company_tenancy(test_app, roles=roles)

    with test_app.app_context():
        # A manager whose pay view is denied (D8): restricted, and linked to no worker.
        db.session.add(
            CompanyMemberGrantModel(
                id=uuid4(),
                company_id=company_id,
                user_id=test_app._no_pay_id,
                permission="project:view_pay",
                effect="deny",
                project_id=None,
                granted_at=datetime.now(timezone.utc),
            )
        )
        db.session.commit()

    client = test_app.test_client()
    admin_h = {"Authorization": f"Bearer {mint_access_token(client, 'owed_admin@test.com')}"}
    ids = test_app._ids

    def pay(project_id: str, worker: str, amount: float, month: str | None) -> None:
        body = {
            "type": "labor",
            "issue_date": "2026-12-01",
            "recipient_name": "x",
            "items": [{"description": "Lương", "quantity": 1, "unit_price": amount}],
            "worker_id": ids[worker] if worker in ids else worker,
        }
        if month:
            body["service_month"] = f"{month}-01"
        resp = client.post(f"/api/v1/projects/{project_id}/invoices", json=body, headers=admin_h)
        assert resp.status_code == 201, resp.get_data(as_text=True)

    p = ids["project"]
    pay(p, "son", 2520, "2026-09")
    pay(p, "son", 500, "2026-10")  # the cash advance on top of the full October salary
    pay(p, "son", 2640, "2026-10")
    pay(p, "bao", 200, "2026-11")
    pay(p, "bao", 150, None)  # no service month: settles nothing
    pay(p, "cuong", 100, "2026-11")
    pay(p, "eve", 100, "2026-09")

    with test_app.app_context():
        db.session.query(WorkerModel).filter_by(name="Dung").update({"is_active": False})
        db.session.commit()

    yield test_app

    with test_app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture(scope="module")
def client(owed_app):
    return owed_app.test_client()


def _h(client, email: str) -> dict:
    return {"Authorization": f"Bearer {mint_access_token(client, email)}"}


@pytest.fixture(scope="module")
def admin_h(client):
    return _h(client, "owed_admin@test.com")


@pytest.fixture(scope="module")
def manager_h(client):
    return _h(client, "owed_manager@test.com")


@pytest.fixture(scope="module")
def member_h(client):
    return _h(client, "owed_member@test.com")


@pytest.fixture(scope="module")
def no_pay_h(client):
    return _h(client, "owed_nopay@test.com")


def _get(client, app, headers, query: str = "", project: str = "project"):
    resp = client.get(f"/api/v1/projects/{app._ids[project]}/labor-owed-workers{query}", headers=headers)
    return resp


def _lines(body) -> list[tuple]:
    return [(w["name"], w["owed"], w["overpaid"], w["unassigned_paid"], w["is_active"]) for w in body["workers"]]


def test_owner_sees_every_worker_still_owed_largest_first(client, owed_app, admin_h):
    resp = _get(client, owed_app, admin_h)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["as_of"] == business_today().isoformat()
    assert _lines(body) == [
        ("Hoàng Văn Sơn", "1200.00", "500.00", "0.00", True),
        ("Bao", "300.00", "0.00", "150.00", True),
        ("Dung", "300.00", "0.00", "0.00", False),  # inactive and owed: still listed
        ("Cuong", "80.00", "0.00", "0.00", True),
    ]
    assert body["total_owed"] == "1880.00"


def test_an_overpaid_month_never_settles_an_unpaid_one(client, owed_app, admin_h):
    son = _get(client, owed_app, admin_h).get_json()["workers"][0]
    assert son["worker_id"] == owed_app._ids["son"]
    assert son["months"] == [
        {"month": "2026-11", "earned": "1200.00", "paid": "0.00", "remaining": "1200.00"},
        {"month": "2026-10", "earned": "2640.00", "paid": "3140.00", "remaining": "-500.00"},
        {"month": "2026-09", "earned": "2520.00", "paid": "2520.00", "remaining": "0.00"},
    ]
    assert (son["owed"], son["overpaid"]) == ("1200.00", "500.00")  # never 700


def test_a_payment_without_a_service_month_settles_nothing(client, owed_app, admin_h):
    bao = next(w for w in _get(client, owed_app, admin_h).get_json()["workers"] if w["name"] == "Bao")
    assert bao["months"] == [{"month": "2026-11", "earned": "500.00", "paid": "200.00", "remaining": "300.00"}]
    assert (bao["owed"], bao["unassigned_paid"]) == ("300.00", "150.00")


def test_include_settled_lists_every_worker_of_the_project(client, owed_app, admin_h):
    body = _get(client, owed_app, admin_h, "?include_settled=1").get_json()
    assert [w["name"] for w in body["workers"]] == ["Hoàng Văn Sơn", "Bao", "Dung", "Cuong", "Eve", "Finn"]
    eve, finn = body["workers"][-2:]
    assert (eve["owed"], eve["months"][0]["remaining"]) == ("0.00", "0.00")
    assert (finn["owed"], finn["months"]) == ("0.00", [])
    assert body["total_owed"] == "1880.00"


def test_month_limits_the_answer_to_that_service_month(client, owed_app, admin_h):
    november = _get(client, owed_app, admin_h, "?month=2026-11").get_json()
    assert _lines(november) == [
        ("Hoàng Văn Sơn", "1200.00", "0.00", "0.00", True),  # October's 500 is outside the month
        ("Bao", "300.00", "0.00", "150.00", True),
        ("Cuong", "80.00", "0.00", "0.00", True),
    ]
    assert november["workers"][0]["months"] == [
        {"month": "2026-11", "earned": "1200.00", "paid": "0.00", "remaining": "1200.00"}
    ]
    assert november["total_owed"] == "1580.00"

    october = _get(client, owed_app, admin_h, "?month=2026-10").get_json()
    assert _lines(october) == [("Dung", "300.00", "0.00", "0.00", False)]  # Sơn's October is overpaid
    assert october["total_owed"] == "300.00"


def test_a_malformed_month_is_rejected(client, owed_app, admin_h):
    assert _get(client, owed_app, admin_h, "?month=11-2026").status_code == 400
    assert _get(client, owed_app, admin_h, "?month=2026-13").status_code == 400


def test_an_assigned_manager_sees_what_the_owner_sees(client, owed_app, admin_h, manager_h):
    owner = _get(client, owed_app, admin_h, "?include_settled=1").get_json()
    manager = _get(client, owed_app, manager_h, "?include_settled=1").get_json()
    assert manager == owner


def test_a_member_sees_only_their_own_line(client, owed_app, member_h):
    body = _get(client, owed_app, member_h, "?include_settled=1").get_json()
    assert [w["worker_id"] for w in body["workers"]] == [owed_app._ids["cuong"]]
    assert body["total_owed"] == "80.00"  # their own figure, nothing of the others


def test_a_restricted_caller_linked_to_no_worker_sees_nothing(client, owed_app, no_pay_h):
    resp = _get(client, owed_app, no_pay_h, "?include_settled=1")
    assert resp.status_code == 200
    assert resp.get_json()["workers"] == []
    assert resp.get_json()["total_owed"] == "0.00"


def test_figures_match_the_two_summary_routes_to_the_cent(client, owed_app, admin_h):
    """earned = labor-monthly-summary total_cost, paid = labor-payments-summary paid."""
    base = f"/api/v1/projects/{owed_app._ids['project']}"
    earned = {
        (w["worker_id"], f"{r['year']}-{r['month']:02d}"): f"{w['total_cost']:.2f}"
        for r in client.get(f"{base}/labor-monthly-summary", headers=admin_h).get_json()["rows"]
        for w in r["workers"]
    }
    paid = {
        (w["worker_id"], f"{m['year']}-{m['month']:02d}"): f"{w['paid']:.2f}"
        for m in client.get(f"{base}/labor-payments-summary", headers=admin_h).get_json()["months"]
        if m["year"] is not None
        for w in m["workers"]
    }
    owed = _get(client, owed_app, admin_h, "?include_settled=1").get_json()["workers"]
    seen = set()
    for w in owed:
        for m in w["months"]:
            key = (w["worker_id"], m["month"])
            seen.add(key)
            assert m["earned"] == earned.get(key, "0.00"), key
            assert m["paid"] == paid.get(key, "0.00"), key
    assert seen == set(earned) | set(paid)


def test_the_number_of_queries_does_not_grow_with_the_workers(client, owed_app, admin_h):
    from app import db

    def count(project: str) -> int:
        statements = []

        def listener(conn, cursor, statement, params, context, executemany):
            statements.append(statement)

        with owed_app.app_context():
            engine = db.engine
            event.listen(engine, "before_cursor_execute", listener)
            try:
                resp = _get(client, owed_app, admin_h, "?include_settled=1", project=project)
            finally:
                event.remove(engine, "before_cursor_execute", listener)
        assert resp.status_code == 200
        return len(statements)

    small, big = count("small"), count("big")
    assert len(_get(client, owed_app, admin_h, "?include_settled=1", project="big").get_json()["workers"]) == 8
    assert big == small


def test_wage_export_carries_these_figures_through_the_app_s_wiring(client, owed_app, admin_h):
    """S3-BE-7 (B9): the wage export's "Đã trả" / "Còn nợ" are this use case's figures, as wired by the app.

    Sơn, September to November: paid 2 520 + 3 140 + 0 = 5 660; still owed 0 + 0 + 1 200 = 1 200,
    never 700: October's 500 overpaid is not netted against November.
    """
    from io import BytesIO

    import openpyxl

    resp = client.get(
        f"/api/v1/projects/{owed_app._ids['project']}/labor-export",
        query_string={"from": "2026-09", "to": "2026-11", "format": "xlsx", "locale": "vi"},
        headers=admin_h,
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    rows = list(openpyxl.load_workbook(BytesIO(resp.data)).worksheets[0].iter_rows(values_only=True))
    header = next(r for r in rows if r and r[0] == "Nhân công")
    assert header[-2:] == ("Đã trả", "Còn nợ")
    son = next(r for r in rows if r and r[0] == "Hoàng Văn Sơn")
    assert (son[-2], son[-1]) == (5660, 1200)


# ---------------------------------------------------------------------------
# The project's month table (S3-BE-11, TL review C3): block 1 of the site page
# ---------------------------------------------------------------------------


def test_month_table_adds_every_worker_and_never_nets(client, owed_app, admin_h):
    """Settled workers count too (Eve's September); October's 500 paid ahead by Sơn is
    overpaid and never settles Dung's 300 of the same month."""
    body = _get(client, owed_app, admin_h).get_json()
    assert body["by_month"] == [
        {"month": "2026-09", "earned": "2620.00", "paid": "2620.00", "owed": "0.00", "overpaid": "0.00"},
        {"month": "2026-10", "earned": "2940.00", "paid": "3140.00", "owed": "300.00", "overpaid": "500.00"},
        {"month": "2026-11", "earned": "1880.00", "paid": "300.00", "owed": "1580.00", "overpaid": "0.00"},
    ]
    assert body["totals"] == {"earned": "7440.00", "paid": "6060.00", "owed": "1880.00", "overpaid": "500.00"}
    assert body["totals"]["owed"] == body["total_owed"]
    assert body["paid_without_month"] == "150.00"  # Bao's payment with no month settles none


def test_month_table_owed_is_the_site_labor_unpaid(client, owed_app, admin_h):
    project = client.get(f"/api/v1/projects/{owed_app._ids['project']}", headers=admin_h).get_json()
    project = project.get("project", project)
    totals = _get(client, owed_app, admin_h).get_json()["totals"]
    assert f"{float(project['labor_unpaid']):.2f}" == totals["owed"]


def test_month_table_of_a_member_is_their_own(client, owed_app, member_h):
    body = _get(client, owed_app, member_h).get_json()
    assert body["by_month"] == [
        {"month": "2026-11", "earned": "180.00", "paid": "100.00", "owed": "80.00", "overpaid": "0.00"}
    ]
    assert body["totals"]["owed"] == body["total_owed"] == "80.00"
    assert body["paid_without_month"] is None


def test_month_table_follows_the_month_filter(client, owed_app, admin_h):
    body = _get(client, owed_app, admin_h, "?month=2026-10").get_json()
    assert [r["month"] for r in body["by_month"]] == ["2026-10"]
    assert body["totals"]["owed"] == "300.00" and body["totals"]["overpaid"] == "500.00"
