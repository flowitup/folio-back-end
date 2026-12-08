"""API tests for POST /projects/<id>/labor-payments/bulk ("Trả cả tháng", C2, S3-BE-2).

Tech Lead decision dev/tl-be2-decision.md §7 A (SQLite; the locks are no-ops here, the
PostgreSQL cases run by hand on the scratch database). Every test builds its own site, so
the balances of one test never leak into another.

Site of most tests (daily rates, November 2026 full days, earned):
Hoàng Văn Sơn 120 € x 10 = 1 200 (October overpaid 500), Bao 100 x 5 = 500 (200 paid),
Cuong 90 x 2 = 180, Dung 100 x 3 = 300 (inactive). Owed for November: 1 200 + 300 + 180 + 300.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest import mock
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.infrastructure.database.models import ProjectModel, UserModel
from app.infrastructure.database.models.invoice import InvoiceModel
from app.infrastructure.database.models.labor_bulk_payment_batch import LaborBulkPaymentBatchModel
from app.infrastructure.database.models.labor_entry import LaborEntryModel
from app.infrastructure.database.models.payment_method import PaymentMethodModel
from app.infrastructure.database.models.worker import WorkerModel
from tests.auth_login_helper import mint_access_token
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy

NOV = "2026-11"


def _weekdays(month: str, count: int, skip: int = 0) -> list[date]:
    year, mon = (int(part) for part in month.split("-"))
    days = [date(year, mon, d) for d in range(1, calendar.monthrange(year, mon)[1] + 1)]
    return [d for d in days if d.weekday() < 5][skip : skip + count]


@pytest.fixture(scope="module")
def pm_app():
    from app import create_app, db
    from config import TestingConfig

    class PayMonthTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(PayMonthTestConfig)
    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="pm_admin@test.com", is_active=True, display_name="Admin An")
        admin2 = UserModel(email="pm_admin2@test.com", is_active=True, display_name="Admin Bình")
        manager = UserModel(email="pm_manager@test.com", is_active=True, display_name="Bob")
        member = UserModel(email="pm_member@test.com", is_active=True)
        db.session.add_all([admin, admin2, manager, member])
        db.session.flush()
        company_id = company_for_projects(db.session, admin.id)
        seed_project = ProjectModel(name="PM seed", owner_id=admin.id, company_id=company_id)
        db.session.add(seed_project)
        db.session.commit()
        test_app._users = {"admin": admin.id, "admin2": admin2.id, "manager": manager.id, "member": member.id}
        test_app._company_id = company_id
        roles = {admin.id: "admin", admin2.id: "admin", manager.id: "manager", member.id: "member"}
    seed_company_tenancy(test_app, roles=roles)
    yield test_app
    with test_app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture(scope="module")
def client(pm_app):
    return pm_app.test_client()


def _h(client, email: str) -> dict:
    return {"Authorization": f"Bearer {mint_access_token(client, email)}"}


@pytest.fixture(scope="module")
def admin_h(client):
    return _h(client, "pm_admin@test.com")


@pytest.fixture(scope="module")
def manager_h(client):
    return _h(client, "pm_manager@test.com")


@pytest.fixture(scope="module")
def member_h(client):
    return _h(client, "pm_member@test.com")


def _site(pm_app, client, admin_h, name: str = "Site", prefix: str = "PM") -> dict:
    """A fresh site with the four workers of the module docstring; returns ids."""
    from app import db

    with pm_app.app_context():
        project = ProjectModel(
            name=f"{name} {uuid4().hex[:6]}",
            owner_id=pm_app._users["admin"],
            company_id=pm_app._company_id,
            invoice_prefix=prefix,
        )
        db.session.add(project)
        db.session.flush()
        son = WorkerModel(project_id=project.id, name="Hoàng Văn Sơn", daily_rate=120)
        bao = WorkerModel(project_id=project.id, name="Bao", daily_rate=100)
        cuong = WorkerModel(project_id=project.id, name="Cuong", daily_rate=90, user_id=pm_app._users["member"])
        dung = WorkerModel(project_id=project.id, name="Dung", daily_rate=100)
        db.session.add_all([son, bao, cuong, dung])
        db.session.flush()
        for worker, month, days in (
            (son, "2026-10", 22),
            (son, NOV, 10),
            (bao, NOV, 5),
            (cuong, NOV, 2),
            (dung, NOV, 3),
        ):
            for day in _weekdays(month, days):
                db.session.add(LaborEntryModel(worker_id=worker.id, date=day, shift_type="full", supplement_hours=0))
        for uid in (pm_app._users["manager"], pm_app._users["member"]):
            db.session.execute(
                text("INSERT INTO user_projects (user_id, project_id, assigned_at) VALUES (:uid, :pid, :at)"),
                {"uid": str(uid), "pid": str(project.id), "at": datetime.now(timezone.utc)},
            )
        db.session.commit()
        ids = {"project": str(project.id), "son": str(son.id), "bao": str(bao.id), "cuong": str(cuong.id)}
        ids["dung"] = str(dung.id)
        dung_id = dung.id
    _single(client, admin_h, ids, "son", "3140", "2026-10")  # October overpaid by 500
    _single(client, admin_h, ids, "bao", "200", NOV)
    with pm_app.app_context():
        db.session.query(WorkerModel).filter_by(id=dung_id).update({"is_active": False})
        db.session.commit()
    return ids


def _single(client, headers, ids, worker: str, amount: str, month: str | None, method_id=None):
    body = {
        "type": "labor",
        "issue_date": "2026-12-01",
        "recipient_name": "x",
        "items": [{"description": "Lương", "quantity": 1, "unit_price": float(amount)}],
        "worker_id": ids[worker],
    }
    if month:
        body["service_month"] = f"{month}-01"
    if method_id:
        body["payment_method_id"] = method_id
    resp = client.post(f"/api/v1/projects/{ids['project']}/invoices", json=body, headers=headers)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()


def _preview(client, headers, ids, month: str = NOV) -> dict:
    resp = client.get(f"/api/v1/projects/{ids['project']}/labor-owed-workers?month={month}", headers=headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


def _expected(preview: dict, skip: tuple = ()) -> list[dict]:
    return [{"worker_id": w["worker_id"], "amount": w["owed"]} for w in preview["workers"] if w["name"] not in skip]


def _pay(client, headers, ids, expected, key=None, month: str = NOV, method_id=None, issue="2026-12-08"):
    body = {
        "service_month": f"{month}-01",
        "issue_date": issue,
        "payment_method_id": method_id,
        "idempotency_key": str(key or uuid4()),
        "expected": expected,
    }
    return client.post(f"/api/v1/projects/{ids['project']}/labor-payments/bulk", json=body, headers=headers)


def _counts(pm_app, ids) -> tuple[int, int]:
    from app import db

    from uuid import UUID

    with pm_app.app_context():
        pid = UUID(ids["project"])
        invoices = db.session.query(InvoiceModel).filter_by(project_id=pid).count()
        batches = db.session.query(LaborBulkPaymentBatchModel).filter_by(project_id=pid).count()
    return invoices, batches


# --- A2, A3, A12, A15: the happy path -------------------------------------------------


def test_pays_every_owed_worker_of_the_month_one_row_each(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="HP")
    preview = _preview(client, admin_h, ids)
    assert preview["total_owed"] == "1980.00"
    before, _ = _counts(pm_app, ids)

    resp = _pay(client, admin_h, ids, _expected(preview))
    assert resp.status_code == 201, resp.get_data(as_text=True)
    body = resp.get_json()
    assert (body["count"], body["total"], body["service_month"]) == (4, "1980.00", "2026-11-01")
    assert "replayed" not in body and "month_closed" not in body

    rows = body["invoices"]
    by_worker = {r["worker_id"]: r for r in rows}
    assert [r["worker_id"] for r in rows] == [w["worker_id"] for w in preview["workers"]]  # request order
    son = by_worker[ids["son"]]
    assert son["type"] == "labor"
    assert son["service_month"] == "2026-11-01"
    assert son["issue_date"] == "2026-12-08"
    assert son["recipient_name"] == "Hoàng Văn Sơn"
    assert son["payment_method_id"] is None
    assert len(son["items"]) == 1
    assert son["items"][0]["description"] == "Hoàng Văn Sơn"  # no description sent: the name
    assert Decimal(str(son["items"][0]["quantity"])) == 1
    assert Decimal(str(son["total_amount"])) == Decimal("1200")
    assert ids["dung"] in by_worker  # inactive and owed: paid like the others

    numbers = sorted(int(r["invoice_number"].rsplit("-", 1)[1]) for r in rows)
    assert numbers == list(range(numbers[0], numbers[0] + 4))  # consecutive, no gap
    assert _counts(pm_app, ids) == (before + 4, 1)

    after = _preview(client, admin_h, ids)
    assert (after["workers"], after["total_owed"]) == ([], "0.00")
    # October stays overpaid 500, untouched (each month stands alone).
    son_all = next(
        w
        for w in client.get(
            f"/api/v1/projects/{ids['project']}/labor-owed-workers?include_settled=1", headers=admin_h
        ).get_json()["workers"]
        if w["name"] == "Hoàng Văn Sơn"
    )
    assert son_all["overpaid"] == "500.00"
    # labor-payments-summary agrees to the cent.
    summary = client.get(f"/api/v1/projects/{ids['project']}/labor-payments-summary", headers=admin_h).get_json()
    nov = next(m for m in summary["months"] if (m["year"], m["month"]) == (2026, 11))
    assert Decimal(str(nov["total_paid"])).quantize(Decimal("0.01")) == Decimal("2180.00")  # 200 before + 1 980


def test_a_subset_pays_only_the_kept_workers_the_others_stay_owed(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="SB")
    preview = _preview(client, admin_h, ids)
    resp = _pay(client, admin_h, ids, _expected(preview, skip=("Cuong",)))
    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert (resp.get_json()["count"], resp.get_json()["total"]) == (3, "1800.00")
    after = _preview(client, admin_h, ids)
    assert [(w["name"], w["owed"]) for w in after["workers"]] == [("Cuong", "180.00")]


def test_the_line_text_of_the_platform_is_kept(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="DS")
    preview = _preview(client, admin_h, ids)
    expected = _expected(preview)
    for line in expected:
        line["description"] = "Thanh toán nhân công tháng 11/2026"
    expected[1]["description"] = "   "  # blank → the worker's name
    body = _pay(client, admin_h, ids, expected).get_json()
    texts = [r["items"][0]["description"] for r in body["invoices"]]
    assert texts[0] == "Thanh toán nhân công tháng 11/2026"
    assert texts[1] == preview["workers"][1]["name"]


# --- A4: all or nothing ---------------------------------------------------------------


def test_a_failing_third_row_writes_nothing_and_the_same_key_then_succeeds(pm_app, client, admin_h):
    from app.application.invoice.create_invoice import CreateInvoiceUseCase

    ids = _site(pm_app, client, admin_h, prefix="AT")
    preview = _preview(client, admin_h, ids)
    before = _counts(pm_app, ids)
    key = uuid4()
    real = CreateInvoiceUseCase.prepare
    calls = {"n": 0}

    def third_fails(self, request):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("row 3 fails")
        return real(self, request)

    with mock.patch.object(CreateInvoiceUseCase, "prepare", third_fails):
        with pytest.raises(RuntimeError):
            _pay(client, admin_h, ids, _expected(preview), key=key)
    assert _counts(pm_app, ids) == before

    # add_all itself failing: nothing either.
    from app.infrastructure.adapters.sqlalchemy_invoice import SQLAlchemyInvoiceRepository

    with mock.patch.object(SQLAlchemyInvoiceRepository, "add_all", side_effect=RuntimeError("flush fails")):
        with pytest.raises(RuntimeError):
            _pay(client, admin_h, ids, _expected(preview), key=key)
    assert _counts(pm_app, ids) == before

    # The next single payment takes the next number, with no gap left by the failures.
    last = _single(client, admin_h, ids, "bao", "1", "2026-12")
    resp = _pay(client, admin_h, ids, _expected(preview), key=key)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    numbers = sorted(int(r["invoice_number"].rsplit("-", 1)[1]) for r in resp.get_json()["invoices"])
    assert numbers[0] == int(last["invoice_number"].rsplit("-", 1)[1]) + 1


# --- A5, A6: idempotency --------------------------------------------------------------


def test_the_same_key_again_answers_the_stored_result_and_writes_nothing(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="RP")
    preview = _preview(client, admin_h, ids)
    key = uuid4()
    first = _pay(client, admin_h, ids, _expected(preview), key=key)
    assert first.status_code == 201
    counts = _counts(pm_app, ids)
    with mock.patch("app.api.v1.labor.bulk_payment_routes.notify_admins") as bell:
        again = _pay(client, admin_h, ids, _expected(preview), key=key)
    assert again.status_code == 200, again.get_data(as_text=True)
    body = again.get_json()
    assert body["replayed"] is True
    assert [r["id"] for r in body["invoices"]] == [r["id"] for r in first.get_json()["invoices"]]
    assert (body["count"], body["total"], body["batch_id"]) == (4, "1980.00", first.get_json()["batch_id"])
    assert _counts(pm_app, ids) == counts
    bell.assert_not_called()

    gone = first.get_json()["invoices"][0]["id"]
    assert client.delete(f"/api/v1/projects/{ids['project']}/invoices/{gone}", headers=admin_h).status_code == 204
    later = _pay(client, admin_h, ids, _expected(preview), key=key).get_json()
    assert later["count"] == 3 and gone not in [r["id"] for r in later["invoices"]]


def test_the_same_key_with_other_content_is_refused(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="KR")
    preview = _preview(client, admin_h, ids)
    key = uuid4()
    assert _pay(client, admin_h, ids, _expected(preview), key=key).status_code == 201
    counts = _counts(pm_app, ids)
    other = _expected(preview)[:1]
    resp = _pay(client, admin_h, ids, other, key=key)
    assert (resp.status_code, resp.get_json()["error"]) == (409, "idempotency_key_reused")
    resp = _pay(client, admin_h, ids, _expected(preview), key=key, month="2026-10")
    assert (resp.status_code, resp.get_json()["error"]) == (409, "idempotency_key_reused")
    assert _counts(pm_app, ids) == counts


def test_a_new_key_after_a_success_finds_nothing_to_pay(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="NP")
    preview = _preview(client, admin_h, ids)
    assert _pay(client, admin_h, ids, _expected(preview)).status_code == 201
    counts = _counts(pm_app, ids)
    resp = _pay(client, admin_h, ids, _expected(preview))
    assert resp.status_code == 409
    assert resp.get_json() | {"message": ""} == {
        "error": "nothing_to_pay",
        "message": "",
        "workers": [],
        "total_owed": "0.00",
    }
    assert _counts(pm_app, ids) == counts


# --- A7: stale_preview ----------------------------------------------------------------


@pytest.mark.parametrize("case", ["single_payment_between", "cent_off", "not_owed", "other_site", "empty"])
def test_a_preview_that_no_longer_matches_writes_nothing(pm_app, client, admin_h, case):
    ids = _site(pm_app, client, admin_h, prefix="ST")
    preview = _preview(client, admin_h, ids)
    expected = _expected(preview)
    if case == "single_payment_between":
        _single(client, admin_h, ids, "son", "100", NOV)
    elif case == "cent_off":
        expected[0]["amount"] = str(Decimal(expected[0]["amount"]) - Decimal("0.01"))
    elif case == "not_owed":
        expected.append({"worker_id": str(uuid4()), "amount": "10.00"})
    elif case == "other_site":
        other = _site(pm_app, client, admin_h, prefix="OT")
        expected.append({"worker_id": other["son"], "amount": "1200.00"})
    else:
        expected = []
    counts = _counts(pm_app, ids)
    resp = _pay(client, admin_h, ids, expected)
    assert resp.status_code == 409, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["error"] == "stale_preview"
    assert body["workers"] and body["total_owed"] == _preview(client, admin_h, ids)["total_owed"]
    assert _counts(pm_app, ids) == counts


def test_the_post_check_catches_a_payment_landing_between_the_check_and_the_write(pm_app, client, admin_h):
    from app.application.labor import pay_month_usecase as module

    ids = _site(pm_app, client, admin_h, prefix="PC")
    preview = _preview(client, admin_h, ids)
    counts = _counts(pm_app, ids)
    real = module.PayMonthUseCase._month_balances

    def overpaid_after(self, project_id, month):
        balances = real(self, project_id, month)
        balances[module.UUID(ids["son"])] = Decimal("-50.00")  # a payment landed between d and e
        return balances

    with mock.patch.object(module.PayMonthUseCase, "_month_balances", overpaid_after):
        resp = _pay(client, admin_h, ids, _expected(preview))
    assert (resp.status_code, resp.get_json()["error"]) == (409, "stale_preview")
    assert _counts(pm_app, ids) == counts


def test_after_a_bulk_every_paid_month_balances_exactly(pm_app, client, admin_h):
    from app.application.labor import pay_month_usecase as module

    ids = _site(pm_app, client, admin_h, prefix="PB")
    preview = _preview(client, admin_h, ids)
    seen = {}
    real = module.PayMonthUseCase._month_balances

    def spy(self, project_id, month):
        seen.update(real(self, project_id, month))
        return seen

    with mock.patch.object(module.PayMonthUseCase, "_month_balances", spy):
        assert _pay(client, admin_h, ids, _expected(preview)).status_code == 201
    assert {str(k): v for k, v in seen.items() if str(k) in {w["worker_id"] for w in preview["workers"]}} == {
        w["worker_id"]: Decimal("0.00") for w in preview["workers"]
    }


def test_a_real_second_payment_flushed_with_the_batch_refuses_it_and_leaves_nothing(pm_app, client, admin_h):
    """TL MUST-FIX 3 (13:46Z), on real rows: the batch's own flush carries one more labor
    payment for a kept worker, so that month is overpaid after the write. ``owed`` would say
    0 for it; the post-check must read the month's balance (now negative) and refuse."""
    from dataclasses import replace

    from app.infrastructure.adapters.sqlalchemy_invoice import SQLAlchemyInvoiceRepository

    ids = _site(pm_app, client, admin_h, prefix="RX")
    preview = _preview(client, admin_h, ids)
    counts = _counts(pm_app, ids)
    real = SQLAlchemyInvoiceRepository.add_all

    def with_a_second_payment(self, invoices):
        saved = real(self, invoices)
        twin = replace(invoices[0], id=uuid4(), invoice_number=invoices[0].invoice_number + "-X")
        real(self, [twin])
        return saved

    with mock.patch.object(SQLAlchemyInvoiceRepository, "add_all", with_a_second_payment):
        resp = _pay(client, admin_h, ids, _expected(preview))
    assert resp.status_code == 409, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["error"] == "stale_preview"
    assert _counts(pm_app, ids) == counts
    # The fresh list of the answer is read after the roll-back: it is today's preview,
    # not one that counts the refused batch's own rows.
    assert body["total_owed"] == preview["total_owed"] == "1980.00"
    assert {w["worker_id"]: w["owed"] for w in body["workers"]} == {
        w["worker_id"]: w["owed"] for w in preview["workers"]
    }


def test_the_month_balance_of_an_overpaid_worker_is_negative(pm_app, client, admin_h):
    """TL MUST-FIX 3 (13:46Z): the reader of the post-check keeps overpaid months (Sơn's
    October: 22 x 120 = 2 640 earned, 3 140 paid). ``owed`` would give 0 here."""
    from uuid import UUID

    from wiring import get_container

    ids = _site(pm_app, client, admin_h, prefix="OV")
    with pm_app.app_context():
        balances = get_container().pay_month_usecase._month_balances(UUID(ids["project"]), date(2026, 10, 1))
    assert balances[UUID(ids["son"])] == Decimal("-500.00")


def test_without_a_line_text_the_line_says_the_payee_of_the_row(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="NM")
    preview = _preview(client, admin_h, ids)
    expected = [line | {"description": "   "} for line in _expected(preview)]
    resp = _pay(client, admin_h, ids, expected)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    for row in resp.get_json()["invoices"]:
        assert row["items"][0]["description"] == row["recipient_name"]


# --- A9: rights and the payment method -------------------------------------------------


def test_rights_are_those_of_a_single_payment(pm_app, client, admin_h, manager_h, member_h):
    ids = _site(pm_app, client, admin_h, prefix="RG")
    preview = _preview(client, admin_h, ids)
    assert _pay(client, member_h, ids, _expected(preview)).status_code == 403
    assert client.post(f"/api/v1/projects/{ids['project']}/labor-payments/bulk", json={}).status_code == 401  # no token
    resp = _pay(client, manager_h, ids, _expected(preview))
    assert resp.status_code == 201, resp.get_data(as_text=True)


def test_the_payment_method_follows_the_single_payment_rules(pm_app, client, admin_h):
    from app import db

    ids = _site(pm_app, client, admin_h, prefix="PMT")
    preview = _preview(client, admin_h, ids)
    with pm_app.app_context():
        ok = PaymentMethodModel(company_id=pm_app._company_id, label=f"Bank {uuid4().hex[:4]}", is_active=True)
        off = PaymentMethodModel(company_id=pm_app._company_id, label=f"Old {uuid4().hex[:4]}", is_active=False)
        db.session.add_all([ok, off])
        db.session.commit()
        ok_id, off_id, ok_label = str(ok.id), str(off.id), ok.label
    assert _pay(client, admin_h, ids, _expected(preview), method_id=off_id).status_code == 409
    assert _pay(client, admin_h, ids, _expected(preview), method_id=str(uuid4())).status_code == 404
    # A company default never applies on the server: null stays null.
    resp = client.put(
        f"/api/v1/companies/{pm_app._company_id}", json={"default_payment_method_id": ok_id}, headers=admin_h
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = _pay(client, admin_h, ids, _expected(preview, skip=("Bao",))).get_json()
    assert {r["payment_method_id"] for r in body["invoices"]} == {None}
    body = _pay(client, admin_h, ids, _expected(_preview(client, admin_h, ids)), method_id=ok_id).get_json()
    assert {(r["payment_method_id"], r["payment_method_label"]) for r in body["invoices"]} == {(ok_id, ok_label)}


# --- A10, A11: the closed month and the bell ------------------------------------------


def test_a_closed_month_records_one_edit_per_row(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="CL")
    preview = _preview(client, admin_h, ids)
    closed = client.post(
        f"/api/v1/projects/{ids['project']}/labor-month-closures", json={"month": NOV}, headers=admin_h
    )
    assert closed.status_code == 201, closed.get_data(as_text=True)
    resp = _pay(client, admin_h, ids, _expected(preview))
    assert resp.status_code == 201
    body = resp.get_json()
    assert (body["month_closed"], body["closed_months"]) == (True, [NOV])
    closures = client.get(f"/api/v1/projects/{ids['project']}/labor-month-closures", headers=admin_h).get_json()
    closure = next(c for c in closures["closures"] if c["month"] == NOV)
    assert closure["edited_after_close"] == 4


def test_one_bell_line_per_row_and_one_push_per_batch(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="BL")
    preview = _preview(client, admin_h, ids)
    with mock.patch("app.api.v1.labor.bulk_payment_routes.notify_admins") as bell:
        assert _pay(client, admin_h, ids, _expected(preview)).status_code == 201
    assert [c.args[0] for c in bell.call_args_list] == ["invoice_created"] * 4
    assert [c.kwargs["push"] for c in bell.call_args_list] == [True, False, False, False]


# --- A14: validation ------------------------------------------------------------------


@pytest.mark.parametrize("amount", ["1200.001", "0", "-5", "abc"])
def test_malformed_amounts_are_refused(pm_app, client, admin_h, amount):
    ids = _site(pm_app, client, admin_h, prefix="VA")
    counts = _counts(pm_app, ids)
    resp = _pay(client, admin_h, ids, [{"worker_id": ids["son"], "amount": amount}])
    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert _counts(pm_app, ids) == counts


def test_validation_of_the_body(pm_app, client, admin_h):
    ids = _site(pm_app, client, admin_h, prefix="VB")
    twice = [{"worker_id": ids["son"], "amount": "1200.00"}, {"worker_id": ids["son"], "amount": "1200.00"}]
    assert _pay(client, admin_h, ids, twice).status_code == 400
    too_many = [{"worker_id": str(uuid4()), "amount": "1.00"} for _ in range(201)]
    assert _pay(client, admin_h, ids, too_many).status_code == 400
    url = f"/api/v1/projects/{ids['project']}/labor-payments/bulk"
    base = {"service_month": "2026-11-01", "issue_date": "2026-12-08", "idempotency_key": str(uuid4())}
    for broken in (
        {**base, "service_month": "2026-13-01", "expected": []},
        {**base, "issue_date": "08/12/2026", "expected": []},
        {**base, "idempotency_key": "nope", "expected": []},
        {**base, "expected": [{"worker_id": "nope", "amount": "1.00"}]},
    ):
        assert client.post(url, json=broken, headers=admin_h).status_code == 400
    # "1200" equals "1200.00"; "2026-11" is the month too.
    resp = client.post(
        url,
        json={**base, "service_month": "2026-11", "expected": [{"worker_id": ids["son"], "amount": "1200"}]},
        headers=admin_h,
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)


# --- A1, A16: the create path and the lock --------------------------------------------


def test_prepare_writes_nothing_and_execute_creates_once():
    from app.application.invoice.create_invoice import CreateInvoiceRequest, CreateInvoiceUseCase
    from app.domain.entities.invoice import InvoiceType

    repo = mock.MagicMock()
    repo.next_invoice_number.return_value = "INV-2026-0001"
    uc = CreateInvoiceUseCase(repo)
    req = CreateInvoiceRequest(
        project_id=uuid4(),
        created_by=uuid4(),
        type=InvoiceType.LABOR,
        issue_date=date(2026, 12, 8),
        recipient_name="Sơn",
        items=[{"description": "Lương", "quantity": 1, "unit_price": "10"}],
    )
    prepared = uc.prepare(req)
    assert prepared.invoice_number == "INV-2026-0001"
    repo.create.assert_not_called()
    repo.add_all.assert_not_called()

    repo.create.side_effect = lambda inv: inv
    uc.execute(req)
    assert repo.create.call_count == 1


def test_the_project_lock_is_for_no_key_update_on_postgres():
    from sqlalchemy.dialects import postgresql

    from app.infrastructure.adapters.sqlalchemy_labor_bulk_payment_batch import project_lock_statement

    sql = str(project_lock_statement(uuid4()).compile(dialect=postgresql.dialect()))
    assert sql.rstrip().endswith("FOR NO KEY UPDATE")
