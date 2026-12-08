"""B8: a worker sees only today's crew of the site (owner 11:40, po.md §12).

GET /projects/<id>/labor/roster for a restricted member (no
``project:manage_labor``, no ``project:view_pay``: see ``labor_scope_for``):

  - the requested day is today (``business_today()``): only the workers with an
    attendance entry that day, logged or waiting for approval; a worker with no
    entry ("absent") is not listed, the caller's own line included; nobody
    logged yet gives an empty list;
  - any other day: the caller's own line only, and only when it has an entry.

Company admins and assigned managers get exactly what they got before: the
route's rows equal the use case's unfiltered rows (the route was a plain
pass-through of the use case before B8), on today and on other days.

"Today" is pinned by monkeypatching ``roster_routes.business_today``.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from app.infrastructure.database.models import ProjectModel, UserModel, WorkerModel
from app.infrastructure.database.models.company import CompanyModel
from app.infrastructure.database.models.labor_entry import LaborEntryModel
from app.infrastructure.database.models.user_company_access import UserCompanyAccessModel
from tests.auth_login_helper import mint_access_token

TODAY = date(2026, 4, 6)
YESTERDAY = date(2026, 4, 5)
TOMORROW = date(2026, 4, 7)


@pytest.fixture(scope="module")
def b8_app():
    from app import create_app, db
    from config import TestingConfig

    class B8TestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(B8TestConfig)

    with test_app.app_context():
        db.create_all()
        now = datetime.now(timezone.utc)

        def user(email: str) -> UserModel:
            u = UserModel(email=email, is_active=True)
            db.session.add(u)
            return u

        admin = user("b8_admin@test.com")
        manager = user("b8_manager@test.com")
        member_linked = user("b8_member_linked@test.com")
        member_logged = user("b8_member_logged@test.com")
        member_unlinked = user("b8_member_unlinked@test.com")
        db.session.flush()

        company = CompanyModel(
            id=uuid4(),
            legal_name="B8 Co",
            address="8 rue B",
            created_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(company)
        db.session.flush()

        project = ProjectModel(name="B8 Site", owner_id=admin.id, company_id=company.id)
        db.session.add(project)
        db.session.flush()

        roles = {
            admin.id: "admin",
            manager.id: "manager",
            member_linked.id: "member",
            member_logged.id: "member",
            member_unlinked.id: "member",
        }
        db.session.add_all(
            [
                UserCompanyAccessModel(user_id=uid, company_id=company.id, role=role, is_primary=True, attached_at=now)
                for uid, role in roles.items()
            ]
        )
        db.session.flush()

        from sqlalchemy import text as _text

        for uid in (manager.id, member_linked.id, member_logged.id, member_unlinked.id):
            db.session.execute(
                _text("INSERT INTO user_projects (user_id, project_id, assigned_at) VALUES (:uid, :pid, :at)"),
                {"uid": str(uid), "pid": str(project.id), "at": now},
            )

        # Today: one validated day (linked to member_logged), one waiting for approval.
        # Yesterday only: one idle worker and the worker linked to member_linked.
        w_logged = WorkerModel(project_id=project.id, name="Logged Today", daily_rate=100, user_id=member_logged.id)
        w_waiting = WorkerModel(project_id=project.id, name="Waiting Today", daily_rate=90)
        w_idle = WorkerModel(project_id=project.id, name="Idle Today", daily_rate=80)
        w_own = WorkerModel(project_id=project.id, name="Own Worker", daily_rate=70, user_id=member_linked.id)
        db.session.add_all([w_logged, w_waiting, w_idle, w_own])
        db.session.flush()

        db.session.add_all(
            [
                LaborEntryModel(
                    worker_id=w_logged.id, date=TODAY, shift_type="full", supplement_hours=0, status="validated"
                ),
                LaborEntryModel(
                    worker_id=w_waiting.id, date=TODAY, shift_type=None, supplement_hours=2, status="pending"
                ),
                LaborEntryModel(
                    worker_id=w_idle.id, date=YESTERDAY, shift_type="full", supplement_hours=0, status="validated"
                ),
                LaborEntryModel(
                    worker_id=w_own.id, date=YESTERDAY, shift_type="half", supplement_hours=0, status="validated"
                ),
            ]
        )
        db.session.commit()

        from app.infrastructure.adapters.flask_session import FlaskSessionManager
        from app.infrastructure.adapters.jwt_issuer import JWTTokenIssuer
        from app.infrastructure.adapters.sqlalchemy_labor_entry import SQLAlchemyLaborEntryRepository
        from app.infrastructure.adapters.sqlalchemy_project import SQLAlchemyProjectRepository
        from app.infrastructure.adapters.sqlalchemy_user import SQLAlchemyUserRepository
        from app.infrastructure.adapters.sqlalchemy_worker import SQLAlchemyWorkerRepository
        from app.infrastructure.database.repositories.sqlalchemy_authz_reader import SqlAlchemyAuthzReader
        from app.infrastructure.database.repositories.sqlalchemy_company_repository import (
            SqlAlchemyCompanyRepository,
        )
        from app.infrastructure.database.repositories.sqlalchemy_user_company_access_repository import (
            SqlAlchemyUserCompanyAccessRepository,
        )
        from wiring import configure_container, get_container

        configure_container(
            user_repository=SQLAlchemyUserRepository(db.session),
            project_repository=SQLAlchemyProjectRepository(db.session),
            token_issuer=JWTTokenIssuer(),
            session_manager=FlaskSessionManager(),
            worker_repository=SQLAlchemyWorkerRepository(db.session),
            labor_entry_repository=SQLAlchemyLaborEntryRepository(db.session),
        )
        _c = get_container()
        _c.company_repo = SqlAlchemyCompanyRepository(db.session)
        _c.user_company_access_repo = SqlAlchemyUserCompanyAccessRepository(db.session)
        _c.authz_reader = SqlAlchemyAuthzReader(db.session)

        from app.application.labor.get_day_roster_usecase import GetDayRosterUseCase

        _c.get_day_roster_usecase = GetDayRosterUseCase(
            worker_repo=_c.worker_repository,
            entry_repo=_c.labor_entry_repository,
            authz_reader=_c.authz_reader,
        )

        test_app._ids = {
            "project": project.id,
            "admin": admin.id,
            "manager": manager.id,
            "w_logged": str(w_logged.id),
            "w_waiting": str(w_waiting.id),
            "w_idle": str(w_idle.id),
            "w_own": str(w_own.id),
        }

        db.session.expunge_all()

        yield test_app

        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(b8_app):
    return b8_app.test_client()


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr("app.api.v1.labor.roster_routes.business_today", lambda: TODAY)


def _h(client, who: str) -> dict:
    return {"Authorization": f"Bearer {mint_access_token(client, f'b8_{who}@test.com')}"}


def _get(client, app, who: str, day: date) -> list[dict]:
    resp = client.get(
        f"/api/v1/projects/{app._ids['project']}/labor/roster",
        query_string={"date": day.isoformat()},
        headers=_h(client, who),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["rows"]


def _ids(rows: list[dict]) -> list[str]:
    return sorted(r["worker_id"] for r in rows)


# ---------------------------------------------------------------------------
# A restricted member, today: the logged crew only.
# ---------------------------------------------------------------------------


def test_member_today_sees_only_the_workers_logged_today(client, b8_app):
    rows = _get(client, b8_app, "member_linked", TODAY)
    assert _ids(rows) == sorted([b8_app._ids["w_logged"], b8_app._ids["w_waiting"]])
    assert {r["worker_id"]: r["status"] for r in rows} == {
        b8_app._ids["w_logged"]: "present",
        b8_app._ids["w_waiting"]: "pending",
    }
    # The caller's own worker has no entry today: not listed either ("people not logged are not listed").
    assert b8_app._ids["w_own"] not in _ids(rows)


def test_member_rows_keep_the_whitelist(client, b8_app):
    for row in _get(client, b8_app, "member_linked", TODAY):
        assert set(row) == {"worker_id", "name", "status", "hours", "day_type"}


def test_member_logged_today_is_listed_once(client, b8_app):
    rows = _get(client, b8_app, "member_logged", TODAY)
    assert _ids(rows) == sorted([b8_app._ids["w_logged"], b8_app._ids["w_waiting"]])


def test_member_without_a_linked_worker_today_sees_the_logged_crew(client, b8_app):
    rows = _get(client, b8_app, "member_unlinked", TODAY)
    assert _ids(rows) == sorted([b8_app._ids["w_logged"], b8_app._ids["w_waiting"]])


def test_nobody_logged_today_gives_an_empty_list(client, b8_app, monkeypatch):
    monkeypatch.setattr("app.api.v1.labor.roster_routes.business_today", lambda: TOMORROW)
    assert _get(client, b8_app, "member_linked", TOMORROW) == []


# ---------------------------------------------------------------------------
# A restricted member, another day: their own line only, when it has an entry.
# ---------------------------------------------------------------------------


def test_member_another_day_sees_only_their_own_logged_line(client, b8_app):
    rows = _get(client, b8_app, "member_linked", YESTERDAY)
    # w_idle also worked yesterday: not shown to a member asking another day.
    assert _ids(rows) == [b8_app._ids["w_own"]]
    assert rows[0]["status"] == "present"


def test_member_another_day_without_own_entry_sees_nobody(client, b8_app):
    assert _get(client, b8_app, "member_linked", TOMORROW) == []
    assert _get(client, b8_app, "member_logged", YESTERDAY) == []
    assert _get(client, b8_app, "member_unlinked", YESTERDAY) == []


# ---------------------------------------------------------------------------
# Admins and managers: unchanged (route rows == the use case's unfiltered rows).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["admin", "manager"])
@pytest.mark.parametrize("day", [TODAY, YESTERDAY, TOMORROW])
def test_admin_and_manager_answers_are_unchanged(client, b8_app, who, day):
    from app.application.labor.get_day_roster_usecase import GetDayRosterRequest
    from wiring import get_container

    after = _get(client, b8_app, who, day)
    with b8_app.app_context():
        before_rows = get_container().get_day_roster_usecase.execute(
            GetDayRosterRequest(project_id=b8_app._ids["project"], date=day, caller_user_id=b8_app._ids[who])
        )
    before = [
        {"worker_id": str(r.worker_id), "name": r.name, "status": r.status, "hours": r.hours, "day_type": r.day_type}
        for r in before_rows
    ]
    assert after == before
    # The whole roster: the four workers, absent ones included.
    assert _ids(after) == sorted(
        [b8_app._ids["w_logged"], b8_app._ids["w_waiting"], b8_app._ids["w_idle"], b8_app._ids["w_own"]]
    )
