"""PostgreSQL only: "Trả cả tháng" under concurrency (Tech Lead decision §7 B, S3-BE-2).

SQLite ignores row locks, so CI skips this module. Run it by hand on a scratch database:

    TEST_DATABASE_URL=postgresql://.../<scratch> pytest tests/integration/database/labor/test_pay_month_postgres.py

The schema is built with ``create_all`` and dropped at the end: never point it at a database
you want to keep.
"""

from __future__ import annotations

import calendar
import os
import threading
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest import mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.requires_postgres

_DB_URL = os.getenv("TEST_DATABASE_URL", "")
if "postgresql" not in _DB_URL:
    pytest.skip("Postgres-only: row locks are no-ops on SQLite", allow_module_level=True)
if not _DB_URL.rsplit("/", 1)[-1].split("?", 1)[0].endswith("_test"):
    # The module drops and rebuilds the public schema: never on a database that is not a scratch one.
    pytest.skip("drops the public schema: only on a database whose name ends in _test", allow_module_level=True)

NOV = "2026-11"


def _weekdays(month: str, count: int) -> list[date]:
    year, mon = (int(part) for part in month.split("-"))
    days = [date(year, mon, d) for d in range(1, calendar.monthrange(year, mon)[1] + 1)]
    return [d for d in days if d.weekday() < 5][:count]


@pytest.fixture(scope="module")
def pg_app():
    from alembic import command

    from app import create_app, db
    from app.infrastructure.database.models import ProjectModel, UserModel
    from config import TestingConfig
    from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy

    class PgConfig(TestingConfig):
        DATABASE_URL = _DB_URL
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    app = create_app(PgConfig)
    with app.app_context():
        # The real schema, from the migrations (create_all cannot build every model on
        # Postgres); a dedicated scratch database is wiped first.
        _reset_schema(db)
        command.upgrade(_alembic_cfg(), "head")
        admin = UserModel(email="pgpm_admin@test.com", is_active=True, display_name="Admin")
        db.session.add(admin)
        db.session.flush()
        company_id = company_for_projects(db.session, admin.id)
        db.session.add(ProjectModel(name="seed", owner_id=admin.id, company_id=company_id))
        db.session.commit()
        app._admin_id, app._company_id = admin.id, company_id
        roles = {admin.id: "admin"}
    seed_company_tenancy(app, roles=roles)
    yield app
    with app.app_context():
        db.session.remove()
        _reset_schema(db)


def _alembic_cfg():
    import pathlib

    from alembic.config import Config

    migrations_dir = pathlib.Path(__file__).parents[4] / "migrations"
    cfg = Config(str(migrations_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(migrations_dir))
    cfg.set_main_option("sqlalchemy.url", _DB_URL)
    return cfg


def _reset_schema(db) -> None:
    db.session.execute(text("DROP SCHEMA public CASCADE"))
    db.session.execute(text("CREATE SCHEMA public"))
    db.session.commit()


@pytest.fixture(scope="module")
def headers(pg_app):
    from tests.auth_login_helper import mint_access_token

    return {"Authorization": f"Bearer {mint_access_token(pg_app.test_client(), 'pgpm_admin@test.com')}"}


def _site(pg_app, workers: int = 4, method: bool = False) -> dict:
    from app import db
    from app.infrastructure.database.models import ProjectModel
    from app.infrastructure.database.models.labor_entry import LaborEntryModel
    from app.infrastructure.database.models.payment_method import PaymentMethodModel
    from app.infrastructure.database.models.worker import WorkerModel

    with pg_app.app_context():
        project = ProjectModel(
            name=f"PG {uuid4().hex[:6]}", owner_id=pg_app._admin_id, company_id=pg_app._company_id, invoice_prefix="PG"
        )
        db.session.add(project)
        db.session.flush()
        ids = {"project": str(project.id), "workers": []}
        for i in range(workers):
            w = WorkerModel(project_id=project.id, name=f"Thợ {i}", daily_rate=100 + i)
            db.session.add(w)
            db.session.flush()
            for day in _weekdays(NOV, 3 + i):
                db.session.add(LaborEntryModel(worker_id=w.id, date=day, shift_type="full", supplement_hours=0))
            ids["workers"].append(str(w.id))
        if method:
            pm = PaymentMethodModel(company_id=pg_app._company_id, label=f"VCB {uuid4().hex[:6]}", is_active=True)
            db.session.add(pm)
            db.session.flush()
            ids["method"] = str(pm.id)
        db.session.commit()
    return ids


def _expected(pg_app, headers, ids) -> list[dict]:
    resp = pg_app.test_client().get(
        f"/api/v1/projects/{ids['project']}/labor-owed-workers?month={NOV}", headers=headers
    )
    assert resp.status_code == 200
    return [{"worker_id": w["worker_id"], "amount": w["owed"]} for w in resp.get_json()["workers"]]


def _post(pg_app, headers, ids, expected, key, method=None):
    body = {
        "service_month": f"{NOV}-01",
        "issue_date": "2026-12-08",
        "payment_method_id": method,
        "idempotency_key": str(key),
        "expected": expected,
    }
    return pg_app.test_client().post(
        f"/api/v1/projects/{ids['project']}/labor-payments/bulk", json=body, headers=headers
    )


def _together(*calls):
    """Run the calls in threads started together; return their results in order."""
    results: list = [None] * len(calls)
    barrier = threading.Barrier(len(calls))

    def run(i, fn):
        barrier.wait()
        try:
            results[i] = fn()
        except Exception as exc:  # pragma: no cover - reported by the assertion below
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i, fn), name=f"t{i}") for i, fn in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results


def _invoices(pg_app, ids) -> list[str]:
    from app import db

    with pg_app.app_context():
        rows = db.session.execute(
            text("SELECT invoice_number FROM invoices WHERE project_id = :p ORDER BY invoice_number"),
            {"p": ids["project"]},
        ).all()
    return [r[0] for r in rows]


def _batches(pg_app, ids) -> int:
    from app import db

    with pg_app.app_context():
        return db.session.execute(
            text("SELECT count(*) FROM labor_bulk_payment_batches WHERE project_id = :p"), {"p": ids["project"]}
        ).scalar()


def _consecutive(numbers: list[str]) -> bool:
    n = sorted(int(x.rsplit("-", 1)[1]) for x in numbers)
    return n == list(range(n[0], n[0] + len(n)))


def test_b1_two_posts_two_keys_one_pays_the_other_finds_nothing(pg_app, headers):
    ids = _site(pg_app)
    expected = _expected(pg_app, headers, ids)
    a, b = _together(
        lambda: _post(pg_app, headers, ids, expected, uuid4()), lambda: _post(pg_app, headers, ids, expected, uuid4())
    )
    statuses = sorted([a.status_code, b.status_code])
    assert statuses == [201, 409], (a.get_data(as_text=True), b.get_data(as_text=True))
    loser = a if a.status_code == 409 else b
    assert loser.get_json()["error"] == "nothing_to_pay"
    numbers = _invoices(pg_app, ids)
    assert len(numbers) == 4 and len(set(numbers)) == 4 and _consecutive(numbers)
    assert _batches(pg_app, ids) == 1


def test_b2_two_posts_same_key_one_writes_the_other_replays(pg_app, headers):
    ids = _site(pg_app)
    expected = _expected(pg_app, headers, ids)
    key = uuid4()
    a, b = _together(
        lambda: _post(pg_app, headers, ids, expected, key), lambda: _post(pg_app, headers, ids, expected, key)
    )
    assert sorted([a.status_code, b.status_code]) == [200, 201], (a.get_data(as_text=True), b.get_data(as_text=True))
    replay = a if a.status_code == 200 else b
    first = b if replay is a else a
    assert replay.get_json()["replayed"] is True
    assert [r["id"] for r in replay.get_json()["invoices"]] == [r["id"] for r in first.get_json()["invoices"]]
    assert len(_invoices(pg_app, ids)) == 4
    assert _batches(pg_app, ids) == 1


def test_b3_a_single_payment_committed_between_check_and_write_makes_the_bulk_stale(pg_app, headers):
    from app.application.invoice.create_invoice import CreateInvoiceUseCase

    ids = _site(pg_app)
    expected = _expected(pg_app, headers, ids)
    real = CreateInvoiceUseCase.prepare
    passed_check, single_done = threading.Event(), threading.Event()

    def held_prepare(self, request):
        if threading.current_thread().name == "bulk" and not passed_check.is_set():
            passed_check.set()
            assert single_done.wait(timeout=30)
        return real(self, request)

    out: dict = {}

    def bulk():
        out["bulk"] = _post(pg_app, headers, ids, expected, uuid4())

    def single():
        assert passed_check.wait(timeout=30)
        body = {
            "type": "labor",
            "issue_date": "2026-12-08",
            "recipient_name": "x",
            "items": [{"description": "Lương", "quantity": 1, "unit_price": 50}],
            "worker_id": ids["workers"][0],
            "service_month": f"{NOV}-01",
        }
        out["single"] = pg_app.test_client().post(
            f"/api/v1/projects/{ids['project']}/invoices", json=body, headers=headers
        )
        single_done.set()

    with mock.patch.object(CreateInvoiceUseCase, "prepare", held_prepare):
        tb = threading.Thread(target=bulk, name="bulk")
        ts = threading.Thread(target=single, name="single")
        tb.start()
        ts.start()
        ts.join(timeout=60)
        tb.join(timeout=60)
    assert out["single"].status_code == 201, out["single"].get_data(as_text=True)
    assert out["bulk"].status_code == 409, out["bulk"].get_data(as_text=True)
    assert out["bulk"].get_json()["error"] == "stale_preview"
    assert len(_invoices(pg_app, ids)) == 1  # the single payment only
    assert _batches(pg_app, ids) == 0
    # The fresh list of the 409 is the committed state (read after the roll-back): the
    # first worker owes 50.00 less, the others are unchanged; never the batch's own rows.
    fresh = {w["worker_id"]: w["amount"] for w in _expected(pg_app, headers, ids)}
    sent = {w["worker_id"]: w["owed"] for w in out["bulk"].get_json()["workers"]}
    assert sent == fresh
    before = {w["worker_id"]: w["amount"] for w in expected}
    first = str(ids["workers"][0])
    assert Decimal(fresh[first]) == Decimal(before[first]) - Decimal("50.00")
    assert all(fresh[w] == before[w] for w in before if w != first)


def test_b4_no_deadlock_between_a_bulk_and_a_single_payment_with_the_same_method(pg_app, headers):
    for _ in range(20):
        ids = _site(pg_app, workers=3, method=True)
        expected = _expected(pg_app, headers, ids)
        single_body = {
            "type": "labor",
            "issue_date": "2026-12-08",
            "recipient_name": "x",
            "items": [{"description": "Lương", "quantity": 1, "unit_price": 1}],
            "worker_id": ids["workers"][0],
            "service_month": "2026-12-01",  # another month: never makes the bulk stale
            "payment_method_id": ids["method"],
        }
        bulk, single = _together(
            lambda: _post(pg_app, headers, ids, expected, uuid4(), method=ids["method"]),
            lambda: pg_app.test_client().post(
                f"/api/v1/projects/{ids['project']}/invoices", json=single_body, headers=headers
            ),
        )
        assert bulk.status_code == 201, bulk.get_data(as_text=True)
        assert single.status_code == 201, single.get_data(as_text=True)
        numbers = _invoices(pg_app, ids)
        assert len(numbers) == 4 and len(set(numbers)) == 4


def test_b5_row_three_failing_writes_nothing_and_gives_the_numbers_back(pg_app, headers):
    from app import db
    from app.application.invoice.create_invoice import CreateInvoiceUseCase

    ids = _site(pg_app)
    expected = _expected(pg_app, headers, ids)

    def counter():
        with pg_app.app_context():
            return db.session.execute(
                text("SELECT coalesce(max(next_value), 0) FROM invoice_number_counters WHERE project_id = :p"),
                {"p": ids["project"]},
            ).scalar()

    before = counter()
    real = CreateInvoiceUseCase.prepare
    calls = {"n": 0}

    def third_fails(self, request):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("row 3 fails")
        return real(self, request)

    with mock.patch.object(CreateInvoiceUseCase, "prepare", third_fails):
        with pytest.raises(RuntimeError):
            _post(pg_app, headers, ids, expected, uuid4())
    assert _invoices(pg_app, ids) == []
    assert _batches(pg_app, ids) == 0
    assert counter() == before
    resp = _post(pg_app, headers, ids, expected, uuid4())
    assert resp.status_code == 201 and _consecutive(_invoices(pg_app, ids))
    assert UUID(resp.get_json()["batch_id"])
    assert datetime.now(timezone.utc)  # the run's clock, for the log
