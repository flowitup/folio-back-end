"""Integration tests for SqlAlchemyNoteRepository.list_due_for_user — real DB.

Legacy reminder query test (dormant notifications path):
    Inserts legacy notes (with due_date/lead_time_minutes/status set).
    Verifies the NULL-safe SQL query correctly excludes journal notes
    (NULL due_date) and includes only open legacy rows past fire_at.

Requires TEST_DATABASE_URL to point to a real Postgres instance.
Skipped automatically when TEST_DATABASE_URL is not set (SQLite in-memory).
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

UTC = timezone.utc

# Skip the entire module when not running against Postgres.
pytestmark = pytest.mark.skipif(
    "postgresql" not in os.getenv("TEST_DATABASE_URL", ""),
    reason="Requires Postgres TEST_DATABASE_URL for fire_at SQL math tests",
)


@pytest.fixture(scope="module")
def pg_app():
    """Flask app wired against the Postgres TEST_DATABASE_URL."""
    from app import create_app, db
    from app.infrastructure.adapters.jwt_issuer import JWTTokenIssuer
    from app.infrastructure.adapters.flask_session import FlaskSessionManager
    from app.infrastructure.adapters.sqlalchemy_user import SQLAlchemyUserRepository
    from app.infrastructure.adapters.sqlalchemy_project import SQLAlchemyProjectRepository
    from app.infrastructure.database.repositories.sqlalchemy_invitation import (
        SqlAlchemyInvitationRepository,
    )
    from app.infrastructure.database.repositories.sqlalchemy_project_membership import (
        SqlAlchemyProjectMembershipRepository,
    )
    from config import TestingConfig
    from tests.postgres_schema import create_schema
    from wiring import configure_container

    class PgTestConfig(TestingConfig):
        DATABASE_URL = os.environ["TEST_DATABASE_URL"]
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    app = create_app(PgTestConfig)
    with app.app_context():
        create_schema(db)
        configure_container(
            user_repository=SQLAlchemyUserRepository(db.session),
            project_repository=SQLAlchemyProjectRepository(db.session),
            token_issuer=JWTTokenIssuer(),
            session_manager=FlaskSessionManager(),
            invitation_repo=SqlAlchemyInvitationRepository(db.session),
            project_membership_repo=SqlAlchemyProjectMembershipRepository(db.session),
        )
        yield app
        db.session.remove()


@pytest.fixture
def pg_session(pg_app):
    """Per-test transactional rollback session for Postgres integration tests."""
    from app import db

    with pg_app.app_context():
        connection = db.engine.connect()
        transaction = connection.begin()
        from sqlalchemy.orm import sessionmaker

        Session = sessionmaker(bind=connection)
        session = Session()
        yield session
        session.close()
        transaction.rollback()
        connection.close()


def _insert_user(session):
    """Insert one active user; return its UUID."""
    from sqlalchemy import text

    user_id = uuid4()
    now = datetime.now(UTC)
    session.execute(
        text(
            "INSERT INTO users (id, email, is_active, created_at, updated_at) " "VALUES (:id, :email, true, :now, :now)"
        ),
        {"id": str(user_id), "email": f"{user_id}@test.local", "now": now},
    )
    return user_id


def _insert_company_and_project(session, owner_id):
    """Insert a company and one of its projects; return (company_id, project_id)."""
    from sqlalchemy import text

    company_id = uuid4()
    project_id = uuid4()
    now = datetime.now(UTC)
    session.execute(
        text(
            "INSERT INTO companies (id, legal_name, address, default_phone_region, created_by, "
            " created_at, updated_at) "
            "VALUES (:id, 'Test company', '1 rue Test', 'FR', :owner, :now, :now)"
        ),
        {"id": str(company_id), "owner": str(owner_id), "now": now},
    )
    session.execute(
        text(
            "INSERT INTO projects (id, name, owner_id, company_id, created_at, updated_at) "
            "VALUES (:id, :name, :owner, :cid, :now, :now)"
        ),
        {"id": str(project_id), "name": "Test project", "owner": str(owner_id), "cid": str(company_id), "now": now},
    )
    return company_id, project_id


def _attach(session, user_id, company_id, role):
    """Give `user_id` a company role."""
    from sqlalchemy import text

    session.execute(
        text(
            "INSERT INTO user_company_access (user_id, company_id, is_primary, role, attached_at) "
            "VALUES (:uid, :cid, true, :role, :now)"
        ),
        {"uid": str(user_id), "cid": str(company_id), "role": role, "now": datetime.now(UTC)},
    )


def _assign(session, user_id, project_id):
    """Assign `user_id` to `project_id` (an assignment carries no role)."""
    from sqlalchemy import text

    session.execute(
        text(
            "INSERT INTO user_projects (user_id, project_id, assigned_at) "
            "VALUES (:uid, :pid, :now) ON CONFLICT DO NOTHING"
        ),
        {"uid": str(user_id), "pid": str(project_id), "now": datetime.now(UTC)},
    )


def _insert_user_and_project(session):
    """Seed one company member assigned to one project, return (user_id, project_id)."""
    user_id = _insert_user(session)
    company_id, project_id = _insert_company_and_project(session, user_id)
    _attach(session, user_id, company_id, "member")
    _assign(session, user_id, project_id)
    session.flush()
    return user_id, project_id


def _insert_note(session, *, project_id, user_id, due_date, lead_time=0):
    """Insert a raw note row; return its UUID."""
    from sqlalchemy import text

    note_id = uuid4()
    now = datetime.now(UTC)
    session.execute(
        text(
            "INSERT INTO notes "
            "(id, project_id, created_by, title, description, due_date, lead_time_minutes, "
            " status, created_at, updated_at) "
            "VALUES (:id, :pid, :uid, 'Test', NULL, :due, :lead, 'open', :now, :now)"
        ),
        {
            "id": str(note_id),
            "pid": str(project_id),
            "uid": str(user_id),
            "due": due_date,
            "lead": lead_time,
            "now": now,
        },
    )
    session.flush()
    return note_id


class TestFireAtSqlMath:
    """Verify the SQL fire_at formula works for legacy reminder rows."""

    def test_query_before_fire_at_returns_empty(self, pg_session):
        """At 08:59 UTC for lead_time=0, the note is not yet due → 0 results."""
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        today = date.today()
        _insert_note(pg_session, project_id=project_id, user_id=user_id, due_date=today, lead_time=0)

        # fire_at for lead_time=0 is 09:00 UTC; query at 08:59 → not due
        before_fire = datetime(today.year, today.month, today.day, 8, 59, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        results = repo.list_due_for_user(user_id=user_id, now=before_fire, limit=100)
        assert results == []

    def test_query_after_fire_at_returns_one_result(self, pg_session):
        """At 09:01 UTC for lead_time=0, the note is due → 1 result."""
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        today = date.today()
        note_id = _insert_note(pg_session, project_id=project_id, user_id=user_id, due_date=today, lead_time=0)

        # fire_at = 09:00 UTC; query at 09:01 → due
        after_fire = datetime(today.year, today.month, today.day, 9, 1, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        results = repo.list_due_for_user(user_id=user_id, now=after_fire, limit=100)
        assert len(results) == 1
        assert results[0].note.id == note_id
        # The bell shows when the reminder is for.
        assert results[0].due_date == today
        assert results[0].lead_time_minutes == 0

    def test_fire_at_boundary_inclusive(self, pg_session):
        """fire_at boundary: query exactly at 09:00:00 UTC → 1 result (<=)."""
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        today = date.today()
        note_id = _insert_note(pg_session, project_id=project_id, user_id=user_id, due_date=today, lead_time=0)

        exact_fire_at = datetime(today.year, today.month, today.day, 9, 0, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        results = repo.list_due_for_user(user_id=user_id, now=exact_fire_at, limit=100)
        assert len(results) == 1
        assert results[0].note.id == note_id

    def test_lead_time_60_fire_at_is_08_00(self, pg_session):
        """lead_time=60 → fire_at=08:00 UTC; query at 07:59 → 0 results."""
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        today = date.today()
        _insert_note(pg_session, project_id=project_id, user_id=user_id, due_date=today, lead_time=60)

        before = datetime(today.year, today.month, today.day, 7, 59, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        assert repo.list_due_for_user(user_id=user_id, now=before, limit=100) == []

        after = datetime(today.year, today.month, today.day, 8, 1, 0, tzinfo=UTC)
        results = repo.list_due_for_user(user_id=user_id, now=after, limit=100)
        assert len(results) == 1

    def test_journal_note_null_due_date_excluded(self, pg_session):
        """Journal notes (NULL due_date) must never appear in due results."""
        from sqlalchemy import text
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        now = datetime.now(UTC)
        # Insert a new-style journal note with NULL due_date/status
        journal_note_id = uuid4()
        pg_session.execute(
            text(
                "INSERT INTO notes (id, project_id, created_by, title, description, "
                " category, created_at, updated_at) "
                "VALUES (:id, :pid, :uid, 'Journal note', NULL, 'general', :now, :now)"
            ),
            {
                "id": str(journal_note_id),
                "pid": str(project_id),
                "uid": str(user_id),
                "now": now,
            },
        )
        pg_session.flush()

        # Query far in the future — journal note should never appear
        far_future = datetime(2099, 1, 1, 0, 0, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        results = repo.list_due_for_user(user_id=user_id, now=far_future, limit=100)
        ids = [r.note.id for r in results]
        assert journal_note_id not in ids

    def test_dismissed_note_not_returned(self, pg_session):
        """A note the user dismissed must not appear in due results."""
        from sqlalchemy import text
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        today = date.today()
        note_id = _insert_note(pg_session, project_id=project_id, user_id=user_id, due_date=today, lead_time=0)

        pg_session.execute(
            text("INSERT INTO notes_dismissed (user_id, note_id, dismissed_at) VALUES (:uid, :nid, :now)"),
            {"uid": str(user_id), "nid": str(note_id), "now": datetime.now(UTC)},
        )
        pg_session.flush()

        after_fire = datetime(today.year, today.month, today.day, 9, 1, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        results = repo.list_due_for_user(user_id=user_id, now=after_fire, limit=100)
        assert results == []

    def test_done_note_not_returned(self, pg_session):
        """A 'done' note must not appear in due results."""
        from sqlalchemy import text
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        today = date.today()
        note_id = _insert_note(pg_session, project_id=project_id, user_id=user_id, due_date=today, lead_time=0)
        pg_session.execute(
            text("UPDATE notes SET status = 'done' WHERE id = :id"),
            {"id": str(note_id)},
        )
        pg_session.flush()

        after_fire = datetime(today.year, today.month, today.day, 9, 1, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        results = repo.list_due_for_user(user_id=user_id, now=after_fire, limit=100)
        assert results == []

    def test_limit_cap_respected(self, pg_session):
        """Query with limit=2 returns at most 2 results even when more exist."""
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        user_id, project_id = _insert_user_and_project(pg_session)
        today = date.today()
        for _ in range(5):
            _insert_note(pg_session, project_id=project_id, user_id=user_id, due_date=today)

        after_fire = datetime(today.year, today.month, today.day, 9, 1, 0, tzinfo=UTC)
        repo = SqlAlchemyNoteRepository(pg_session)
        results = repo.list_due_for_user(user_id=user_id, now=after_fire, limit=2)
        assert len(results) <= 2


class TestReminderScope:
    """Reminders follow the project:read scope of the permission resolver."""

    @staticmethod
    def _due(session, user_id):
        from app.infrastructure.database.repositories.sqlalchemy_note_repository import (
            SqlAlchemyNoteRepository,
        )

        today = date.today()
        after_fire = datetime(today.year, today.month, today.day, 9, 1, 0, tzinfo=UTC)
        return SqlAlchemyNoteRepository(session).list_due_for_user(user_id=user_id, now=after_fire, limit=100)

    def test_company_admin_gets_reminders_of_unassigned_projects(self, pg_session):
        owner = _insert_user(pg_session)
        admin = _insert_user(pg_session)
        company_id, project_id = _insert_company_and_project(pg_session, owner)
        _attach(pg_session, admin, company_id, "admin")
        note_id = _insert_note(pg_session, project_id=project_id, user_id=owner, due_date=date.today())

        assert [d.note.id for d in self._due(pg_session, admin)] == [note_id]

    def test_admin_also_assigned_gets_each_reminder_once(self, pg_session):
        admin = _insert_user(pg_session)
        company_id, project_id = _insert_company_and_project(pg_session, admin)
        _attach(pg_session, admin, company_id, "admin")
        _assign(pg_session, admin, project_id)
        note_id = _insert_note(pg_session, project_id=project_id, user_id=admin, due_date=date.today())

        assert [d.note.id for d in self._due(pg_session, admin)] == [note_id]

    def test_member_gets_no_reminders_of_unassigned_projects(self, pg_session):
        owner = _insert_user(pg_session)
        member = _insert_user(pg_session)
        company_id, project_id = _insert_company_and_project(pg_session, owner)
        _attach(pg_session, member, company_id, "member")
        _insert_note(pg_session, project_id=project_id, user_id=owner, due_date=date.today())

        assert self._due(pg_session, member) == []

    def test_assignment_without_company_role_gets_no_reminders(self, pg_session):
        owner = _insert_user(pg_session)
        booted = _insert_user(pg_session)
        _company_id, project_id = _insert_company_and_project(pg_session, owner)
        _assign(pg_session, booted, project_id)
        _insert_note(pg_session, project_id=project_id, user_id=owner, due_date=date.today())

        assert self._due(pg_session, booted) == []

    def test_admin_of_another_company_gets_nothing(self, pg_session):
        owner = _insert_user(pg_session)
        other_admin = _insert_user(pg_session)
        _company_id, project_id = _insert_company_and_project(pg_session, owner)
        other_company_id, _other_project = _insert_company_and_project(pg_session, other_admin)
        _attach(pg_session, other_admin, other_company_id, "admin")
        _insert_note(pg_session, project_id=project_id, user_id=owner, due_date=date.today())

        assert self._due(pg_session, other_admin) == []
