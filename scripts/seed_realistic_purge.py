"""Scoped delete for ``scripts/seed_realistic.py --reset``.

Only what the realistic seed made is ever removed:

* the companies named in ``OWN_COMPANY_NAMES`` **and** created by the seed's owner
  persona (a company of that name made by anyone else is refused, not deleted);
* the five persona accounts (+33 6 00 00 02 00..04), refused if any of them is
  attached to a company outside that set. With ``keep_accounts`` (what ``--reset``
  uses) the accounts themselves stay — only their company data, notifications and
  chat markers go — so the testers' saved sign-in sessions survive a reseed;
* the people (``persons``) whose every directory profile and worker row lives in
  those companies;
* every row that points at any of the above, followed transitively through the
  real foreign keys of the database (reflected, not hand-listed), plus the chat
  rows that name a channel by id without a foreign key.

Before deleting, every doomed row of a table that carries ``company_id`` or
``project_id`` is checked to belong to the scope; a single row outside it aborts
the whole reset. The rows are then deleted children-first in one transaction, and
the object-storage files they reference are removed afterwards (best effort).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import MetaData, text

from scripts.seed_realistic_content import OWN_COMPANY_NAMES, PERSONAS

log = logging.getLogger(__name__)

# Columns holding object-storage keys of files a row owns.
_STORAGE_KEY_COLUMNS = {
    "invoice_attachments": ("storage_key",),
    "project_photos": ("storage_key", "thumbnail_storage_key"),
    "project_documents": ("storage_key",),
    "project_analyses": ("storage_key",),
    "chat_messages": ("attachment_key",),
    "bibliotheque_products": ("image_storage_key",),
    "chiffrage_articles": ("image_storage_key",),
}


class ResetRefused(RuntimeError):
    """The reset would have touched data the seed does not own."""


@dataclass
class Scope:
    owner_id: UUID | None = None
    company_ids: set[UUID] = field(default_factory=set)
    project_ids: set[UUID] = field(default_factory=set)
    user_ids: set[UUID] = field(default_factory=set)
    person_ids: set[UUID] = field(default_factory=set)
    keep_accounts: bool = False

    @property
    def empty(self) -> bool:
        return not (self.company_ids or self.user_ids or self.person_ids)


def _ids(session, sql: str, **params: Any) -> list[UUID]:
    return [row[0] for row in session.execute(text(sql), params).fetchall()]


def resolve_scope(session, keep_accounts: bool = False) -> Scope:
    scope = Scope(keep_accounts=keep_accounts)
    phones = [phone for _name, phone, _role in PERSONAS.values()]
    owner_phone = PERSONAS["owner"][1]
    users = session.execute(
        text("SELECT id, phone FROM users WHERE phone = ANY(:phones)"), {"phones": phones}
    ).fetchall()
    scope.user_ids = {row[0] for row in users}
    owners = [row[0] for row in users if row[1] == owner_phone]
    scope.owner_id = owners[0] if owners else None

    named = session.execute(
        text("SELECT id, legal_name, created_by FROM companies WHERE legal_name = ANY(:names)"),
        {"names": list(OWN_COMPANY_NAMES)},
    ).fetchall()
    for company_id, legal_name, created_by in named:
        if scope.owner_id is None or created_by != scope.owner_id:
            raise ResetRefused(
                f"company {legal_name!r} ({company_id}) was not created by the seed owner persona — refusing to touch it"
            )
        scope.company_ids.add(company_id)

    # Persona accounts must not belong to any company outside the scope.
    for user_id in scope.user_ids:
        others = [
            cid
            for cid in _ids(session, "SELECT company_id FROM user_company_access WHERE user_id = :u", u=user_id)
            if cid not in scope.company_ids
        ]
        if others:
            raise ResetRefused(f"persona user {user_id} is attached to companies outside the seed: {others}")

    if scope.company_ids:
        scope.project_ids = set(
            _ids(session, "SELECT id FROM projects WHERE company_id = ANY(:c)", c=list(scope.company_ids))
        )

    candidates: set[UUID] = set()
    persona_persons: set[UUID] = set()
    if scope.user_ids:
        persona_persons = set(_ids(session, "SELECT id FROM persons WHERE user_id = ANY(:u)", u=list(scope.user_ids)))
        candidates |= persona_persons
    if scope.company_ids:
        candidates |= set(
            _ids(session, "SELECT person_id FROM company_persons WHERE company_id = ANY(:c)", c=list(scope.company_ids))
        )
    if scope.project_ids:
        candidates |= set(
            _ids(
                session,
                "SELECT person_id FROM workers WHERE project_id = ANY(:p) AND person_id IS NOT NULL",
                p=list(scope.project_ids),
            )
        )
    for person_id in candidates:
        if keep_accounts and person_id in persona_persons:
            continue  # an account's own person stays with the account
        outside_profiles = [
            cid
            for cid in _ids(session, "SELECT company_id FROM company_persons WHERE person_id = :p", p=person_id)
            if cid not in scope.company_ids
        ]
        outside_workers = [
            pid
            for pid in _ids(session, "SELECT project_id FROM workers WHERE person_id = :p", p=person_id)
            if pid not in scope.project_ids
        ]
        if outside_profiles or outside_workers:
            # Shared with another tenant: keep the person, only our rows pointing at it go.
            log.warning("person %s is also used outside the seed; kept", person_id)
            continue
        scope.person_ids.add(person_id)
    return scope


def _reflect(session) -> MetaData:
    meta = MetaData()
    meta.reflect(bind=session.connection())
    return meta


def _single_pk(table) -> str | None:
    cols = list(table.primary_key.columns)
    return cols[0].name if len(cols) == 1 else None


def _doomed_rows(session, meta: MetaData, scope: Scope) -> dict[str, set]:
    """Table name -> set of primary-key values to delete (single-PK tables only)."""
    doomed: dict[str, set] = defaultdict(set)
    doomed["companies"] |= scope.company_ids
    doomed["projects"] |= scope.project_ids
    doomed["persons"] |= scope.person_ids
    if scope.keep_accounts:
        # The accounts stay; what the seed's activity put in their bell goes.
        if scope.user_ids:
            doomed["notification_events"] |= set(
                _ids(session, "SELECT id FROM notification_events WHERE user_id = ANY(:u)", u=list(scope.user_ids))
            )
    else:
        doomed["users"] |= scope.user_ids
    channel_ids = list(scope.company_ids | scope.project_ids)

    changed = True
    while changed:
        changed = False
        for table in meta.sorted_tables:
            pk = _single_pk(table)
            if pk is None:
                continue
            clauses, params = [], {}
            for fk in table.foreign_keys:
                target = fk.column.table.name
                if doomed.get(target):
                    name = f"p{len(params)}"
                    clauses.append(f"{fk.parent.name} = ANY(:{name})")
                    params[name] = list(doomed[target])
            if table.name in ("chat_messages", "chat_channel_reads") and channel_ids:
                clauses.append("channel_id = ANY(:channels)")
                params["channels"] = channel_ids
            if not clauses:
                continue
            found = set(_ids(session, f"SELECT {pk} FROM {table.name} WHERE {' OR '.join(clauses)}", **params))
            new = found - doomed[table.name]
            if new:
                doomed[table.name] |= new
                changed = True
    return doomed


def _check_tenancy(session, meta: MetaData, doomed: dict[str, set], scope: Scope) -> None:
    """Every doomed row that names a company or a project must name one of ours."""
    for name, ids in doomed.items():
        if not ids or name in ("companies", "projects"):
            continue
        table = meta.tables[name]
        pk = _single_pk(table)
        cols = set(table.columns.keys())
        for col, allowed in (("company_id", scope.company_ids), ("project_id", scope.project_ids)):
            if col not in cols:
                continue
            bad = session.execute(
                text(
                    f"SELECT count(*) FROM {name} WHERE {pk} = ANY(:ids) "
                    f"AND {col} IS NOT NULL AND NOT ({col} = ANY(:allowed))"
                ),
                {"ids": list(ids), "allowed": list(allowed) or [UUID(int=0)]},
            ).scalar()
            if bad:
                raise ResetRefused(f"{bad} row(s) of {name} outside the seed's companies would be deleted — aborting")


def purge(session, storage=None, dry_run: bool = False, keep_accounts: bool = False) -> dict[str, int]:
    """Delete everything the realistic seed owns (but the persona accounts with ``keep_accounts``).

    Returns table -> deleted row count."""
    scope = resolve_scope(session, keep_accounts=keep_accounts)
    if scope.empty:
        return {}
    channels = list(scope.company_ids | scope.project_ids)
    meta = _reflect(session)
    doomed = _doomed_rows(session, meta, scope)
    _check_tenancy(session, meta, doomed, scope)

    storage_keys: list[str] = []
    for name, cols in _STORAGE_KEY_COLUMNS.items():
        ids = doomed.get(name)
        if not ids or name not in meta.tables:
            continue
        pk = _single_pk(meta.tables[name])
        for row in session.execute(
            text(f"SELECT {', '.join(cols)} FROM {name} WHERE {pk} = ANY(:ids)"), {"ids": list(ids)}
        ):
            storage_keys.extend(k for k in row if k)

    counts: dict[str, int] = {}
    leaf_targets = {name: ids for name, ids in doomed.items() if ids}
    for table in reversed(meta.sorted_tables):
        pk = _single_pk(table)
        if pk is not None:
            ids = doomed.get(table.name)
            if not ids:
                continue
            # Self-references (reply_to, refunds, source devis...) first, so no row of the
            # same table still points at one being deleted.
            for fk in table.foreign_keys:
                if fk.column.table.name == table.name and fk.parent.nullable:
                    session.execute(
                        text(f"UPDATE {table.name} SET {fk.parent.name} = NULL WHERE {pk} = ANY(:ids)"),
                        {"ids": list(ids)},
                    )
            result = session.execute(text(f"DELETE FROM {table.name} WHERE {pk} = ANY(:ids)"), {"ids": list(ids)})
        else:
            clauses, params = [], {}
            for fk in table.foreign_keys:
                target = fk.column.table.name
                if leaf_targets.get(target):
                    pname = f"p{len(params)}"
                    clauses.append(f"{fk.parent.name} = ANY(:{pname})")
                    params[pname] = list(leaf_targets[target])
            # Chat rows that name one of our channels without a foreign key.
            if table.name == "chat_channel_reads" and channels:
                clauses.append("channel_id = ANY(:channels)")
                params["channels"] = channels
            if table.name == "chat_push_markers" and channels:
                clauses.append("channel_key = ANY(:channel_keys)")
                params["channel_keys"] = [f"company:{c}" for c in scope.company_ids] + [
                    f"project:{p}" for p in scope.project_ids
                ]
            if not clauses:
                continue
            result = session.execute(text(f"DELETE FROM {table.name} WHERE {' OR '.join(clauses)}"), params)
        if result.rowcount:
            counts[table.name] = result.rowcount

    if dry_run:
        session.rollback()
        return counts
    session.commit()

    if storage is not None:
        removed = 0
        for key in storage_keys:
            try:
                storage.delete(key)
                removed += 1
            except Exception:  # noqa: BLE001 — best effort: an orphaned test file is harmless
                log.warning("could not delete storage object %s", key)
        counts["(storage objects)"] = removed
    return counts
