"""D1, scope A (owner card answered 2026-12-08 17:36Z): a worker gets the site's team by name and role only.

GET /projects/<id>/members and GET /projects/<id>/users, for a worker of the site: a caller in
B8's restricted scope (``labor_scope_for``: no ``project:manage_labor`` and no
``project:view_pay``) who is ALSO linked to a worker row of that site:

  - every row is still listed, with the same keys, ids, names, roles and dates;
  - the e-mail and the phone of the other rows are null; the caller's own row keeps them.

Everyone else reads every contact as before (each row's e-mail and phone equal the stored ones):
company admins and managers (linked to a worker row or not), ``view_pay`` holders (linked or
not), and a plain member who is not linked to a worker row of THIS site (linked to none, or to a
worker row of another site only).
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.infrastructure.database.models import ProjectModel, UserModel, WorkerModel
from app.infrastructure.database.models.associations import user_projects
from app.infrastructure.database.models.company import CompanyModel
from app.infrastructure.database.models.user_company_access import UserCompanyAccessModel
from tests.auth_login_helper import mint_access_token

# who: (display name, company role, assigned to the site, worker row on: "site", "other" or None)
PEOPLE = {
    "admin": ("Chị Admin", "admin", False, None),
    "manager": ("Anh Quản Lý", "manager", True, "site"),
    "worker": ("Thợ Một", "member", True, "site"),
    "unlinked": ("Thợ Hai", "member", True, None),
    "elsewhere": ("Thợ Ba", "member", True, "other"),
    "viewpay": ("Kế Toán", "member", True, "site"),
}


@pytest.fixture(scope="module")
def d1_app():
    from app import create_app, db
    from config import TestingConfig

    class D1TestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(D1TestConfig)

    with test_app.app_context():
        db.create_all()
        now = datetime.now(timezone.utc)

        users = {}
        for n, (who, (name, _role, _assigned, _worker_on)) in enumerate(PEOPLE.items(), start=1):
            users[who] = UserModel(
                email=f"d1_{who}@test.com", display_name=name, phone=f"+8490000000{n}", is_active=True
            )
            db.session.add(users[who])
        db.session.flush()

        company = CompanyModel(
            id=uuid4(),
            legal_name="D1 Co",
            address="1 rue D",
            created_by=users["admin"].id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(company)
        db.session.flush()

        project = ProjectModel(name="D1 Site", owner_id=users["admin"].id, company_id=company.id)
        # A second site of the same company: "elsewhere" works there, not on "D1 Site".
        other = ProjectModel(name="D1 Other Site", owner_id=users["admin"].id, company_id=company.id)
        db.session.add_all([project, other])
        db.session.flush()

        db.session.add_all(
            [
                UserCompanyAccessModel(
                    user_id=users[who].id, company_id=company.id, role=role, is_primary=True, attached_at=now
                )
                for who, (_name, role, _assigned, _worker_on) in PEOPLE.items()
            ]
        )
        db.session.flush()

        # The admin has no assignment row: the members route adds company admins itself.
        for who, (_name, _role, assigned, worker_on) in PEOPLE.items():
            if assigned:
                db.session.execute(
                    user_projects.insert().values(user_id=users[who].id, project_id=project.id, assigned_at=now)
                )
            if worker_on is not None:
                site = project if worker_on == "site" else other
                db.session.add(
                    WorkerModel(project_id=site.id, name=PEOPLE[who][0], daily_rate=100, user_id=users[who].id)
                )
        # "elsewhere" is assigned to the other site too, where he is a worker.
        db.session.execute(
            user_projects.insert().values(user_id=users["elsewhere"].id, project_id=other.id, assigned_at=now)
        )
        db.session.commit()

        from app.infrastructure.adapters.flask_session import FlaskSessionManager
        from app.infrastructure.adapters.jwt_issuer import JWTTokenIssuer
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
        )
        _c = get_container()
        _c.company_repo = SqlAlchemyCompanyRepository(db.session)
        _c.user_company_access_repo = SqlAlchemyUserCompanyAccessRepository(db.session)
        _c.authz_reader = SqlAlchemyAuthzReader(db.session)

        test_app._project = str(project.id)
        test_app._other_project = str(other.id)
        test_app._users = {who: str(u.id) for who, u in users.items()}
        test_app._contacts = {str(u.id): (u.email, u.phone) for u in users.values()}

        db.session.expunge_all()

        yield test_app

        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(d1_app):
    return d1_app.test_client()


@pytest.fixture
def view_pay_grant(d1_app, monkeypatch):
    """The D8 ``project:view_pay`` grant of the "viewpay" member (stubbed as in test_worker_scope_endpoints)."""
    from wiring import get_container

    reader = get_container().authz_reader
    grants_for = reader.grants_for
    holder = d1_app._users["viewpay"]

    def _grants(uid, cid, pid):
        return [("project:view_pay", "grant")] if str(uid) == holder else grants_for(uid, cid, pid)

    monkeypatch.setattr(reader, "grants_for", _grants)


def _get(client, app, who: str, route: str, project: str | None = None) -> list[dict]:
    resp = client.get(
        f"/api/v1/projects/{project or app._project}/{route}",
        headers={"Authorization": f"Bearer {mint_access_token(client, f'd1_{who}@test.com')}"},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    rows = body["members"] if route == "members" else body["users"]
    assert body["total"] == len(rows)
    return rows


def _uid(value: str) -> str:
    """One spelling of an id: on SQLite the raw members query reads ids without dashes."""
    return str(UUID(str(value)))


def _members_without_contact(rows: list[dict]) -> list[dict]:
    return [{k: v for k, v in row.items() if k not in ("email", "phone")} for row in rows]


def _assert_every_contact(app, members: list[dict]) -> None:
    for row in members:
        assert (row["email"], row["phone"]) == app._contacts[_uid(row["user_id"])]


# ---------------------------------------------------------------------------
# Admins, managers, view_pay holders and members not linked here: unchanged.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["admin", "manager"])
def test_admin_and_manager_read_every_contact(client, d1_app, who):
    """The manager is linked to a worker row of the site too: the link alone hides nothing."""
    members = _get(client, d1_app, who, "members")
    assert sorted(_uid(row["user_id"]) for row in members) == sorted(d1_app._users.values())
    _assert_every_contact(d1_app, members)

    users = _get(client, d1_app, who, "users")
    assert users and all(u["email"] == d1_app._contacts[_uid(u["id"])][0] for u in users)


def test_a_view_pay_holder_linked_to_a_worker_row_reads_every_contact(client, d1_app, view_pay_grant):
    _assert_every_contact(d1_app, _get(client, d1_app, "viewpay", "members"))
    assert all(u["email"] == d1_app._contacts[_uid(u["id"])][0] for u in _get(client, d1_app, "viewpay", "users"))


@pytest.mark.parametrize("who", ["unlinked", "elsewhere"])
def test_a_plain_member_not_linked_to_a_worker_row_of_the_site_reads_every_contact(client, d1_app, who):
    """Scope A: a member who is not a worker of THIS site (no worker row, or one on another site) keeps
    what he read before D1."""
    members = _get(client, d1_app, who, "members")
    assert _members_without_contact(members) == _members_without_contact(_get(client, d1_app, "admin", "members"))
    _assert_every_contact(d1_app, members)
    assert all(u["email"] == d1_app._contacts[_uid(u["id"])][0] for u in _get(client, d1_app, who, "users"))


# ---------------------------------------------------------------------------
# A worker of the site: names and roles only, own row whole.
# ---------------------------------------------------------------------------


def _assert_names_and_roles_only(app, members: list[dict], admin_view: list[dict], own: str) -> None:
    # Same rows, same order, same keys; names, roles, dates and the admin flag unchanged.
    assert [set(row) for row in members] == [set(row) for row in admin_view]
    assert _members_without_contact(members) == _members_without_contact(admin_view)
    # Every row still carries a label for the clients: a name or a company role.
    assert all(row["display_name"] or row["role_name"] for row in members)
    for row in members:
        if _uid(row["user_id"]) == own:
            assert (row["email"], row["phone"]) == app._contacts[own]
        else:
            assert row["email"] is None and row["phone"] is None


@pytest.mark.parametrize("who", ["worker", "viewpay"])
def test_a_worker_reads_the_team_by_name_and_role_only(client, d1_app, who):
    """Linked to a worker row of the site; "viewpay" here has no grant, so he is a plain worker."""
    members = _get(client, d1_app, who, "members")
    _assert_names_and_roles_only(d1_app, members, _get(client, d1_app, "admin", "members"), d1_app._users[who])
    assert {row["display_name"] for row in members} == {name for name, *_ in PEOPLE.values()}


def test_a_member_is_a_worker_on_the_site_where_he_works(client, d1_app):
    """ "elsewhere" reads every contact on "D1 Site" (above) and names and roles only on his own site."""
    other = d1_app._other_project
    _assert_names_and_roles_only(
        d1_app,
        _get(client, d1_app, "elsewhere", "members", other),
        _get(client, d1_app, "admin", "members", other),
        d1_app._users["elsewhere"],
    )


@pytest.mark.parametrize("who", ["worker", "unlinked"])
def test_the_users_route_follows_the_same_rule(client, d1_app, who):
    admin_view = _get(client, d1_app, "admin", "users")
    users = _get(client, d1_app, who, "users")

    assert [u["id"] for u in users] == [u["id"] for u in admin_view]
    own = d1_app._users[who]
    hidden = who == "worker"
    assert {_uid(u["id"]): u["email"] for u in users} == {
        _uid(u["id"]): (None if hidden and _uid(u["id"]) != own else d1_app._contacts[_uid(u["id"])][0])
        for u in admin_view
    }
