"""Realistic, fictional QA dataset: a Vietnamese-French renovation company in Île-de-France.

Adds two companies beside the generic demo data (which is left untouched):

* "Xây Dựng Minh An" — 9 sites around Vitry / Ivry / Montreuil / Créteil / Vincennes /
  Saint-Maur / Nanterre / Boulogne / Fontenay, ~60 workers, daily attendance (with
  calendar activities) from 2026-09-01 to 2026-12-07, wages (September and October paid, November partly,
  December not yet), expenses, devis/factures, chiffrage, planning, notes, chat,
  photos, documents, library and inventory — plus two cases the review rounds look for:
  photo rounds of several pictures on one day (Vitry, Boulogne) and a worker whose October
  is overpaid next to an unpaid November on Vitry (each month's wages stand alone);
* "Rénovation Lumière" — a small second company of the same owner, 2 sites.

Five personas sign in with the local OTP test code (424242):

    owner      Trần Minh Quân   +33600000200  admin of both companies
    admin2     Lê Thu Hà        +33600000201  admin (A)
    manager    Nguyễn Văn Hùng  +33600000202  manager (A), 4 sites
    manager_fr Pierre Lefèvre   +33600000203  manager (A), 2 sites, French speaker
    member     Phạm Đức Long    +33600000204  member (A), linked to his worker row

Almost everything goes through the real HTTP API (Flask test client, in process, with
access tokens minted for the personas), so derived data — the company roster copied
to every site, directory profiles, funds releases of paid factures, refund releases,
activity notifications — is exactly what the app itself would produce. Only two things
are written directly: the persona accounts (the sign-up use case without the SMS step)
and, at the end, the timestamps (``created_at``...) that the API stamps with "now" and
that are moved back to the simulated day each record belongs to.

Usage (from the back-end root, local stack only):

    python -m scripts.seed_realistic            # seed (refuses if the companies exist)
    python -m scripts.seed_realistic --reset    # delete only this seed's data, then reseed
                                                # (the 5 persona accounts are kept, so saved
                                                # sign-in sessions keep working)
    python -m scripts.seed_realistic --purge    # delete only this seed's data, accounts included

Refuses to run with FLASK_ENV=production or against a non-local database.
"""

from __future__ import annotations

import argparse
import calendar
import io
import logging
import os
import random
import sys
import time
import warnings
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from scripts import seed_realistic_content as C
from scripts import seed_realistic_media as M

log = logging.getLogger("seed_realistic")

_LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1", "db", "postgres", ""}
_PARIS_OFFSET = timedelta(hours=1)  # CET in the simulated period (after the October DST switch: close enough)


class SeedError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


def _guard_environment(allow_remote_db: bool) -> None:
    # Read .env exactly as the app's config does (it never overrides the real environment),
    # so a production .env is caught even when the shell does not export FLASK_ENV.
    from dotenv import load_dotenv

    load_dotenv()
    if os.environ.get("FLASK_ENV", "development").strip().lower() == "production":
        raise SystemExit("REFUSING to run the realistic QA seed with FLASK_ENV=production.")
    url = os.environ.get("DATABASE_URL", "")
    host = urlparse(url).hostname or ""
    if not url.startswith("sqlite") and host not in _LOCAL_DB_HOSTS and not allow_remote_db:
        raise SystemExit(f"REFUSING to seed a non-local database host {host!r} (use --allow-remote-db to override).")


def _seed_config():
    from config import Config

    class SeedConfig(Config):
        # The seed replays a few thousand requests in seconds: the per-user limits would
        # refuse it, and counting them in the shared Redis would throttle the personas
        # for the testers who sign in next.
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    return SeedConfig


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def money(value: float | Decimal) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def weekdays(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5 and d not in C.HOLIDAYS:
            out.append(d)
        d += timedelta(days=1)
    return out


def month_bounds(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def at(day: date, hour: int = 9, minute: int = 0) -> datetime:
    """A Paris wall-clock time on ``day`` as an aware UTC datetime."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC) - _PARIS_OFFSET


def naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None)


@dataclass
class Project:
    key: str
    company: str
    id: str
    spec: dict

    @property
    def label(self) -> str:
        return self.spec["name"] or self.spec["address"]

    @property
    def start(self) -> date:
        return self.spec["start"]

    @property
    def end(self) -> date:
        return self.spec["end"] or C.DATA_END

    def active(self, d: date) -> bool:
        return self.start <= d <= self.end

    def phase(self, d: date) -> str:
        span = max((self.end - self.start).days, 1)
        frac = (d - self.start).days / span
        if self.spec["end"] is None:
            # Open sites: stretch the phases over the job's planned length (about 5 months by default).
            frac = (d - self.start).days / self.spec.get("planned_days", 150)
        return "early" if frac < 0.28 else ("mid" if frac < 0.62 else "late")


@dataclass
class Worker:
    name: str
    role: str
    rate: float
    phone: str | None
    schedule: Any
    company: str
    person_id: str | None = None
    rows: dict = field(default_factory=dict)  # project key -> worker id

    def site_on(self, d: date) -> str | None:
        if self.schedule == "float":
            return None
        for site, first, last in self.schedule:
            if first <= d <= last:
                return site
        return None

    @property
    def floats(self) -> bool:
        return self.schedule == "float"


# ---------------------------------------------------------------------------
# API client (in-process)
# ---------------------------------------------------------------------------


class Api:
    def __init__(self, app, seeder: Seeder):
        self.client = app.test_client()
        self.seeder = seeder
        self._tokens: dict[str, str] = {}
        self.calls = 0

    def token(self, user_id: str) -> str:
        if user_id not in self._tokens:
            from wiring import get_container

            self._tokens[user_id] = get_container().token_issuer.create_access_token(UUID(user_id))
        return self._tokens[user_id]

    def req(
        self,
        method: str,
        path: str,
        who: str,
        json: Any = None,
        data: Any = None,
        query: dict | None = None,
        ok: Iterable[int] = (200, 201, 204),
    ) -> Any:
        user_id = self.seeder.users[who]
        headers = {"Authorization": f"Bearer {self.token(user_id)}", "Accept-Language": "vi"}
        t0 = datetime.now(UTC)
        kwargs: dict[str, Any] = {"headers": headers, "query_string": query}
        if json is not None:
            kwargs["json"] = json
        if data is not None:
            kwargs["data"] = data
            kwargs["content_type"] = "multipart/form-data"
        resp = self.client.open(path if path.startswith("/") else f"/api/v1/{path}", method=method, **kwargs)
        self.calls += 1
        if resp.status_code not in ok:
            raise SeedError(f"{method} {path} as {who} -> {resp.status_code}: {resp.get_data(as_text=True)[:600]}")
        self.seeder.stamp_events_since(t0)
        if resp.status_code == 204 or not resp.data:
            return None
        if resp.mimetype == "application/json":
            return resp.get_json()
        return resp.data

    def get(self, path, who, **kw):
        return self.req("GET", path, who, **kw)

    def post(self, path, who, json=None, **kw):
        return self.req("POST", path, who, json=json, **kw)

    def put(self, path, who, json=None, **kw):
        return self.req("PUT", path, who, json=json, **kw)

    def patch(self, path, who, json=None, **kw):
        return self.req("PATCH", path, who, json=json, **kw)

    def delete(self, path, who, **kw):
        return self.req("DELETE", path, who, **kw)


# ---------------------------------------------------------------------------
# Seeder
# ---------------------------------------------------------------------------


class Seeder:
    def __init__(self, app, seed: int = 2026):
        from app import db

        self.app = app
        self.db = db
        self.rnd = random.Random(seed)
        # Calendar activities draw from their own stream so adding them leaves every other record unchanged.
        self.act_rnd = random.Random(seed + 1)
        self.api = Api(app, self)
        self.users: dict[str, str] = {}  # persona key -> user id
        self.persons: dict[str, str] = {}  # persona key -> person id
        self.companies: dict[str, str] = {}  # "A"/"B" -> company id
        self.projects: dict[str, Project] = {}
        self.roles: dict[tuple[str, str], str] = {}  # (company, role name) -> role id
        self.workers: dict[tuple[str, str], Worker] = {}  # (company, name) -> Worker
        self.methods: dict[tuple[str, str], str] = {}  # (company, key) -> payment method id
        self.sim: datetime = at(date(2026, 8, 24), 9)  # simulated "now" for notification stamping
        self.stamps: dict[str, list[dict]] = defaultdict(list)
        self.materials: dict[str, list[dict]] = defaultdict(list)  # project key -> purchases made
        self.services: dict[str, list[dict]] = defaultdict(list)  # project key -> hired equipment, skips...
        self.acomptes: dict[str, tuple[date, float]] = {}  # project key -> client transfer at signature
        self.factures: dict[str, list[dict]] = {}
        self.chat_times: list[tuple[str, datetime]] = []
        self.counts: dict[str, int] = defaultdict(int)

    # -- bookkeeping ---------------------------------------------------------

    def stamp(self, table: str, row_id: str, created: datetime, updated: datetime | None = None, **extra) -> None:
        self.stamps[table].append({"id": str(row_id), "created": created, "updated": updated or created, **extra})

    def stamp_events_since(self, t0: datetime) -> None:
        """Move the activity notifications a call just produced to the simulated time."""
        from sqlalchemy import text

        if not self.users:
            return
        self.db.session.execute(
            text("UPDATE notification_events SET created_at = :sim WHERE created_at >= :t0 AND user_id = ANY(:users)"),
            {"sim": self.sim, "t0": t0, "users": [UUID(u) for u in self.users.values()]},
        )
        self.db.session.commit()

    def pid(self, key: str) -> str:
        return self.projects[key].id

    def manager_of(self, key: str) -> str:
        return self.projects[key].spec["manager"] or "owner"

    # -- 1. accounts and companies -------------------------------------------

    def create_persona_account(self, key: str) -> None:
        """What POST /auth/signup/verify does after the SMS check (no SMS budget spent)."""
        from app.application.usecases.otp_login import claim_placeholder_email
        from app.domain.entities.user import User
        from wiring import get_container

        name, phone, _role = C.PERSONAS[key]
        container = get_container()
        existing = container.user_repository.find_by_phone(phone)
        if existing is not None:
            # Kept by --reset so that saved sign-in sessions stay valid: reuse it as it is.
            self.users[key] = str(existing.id)
            return
        user = User.create(
            email=claim_placeholder_email(container.user_repository, phone, None), display_name=name, phone=phone
        )
        container.user_repository.save(user)
        self.db.session.commit()
        link = getattr(container.verify_signup_otp_usecase, "_link_person_on_signup", None)
        if link is not None:
            link.execute(user.id, phone, display_name=name)
        self.db.session.commit()
        self.users[key] = str(user.id)

    def seed_companies(self) -> None:
        from wiring import get_container

        # Accounts kept by --reset are known up front, so the notifications that adding
        # them to the company produces are moved to the simulated day like all others.
        for key, (_name, phone, _role) in C.PERSONAS.items():
            existing = get_container().user_repository.find_by_phone(phone)
            if existing is not None:
                self.users[key] = str(existing.id)
        self.sim = at(date(2026, 8, 24), 9, 5)
        self.create_persona_account("owner")
        for spec in (C.COMPANY_A, C.COMPANY_B):
            body = {k: v for k, v in spec.items() if k not in ("key",)}
            if spec["key"] == "B":
                self.sim = at(date(2026, 9, 28), 20, 10)
            res = self.api.post("companies", "owner", body)
            self.companies[spec["key"]] = res["id"]
        # The owner works in company A by default.
        self.api.put(
            "users/me/primary-company", "owner", {"company_id": self.companies["A"]}, ok=(200, 204, 400, 404, 405)
        )

        # Members are added by phone first, then sign up (the app links the pending profile).
        company_a = self.companies["A"]
        joined = {"admin2": (8, 24, 10), "manager": (8, 25, 8), "manager_fr": (8, 27, 18), "member": (8, 28, 7)}
        for key in ("admin2", "manager", "manager_fr", "member"):
            name, phone, role = C.PERSONAS[key]
            mo, dd, hh = joined[key]
            self.sim = at(date(2026, mo, dd), hh)
            self.api.post(
                f"companies/{company_a}/members",
                "owner",
                {"phone": phone, "name": name, "role": "manager" if role == "admin" else role},
            )
            self.create_persona_account(key)
            if role == "admin":
                self.api.patch(f"companies/{company_a}/access/{self.users[key]}/role", "owner", {"role": "admin"})
        self.counts["users"] = len(self.users)

    def seed_payment_methods_and_roles(self) -> None:
        self.sim = at(date(2026, 8, 24), 10, 30)
        for company in ("A", "B"):
            cid = self.companies[company]
            existing = self.api.get(f"companies/{cid}/payment-methods", "owner")
            items = (
                existing if isinstance(existing, list) else existing.get("items", existing.get("payment_methods", []))
            )
            for m in items:
                if m.get("is_builtin"):
                    self.methods[(company, "company")] = m["id"]
            # Cash comes out of the company's cash box, so it counts in the company purse.
            specs = [("cash", "Tiền mặt", True, False), ("owner_card", "Thẻ cá nhân anh Quân", False, True)]
            if company == "A":
                specs += [
                    ("company_card", "Thẻ công ty (CB pro)", True, False),
                    ("hung_card", "Thẻ cá nhân anh Hùng", False, True),
                    ("cheque", "Chèque", False, False),
                ]
            else:
                specs = [("cash", "Espèces", True, False), ("owner_card", "Carte perso Quân", False, True)]
            for key, label, is_company, is_personal in specs:
                res = self.api.post(
                    f"companies/{cid}/payment-methods",
                    "owner",
                    {"label": label, "is_company_payment": is_company, "is_personal_payment": is_personal},
                )
                self.methods[(company, key)] = res["id"]
            roles = self.api.get("labor/roles", "owner", query={"company_id": cid})
            role_items = roles if isinstance(roles, list) else roles.get("roles", roles.get("items", []))
            for r in role_items:
                self.roles[(company, r["name"])] = r["id"]
            for name, color in C.EXTRA_ROLES_A if company == "A" else C.EXTRA_ROLES_B:
                res = self.api.post("labor/roles", "owner", {"name": name, "color": color}, query={"company_id": cid})
                self.roles[(company, name)] = res["id"]

    # -- 2. projects -----------------------------------------------------------

    def seed_projects(self) -> None:
        for company, specs in (("A", C.PROJECTS_A), ("B", C.PROJECTS_B)):
            for spec in specs:
                created = spec["start"] - timedelta(days=self.rnd.randint(6, 12))
                # Nothing predates the day the company started using Folio.
                created = max(created, date(2026, 8, 24) if company == "A" else date(2026, 9, 28))
                self.sim = at(created, 19, self.rnd.randint(0, 50))
                body = {
                    "name": spec["name"],
                    "address": spec["address"],
                    "budget": spec["budget"],
                    "budget_source": spec["budget_source"],
                    "company_id": self.companies[company],
                }
                res = self.api.post("projects", "owner", body)
                project = Project(spec["key"], company, res["id"], spec)
                self.projects[spec["key"]] = project
                self.stamp("projects", res["id"], self.sim)
                if spec.get("invoice_prefix"):
                    self.api.put(f"projects/{res['id']}", "owner", {"invoice_prefix": spec["invoice_prefix"]})
        # Assignments: Hùng 4 sites, Pierre 2, Long the two sites he works on.
        for persona, sites in C.MANAGER_SITES.items():
            role = "member" if persona == "member" else "manager"
            for key in sites:
                project = self.projects[key]
                self.sim = at(project.start - timedelta(days=3), 8)
                self.api.put(f"projects/{project.id}/assignments/{self.users[persona]}", "owner", {"role": role})
        self.counts["projects"] = len(self.projects)

    # -- 3. workers -------------------------------------------------------------

    def seed_workers(self) -> None:
        for company, specs in (("A", C.WORKERS_A), ("B", C.WORKERS_B)):
            first_project = next(p for p in self.projects.values() if p.company == company)
            for name, role, rate, phone, schedule in specs:
                worker = Worker(name, role, rate, phone, schedule, company)
                self.workers[(company, name)] = worker
                hired = C.HIRED_LATE_A.get(name) if company == "A" else None
                created_day = hired or (date(2026, 8, 26) if company == "A" else date(2026, 10, 8))
                self.sim = at(created_day, 20, self.rnd.randint(0, 59))
                body: dict[str, Any] = {"name": name, "daily_rate": rate, "role_id": self.roles[(company, role)]}
                if phone:
                    body["phone"] = phone
                who = "owner"
                if company == "A" and name == C.PERSONAS["member"][0]:
                    body["user_id"] = self.users["member"]
                    body["person_id"] = self._person_of("member", company)
                res = self.api.post(f"projects/{first_project.id}/workers", who, body)
                worker.person_id = res.get("person_id")
        # The roster copies every worker onto every site of the company; read the ids back.
        for project in self.projects.values():
            listing = self.api.get(f"projects/{project.id}/workers", "owner", query={"include_inactive": "true"})
            for w in listing["workers"]:
                key = (project.company, w.get("person_name") or w["name"])
                if key in self.workers:
                    self.workers[key].rows[project.key] = w["id"]
        missing = [
            w.name
            for w in self.workers.values()
            if len(w.rows) != sum(1 for p in self.projects.values() if p.company == w.company)
        ]
        if missing:
            raise SeedError(f"roster fan-out incomplete for {missing[:5]}")
        self.counts["workers (people)"] = len(self.workers)

    def _person_of(self, persona: str, company: str) -> str:
        if persona in self.persons:
            return self.persons[persona]
        cid = self.companies[company]
        res = self.api.get(f"companies/{cid}/persons", "owner")
        items = res if isinstance(res, list) else res.get("items", res.get("persons", []))
        for item in items:
            if self.users[persona] in (item.get("linked_user_id"), item.get("user_id")):
                self.persons[persona] = item.get("person_id") or item["id"]
                return self.persons[persona]
        raise SeedError(f"no directory profile for {persona}")

    def seed_rate_changes(self) -> None:
        for name, effective, rate in C.RATE_CHANGES_A:
            worker = self.workers[("A", name)]
            self.sim = at(effective - timedelta(days=2), 18)
            for key, worker_id in worker.rows.items():
                self.api.post(
                    f"projects/{self.pid(key)}/workers/{worker_id}/rate-changes",
                    "owner",
                    {"effective_date": effective.isoformat(), "daily_rate": rate},
                )
                self.counts["rate changes"] += 1

    # -- 4. attendance ------------------------------------------------------------

    def _float_plan(self, company: str) -> dict[tuple[str, date], str]:
        """Week-by-week site of each floating specialist (Monday -> site key)."""
        plan: dict[tuple[str, date], str] = {}
        floats = [w for w in self.workers.values() if w.company == company and w.floats]
        monday = C.DATA_START - timedelta(days=C.DATA_START.weekday())
        while monday <= C.DATA_END:
            wednesday = monday + timedelta(days=2)
            sites = [p for p in self.projects.values() if p.company == company and p.active(wednesday)]
            if not sites:
                monday += timedelta(days=7)
                continue
            crew = {
                p.key: sum(1 for w in self.workers.values() if w.company == company and w.site_on(wednesday) == p.key)
                for p in sites
            }
            order = floats[:]
            self.rnd.shuffle(order)
            for w in order:
                if self.rnd.random() < 0.1:
                    continue  # off this week (another client, holidays...)
                short = [p for p in sites if crew[p.key] < 6]
                trade_sites = sites
                if w.role in ("Thợ điện", "Thợ nước"):
                    trade_sites = [p for p in sites if p.phase(wednesday) == "mid"] or sites
                elif w.role in ("Thợ ốp lát", "Thợ sơn"):
                    trade_sites = [p for p in sites if p.phase(wednesday) == "late"] or sites
                pool = short if short and self.rnd.random() < 0.7 else trade_sites
                site = self.rnd.choice(pool)
                crew[site.key] += 1
                plan[(w.name, monday)] = site.key
            monday += timedelta(days=7)
        return plan

    def seed_attendance(self) -> None:
        member_name = C.PERSONAS["member"][0]
        self_log_from = date(2026, 11, 24)
        for company in ("A", "B"):
            plan = self._float_plan(company)
            people = [w for w in self.workers.values() if w.company == company]
            for d in weekdays(C.DATA_START, C.DATA_END):
                monday = d - timedelta(days=d.weekday())
                day_sites: dict[str, list[dict]] = defaultdict(list)
                extra_half: list[tuple[str, dict]] = []
                for w in people:
                    site = plan.get((w.name, monday)) if w.floats else w.site_on(d)
                    if site is None or not self.projects[site].active(d):
                        continue
                    if company == "A" and w.name == member_name and d >= self_log_from and site == "vitry":
                        continue  # Long logs these days himself (see seed_self_attendance)
                    entry = self._attendance_entry(w, site, d)
                    if entry is None:
                        continue
                    day_sites[site].append(entry)
                    if w.floats and entry.get("shift_type") == "half" and self.rnd.random() < 0.5:
                        others = [
                            p.key
                            for p in self.projects.values()
                            if p.company == company and p.active(d) and p.key != site
                        ]
                        if others:
                            other = self.rnd.choice(others)
                            extra_half.append((other, {"worker_id": w.rows[other], "shift_type": "half"}))
                for other, entry in extra_half:
                    day_sites[other].append(entry)
                for site, entries in day_sites.items():
                    entries = self._clamp_crew(entries)
                    project = self.projects[site]
                    who = self.manager_of(site)
                    self.sim = at(d, 18, self.rnd.randint(0, 50))
                    self.api.post(
                        f"projects/{project.id}/labor-entries/bulk",
                        who,
                        {"date": d.isoformat(), "entries": entries, "acknowledge_conflicts": True},
                    )
                    self.counts["attendance entries"] += len(entries)
                    if self.rnd.random() < 0.38:
                        self._day_description(project, d, who)

    def _attendance_entry(self, w: Worker, site: str, d: date) -> dict | None:
        r = self.rnd.random()
        if r < 0.085:
            return None  # absent: sick, papers, family...
        entry: dict[str, Any] = {"worker_id": w.rows[site]}
        roll = self.rnd.random()
        if roll < 0.08:
            entry["shift_type"] = "half"
        elif roll < 0.13:
            entry["shift_type"] = "overtime"
        else:
            entry["shift_type"] = "full"
            if self.rnd.random() < 0.09:
                entry["supplement_hours"] = self.rnd.choice([1, 2, 2, 3])
        if self.rnd.random() < 0.035:
            notes = C.ENTRY_NOTES_FR if self._french(self.projects[site]) else C.ENTRY_NOTES_VI
            entry["note"] = self.rnd.choice(notes)
        if self.rnd.random() < 0.008 and entry["shift_type"] == "full":
            entry["amount_override"] = float(round(w.rate * 1.2, -1))
            entry["note"] = "Forfait journée (accord chef d'équipe)"
        return entry

    def _clamp_crew(self, entries: list[dict]) -> list[dict]:
        seen, unique = set(), []
        for e in entries:
            if e["worker_id"] not in seen:
                seen.add(e["worker_id"])
                unique.append(e)
        if len(unique) > 10:
            self.rnd.shuffle(unique)
            unique = unique[:10]
        return unique

    @staticmethod
    def _french(project: Project) -> bool:
        return project.company == "B" or project.spec.get("manager") == "manager_fr"

    def _day_description(self, project: Project, d: date, who: str) -> None:
        texts = C.DAY_TEXTS_FR if self._french(project) else C.DAY_TEXTS_VI
        group = project.spec["kind"] if project.spec["kind"] in texts else "interior"
        text = self.rnd.choice(texts[group][project.phase(d)])
        self.api.put(f"projects/{project.id}/labor-day-descriptions", who, {"date": d.isoformat(), "description": text})
        self.counts["day descriptions"] += 1

    def seed_self_attendance(self) -> None:
        """Long logs his own days at Vitry since 24 Nov; Hùng validates all but the last ones."""
        project = self.projects["vitry"]
        pending_days = {date(2026, 12, 4), date(2026, 12, 7)}
        change_day = date(2026, 12, 2)
        entries: dict[date, str] = {}
        for d in weekdays(date(2026, 11, 24), C.DATA_END):
            self.sim = at(d, 17, self.rnd.randint(5, 40))
            body: dict[str, Any] = {"date": d.isoformat(), "shift_type": "full"}
            if d == date(2026, 11, 27):
                body["shift_type"] = "half"
                body["note"] = "Chiều đi làm giấy tờ ở préfecture"
            res = self.api.post(f"projects/{project.id}/labor-entries/self", "member", body)
            entries[d] = res["id"]
            self.stamp("labor_entries", res["id"], self.sim)
            self.counts["attendance entries"] += 1
            if d not in pending_days:
                self.sim = at(d, 20, self.rnd.randint(0, 50))
                self.api.post(f"projects/{project.id}/labor-entries/{res['id']}/validate", "manager")
                self.stamp("labor_entries_validated", res["id"], self.sim)
        # A change request on a validated day, waiting for Hùng.
        self.sim = at(date(2026, 12, 3), 7, 45)
        self.api.put(
            f"projects/{project.id}/labor-entries/{entries[change_day]}/self",
            "member",
            {"shift_type": "full", "supplement_hours": 2, "note": "Ở lại đổ chape tới 19h"},
        )
        self.stamp("labor_entries_change", entries[change_day], self.sim)

    def seed_departures(self) -> None:
        for name in C.LEFT_COMPANY_A:
            worker = self.workers[("A", name)]
            site = worker.schedule[-1][0]
            self.sim = at(date(2026, 10, 30), 18, 30)
            self.api.delete(f"projects/{self.pid(site)}/workers/{worker.rows[site]}", "owner")

    # -- 5. wages ---------------------------------------------------------------------

    def seed_wages(self) -> None:
        months = [(2026, 9), (2026, 10), (2026, 11)]
        notes_left = 16
        for project in self.projects.values():
            company = project.company
            for year, month in months:
                first, last = month_bounds(year, month)
                if project.start > last or project.end < first:
                    continue
                summary = self.api.get(
                    f"projects/{project.id}/labor-summary",
                    "owner",
                    query={"from": first.isoformat(), "to": last.isoformat()},
                )
                rows = summary.get("rows", summary.get("workers", []))
                pay_day = date(year, month, 1) + timedelta(days=calendar.monthrange(year, month)[1] + 4)
                for row in rows:
                    owed = money(row.get("total_cost", 0))
                    if owed <= 0:
                        continue
                    story = self._pay_worker(project, company, row, owed, year, month, pay_day)
                    if story and notes_left > 0 and self.rnd.random() < 0.3:
                        notes_left -= 1
                        self._payment_note(project, row["worker_id"], year, month, story)

    def _pay_worker(self, project, company, row, owed, year, month, pay_day) -> str | None:
        """Pay one worker's month the way the office does it; returns what happened, for a payment note."""
        worker_id, name = row["worker_id"], row.get("worker_name", "")
        who = "owner" if company == "B" else ("admin2" if self.rnd.random() < 0.8 else "owner")
        method = self._wage_method(company)
        french = company == "B" or project.spec.get("manager") == "manager_fr"
        label = f"Salaire {month:02d}/{year}" if french else f"Lương tháng {month}/{year}"
        advance_label = f"Acompte sur salaire {month:02d}/{year}" if french else f"Ứng lương tháng {month}/{year}"
        if month == 11:
            roll = self.rnd.random()
            if roll < 0.25:
                return (
                    "Novembre pas encore payé — on attend le virement du client."
                    if french
                    else "Chưa trả lương tháng 11 — chờ client chuyển tiền đợt tới."
                )
            if roll < 0.45:
                part = min(owed, max(200.0, round(owed * self.rnd.choice([0.3, 0.5]) / 10) * 10))
                self._labor_invoice(
                    project, who, worker_id, name, part, advance_label, year, month, date(2026, 11, 20), method
                )
                return (
                    f"Acompte de {part:.0f} € versé le 20/11, le reste avec la paie de décembre."
                    if french
                    else f"Đã ứng {part:.0f} € ngày 20/11, phần còn lại trả cùng lương tháng 12."
                )
            day = pay_day + timedelta(days=self.rnd.choice([-1, 0, 0]))
            self._labor_invoice(project, who, worker_id, name, owed, label, year, month, day, method)
            return self._cash_story(method, french)
        if self.rnd.random() < 0.12 and owed > 600:
            advance = round(owed * 0.35 / 10) * 10
            self._labor_invoice(
                project, who, worker_id, name, advance, advance_label, year, month, date(year, month, 20), method
            )
            self._labor_invoice(
                project,
                who,
                worker_id,
                name,
                money(owed - advance),
                f"{label} (solde)" if french else f"{label} (phần còn lại)",
                year,
                month,
                pay_day,
                method,
            )
            return (
                f"Payé en deux fois : {advance:.0f} € le 20/{month:02d}, le solde le {pay_day:%d/%m}."
                if french
                else f"Trả 2 lần: ứng {advance:.0f} € ngày 20/{month:02d}, phần còn lại ngày {pay_day:%d/%m}."
            )
        day = pay_day + timedelta(days=self.rnd.choice([0, 0, 1, 2]))
        self._labor_invoice(project, who, worker_id, name, owed, label, year, month, day, method)
        return self._cash_story(method, french)

    def _cash_story(self, method: str | None, french: bool) -> str | None:
        if method not in (self.methods.get(("A", "cash")), self.methods.get(("B", "cash"))) or self.rnd.random() < 0.5:
            return None
        if french:
            return self.rnd.choice(
                [
                    "Payé en espèces sur le chantier, reçu signé.",
                    "Espèces remises en main propre, photo du reçu dans le groupe.",
                ]
            )
        return self.rnd.choice(
            [
                "Trả tiền mặt tại chantier, anh em đã ký nhận.",
                "Đưa tiền mặt tận tay, có ảnh biên nhận trong nhóm Zalo.",
                "Trả tiền mặt cho chef d'équipe cầm về chia cho anh em.",
            ]
        )

    def _wage_method(self, company: str) -> str | None:
        roll = self.rnd.random()
        if roll < 0.75:
            return self.methods[(company, "company")]
        if roll < 0.97:
            return self.methods[(company, "cash")]
        return self.methods[(company, "owner_card")]  # the owner covers a wage himself now and then

    def _labor_invoice(self, project, who, worker_id, name, amount, description, year, month, day, method) -> None:
        if day.weekday() >= 5:
            day -= timedelta(days=day.weekday() - 4)
        self.sim = at(day, 19, self.rnd.randint(0, 55))
        body = {
            "type": "labor",
            "issue_date": day.isoformat(),
            "recipient_name": name or "Ouvrier",
            "items": [{"description": description, "quantity": 1, "unit_price": money(amount)}],
            "service_month": f"{year}-{month:02d}-01",
            "worker_id": worker_id,
        }
        if method:
            body["payment_method_id"] = method
        res = self.api.post(f"projects/{project.id}/invoices", who, body)
        self.stamp("invoices", res["id"], self.sim)
        self.counts["wage payments"] += 1

    def _payment_note(self, project, worker_id, year, month, story: str) -> None:
        self.sim = at(date(year, month, 1) + timedelta(days=calendar.monthrange(year, month)[1] + 5), 20)
        self.api.put(
            f"projects/{project.id}/labor-payment-notes",
            "admin2" if project.company == "A" else "owner",
            {"month": f"{year}-{month:02d}", "worker_id": worker_id, "note": story},
        )
        self.counts["labor payment notes"] += 1

    # -- 6. expenses ----------------------------------------------------------------------

    def seed_expenses(self) -> None:
        scale = {
            "saintmaur": 3,
            "vitry": 3,
            "vincennes": 2,
            "boulogne": 2,
            "montreuil": 2,
            "ivry": 2,
            "creteil": 1,
            "nanterre": 1,
            "fontenay": 1,
            "paris11": 1,
            "levallois": 1,
        }
        for project in self.projects.values():
            monday = project.start - timedelta(days=project.start.weekday())
            week = 0
            while monday <= project.end:
                days = [d for d in weekdays(monday, monday + timedelta(days=4)) if project.active(d)]
                if days:
                    n = self.rnd.randint(max(scale[project.key] - 1, 0), scale[project.key])
                    for _ in range(n):
                        self._purchase(project, self.rnd.choice(days))
                    if self.rnd.random() < {3: 0.6, 2: 0.45, 1: 0.3}[scale[project.key]]:
                        self._delivery(project, self.rnd.choice(days))
                    if week % 3 == 1 and project.key not in ("fontenay",):
                        self._service(project, self.rnd.choice(days))
                    if week % 4 == 2:
                        self._other_cost(project, self.rnd.choice(days))
                monday += timedelta(days=7)
                week += 1
            self._releases(project)
        self._cash_advances()
        self._returns()
        self._refundables()
        self._attachments()

    def _expense_actor(self, project: Project) -> str:
        if project.company == "B":
            return "owner"
        manager = project.spec["manager"]
        roll = self.rnd.random()
        if manager and roll < 0.7:
            return manager
        return "admin2" if roll < 0.9 else "owner"

    def _purchase(self, project: Project, d: date) -> None:
        phase = project.phase(d)
        by_phase = {
            "early": ["Point P", "Leroy Merlin", "Leroy Merlin", "Würth", "Gedimat"],
            "mid": ["Leroy Merlin", "Point P", "Castorama", "Cedeo", "Leroy Merlin", "Würth"],
            "late": ["Brico Dépôt", "Tollens", "Leroy Merlin", "Castorama", "Cedeo"],
        }
        if project.spec["kind"] == "peinture":
            by_phase = {k: ["Tollens", "Leroy Merlin", "Leroy Merlin"] for k in by_phase}
        if project.spec["kind"] == "extension" and phase != "late":
            by_phase[phase] = by_phase[phase] + ["Gedimat", "Point P"]
        store = self.rnd.choice(by_phase[phase])
        address, catalogue = C.STORES[store]
        if project.spec["kind"] == "peinture":
            # A paint job buys paint and preparation, not plasterboard or tiles.
            keep = ("Enduit", "Bande", "Primaire", "Bâche", "Sacs", "Peinture", "Sous-couche", "Rouleau")
            catalogue = [item for item in catalogue if item[0].startswith(keep)]
        lines = self.rnd.sample(catalogue, k=min(len(catalogue), self.rnd.randint(1, 5)))
        ttc_entered = self.rnd.random() < 0.12
        items = []
        for desc, price, (qmin, qmax) in lines:
            qty = self.rnd.randint(qmin, qmax)
            unit = round(price * 1.2, 2) if ttc_entered else price
            items.append(
                {"description": desc, "quantity": qty, "unit_price": unit, "vat_rate": 0 if ttc_entered else 20}
            )
        who = self._expense_actor(project)
        method_key = self._purchase_method(project, who)
        body: dict[str, Any] = {
            "type": "materials_services",
            "issue_date": d.isoformat(),
            "recipient_name": store,
            "recipient_address": address,
            "items": items,
        }
        if method_key:
            body["payment_method_id"] = self.methods[(project.company, method_key)]
        roll = self.rnd.random()
        if roll < 0.08:
            body["notes"] = self.rnd.choice(
                [
                    "Mua thêm vì thiếu",
                    "Commande n° 4421 — retrait magasin",
                    "Hàng giao tận chantier",
                    "Livraison incluse",
                    "Đổi 2 tấm bị vỡ",
                ]
            )
        if roll > 0.965:
            body["highlight_color"] = self.rnd.choice(["red", "orange", "yellow", "green", "blue", "purple"])
        self.sim = at(d, self.rnd.randint(12, 20), self.rnd.randint(0, 59))
        res = self.api.post(f"projects/{project.id}/invoices", who, body)
        self.stamp("invoices", res["id"], self.sim)
        total = sum(i["quantity"] * i["unit_price"] * (1 + i["vat_rate"] / 100) for i in items)
        self.materials[project.key].append(
            {
                "id": res["id"],
                "store": store,
                "date": d,
                "items": items,
                "method": method_key,
                "total": total,
                "who": who,
            }
        )
        self.counts["material purchases"] += 1

    def _delivery(self, project: Project, d: date) -> None:
        """A bulk order delivered to site by a builders' merchant, paid from the company account."""
        phase = project.phase(d)
        kind = project.spec["kind"]
        if kind == "peinture":
            if any(m.get("delivery") for m in self.materials[project.key]):
                return  # one paint delivery covers a flat
            store = "Tollens"
        else:
            by_phase = {
                "early": ["Point P", "Point P", "Gedimat"] + (["Gedimat"] if kind in ("maison", "extension") else []),
                "mid": ["Point P", "Cedeo", "Cedeo", "Gedimat"],
                "late": ["Tollens", "Tollens", "Point P", "Cedeo"],
            }
            store = self.rnd.choice(by_phase[phase])
        catalogue = C.BULK_ORDERS[store].get(phase) or next(iter(C.BULK_ORDERS[store].values()))
        lines = self.rnd.sample(catalogue, k=min(len(catalogue), self.rnd.randint(2, 5)))
        items = [
            {"description": desc, "quantity": self.rnd.randint(qmin, qmax), "unit_price": price, "vat_rate": 20}
            for desc, price, (qmin, qmax) in lines
        ]
        fee = C.DELIVERY_FEES.get(store, 0.0)
        if fee:
            items.append(
                {
                    "description": "Livraison sur chantier (camion grue)",
                    "quantity": 1,
                    "unit_price": fee,
                    "vat_rate": 20,
                }
            )
        address, _catalogue = C.STORES[store]
        who = self._expense_actor(project)
        method = "company" if project.company == "B" else self.rnd.choice(["company", "company", "company_card"])
        body: dict[str, Any] = {
            "type": "materials_services",
            "issue_date": d.isoformat(),
            "recipient_name": store,
            "recipient_address": address,
            "items": items,
            "payment_method_id": self.methods[(project.company, method)],
        }
        if self.rnd.random() < 0.5:
            body["notes"] = f"Livraison chantier — BL n° {self.rnd.randint(100000, 999999)}"
        self.sim = at(d, self.rnd.randint(7, 10), self.rnd.randint(0, 59))
        res = self.api.post(f"projects/{project.id}/invoices", who, body)
        self.stamp("invoices", res["id"], self.sim)
        total = sum(i["quantity"] * i["unit_price"] * (1 + i["vat_rate"] / 100) for i in items)
        self.materials[project.key].append(
            {
                "id": res["id"],
                "store": store,
                "date": d,
                "items": items,
                "method": method,
                "total": total,
                "who": who,
                "delivery": True,
                "at": self.sim,
            }
        )
        self.counts["deliveries"] += 1

    def _purchase_method(self, project: Project, who: str) -> str | None:
        roll = self.rnd.random()
        if project.company == "B":
            return "company" if roll < 0.55 else ("owner_card" if roll < 0.8 else "cash")
        if roll < 0.38:
            return "company_card"
        if roll < 0.52:
            return "company"
        if roll < 0.64:
            return "owner_card"
        if roll < 0.76 and who == "manager":
            return "hung_card"
        if roll < 0.9:
            return "cash"
        return None

    def _fitting_service(self, project: Project, d: date, desc: str) -> str:
        """Swap a draw that makes no sense on this job (asbestos survey mid-job, mini-pelle in a flat...)."""
        allowed = C.SERVICES_FOR_KIND[project.spec["kind"]]
        done = {s["desc"] for s in self.services[project.key]}
        survey, skip, rotation = (
            "Diagnostic amiante avant travaux",
            "Location benne 10 m³ + évacuation gravats",
            "Rotation benne 8 m³",
        )
        if desc == survey and (desc in done or project.phase(d) != "early"):
            desc = rotation
        if desc not in allowed:
            desc = rotation
        if desc == rotation and skip not in done:
            desc = skip  # a skip is set down before it can be swapped
        if desc not in allowed:
            desc = "Location échafaudage roulant (semaine)"
        return desc

    def _service(self, project: Project, d: date) -> None:
        name, address, offers = self.rnd.choice(C.SERVICES)
        desc, price = self.rnd.choice(offers)
        # Replaced without a new random draw, so every later record stays the same.
        desc = self._fitting_service(project, d, desc)
        name, address, price = C.SERVICE_INDEX[desc]
        # Skip hire and diagnostics are often settled by cheque.
        method = "cheque" if project.company == "A" and self.rnd.random() < 0.3 else "company"
        self.sim = at(d, 11, self.rnd.randint(0, 59))
        body = {
            "type": "materials_services",
            "issue_date": d.isoformat(),
            "recipient_name": name,
            "recipient_address": address,
            "items": [{"description": desc, "quantity": 1, "unit_price": price, "vat_rate": 20}],
            "payment_method_id": self.methods[(project.company, method)],
        }
        res = self.api.post(f"projects/{project.id}/invoices", self._expense_actor(project), body)
        self.stamp("invoices", res["id"], self.sim)
        self.services[project.key].append({"date": d, "desc": desc})
        self.counts["services"] += 1

    def _other_cost(self, project: Project, d: date) -> None:
        supplier, desc, price = self.rnd.choice(C.OTHER_COSTS)
        self.sim = at(d, 17, self.rnd.randint(0, 59))
        method = "cash" if self.rnd.random() < 0.5 else ("company_card" if project.company == "A" else "company")
        body = {
            "type": "others",
            "issue_date": d.isoformat(),
            "recipient_name": supplier,
            "items": [{"description": desc, "quantity": 1, "unit_price": price}],
            "payment_method_id": self.methods[(project.company, method)],
        }
        res = self.api.post(f"projects/{project.id}/invoices", self._expense_actor(project), body)
        self.stamp("invoices", res["id"], self.sim)
        self.counts["other costs"] += 1

    def _releases(self, project: Project) -> None:
        """Money put into the site's purses by hand (paid factures add their own release)."""
        company = project.company
        client = project.spec["client"][0]
        who = "admin2" if company == "A" else "owner"
        # Sites whose acompte is not invoiced in the app: the client paid by transfer.
        if project.key in ("ivry", "nanterre", "creteil", "levallois", "montreuil"):
            d = max(project.start + timedelta(days=2), C.DATA_START)
            while d.weekday() >= 5:
                d += timedelta(days=1)
            amount = round(project.spec["budget"] * 0.3 / 100) * 100
            self.acomptes[project.key] = (d, float(amount))
            self.sim = at(d, 10, 15)
            body = {
                "type": "released_funds",
                "issue_date": d.isoformat(),
                "recipient_name": client,
                "items": [
                    {
                        "description": "Acompte 30 % à la signature (virement client)",
                        "quantity": 1,
                        "unit_price": amount,
                    }
                ],
                "payment_method_id": self.methods[(company, "company")],
            }
            res = self.api.post(f"projects/{project.id}/invoices", who, body)
            self.stamp("invoices", res["id"], self.sim)
            self.counts["fund releases"] += 1
        # The owner puts his own money in on a few sites (personal purse).
        if project.key in ("vitry", "saintmaur", "boulogne", "paris11"):
            d = project.start + timedelta(days=self.rnd.randint(10, 30))
            while d.weekday() >= 5:
                d += timedelta(days=1)
            d = min(d, C.DATA_END)
            self.sim = at(d, 21, 5)
            body = {
                "type": "released_funds",
                "issue_date": d.isoformat(),
                "recipient_name": C.PERSONAS["owner"][0],
                "items": [
                    {
                        "description": "Anh Quân bỏ tiền cá nhân mua vật tư trước",
                        "quantity": 1,
                        "unit_price": float(self.rnd.choice([1500, 2000, 2500, 3000])),
                    }
                ],
                "payment_method_id": self.methods[(company, "owner_card")],
                "notes": "Sẽ hoàn lại khi client trả đợt tiếp theo",
            }
            res = self.api.post(f"projects/{project.id}/invoices", "owner", body)
            self.stamp("invoices", res["id"], self.sim)
            self.counts["fund releases"] += 1

    def _cash_advances(self) -> None:
        plan = [
            ("vitry", "manager", date(2026, 9, 14), 500),
            ("saintmaur", "manager", date(2026, 10, 5), 800),
            ("vincennes", "manager_fr", date(2026, 10, 12), 300),
            ("vitry", "manager", date(2026, 11, 16), 400),
            ("montreuil", "manager_fr", date(2026, 11, 23), 300),
        ]
        for key, persona, d, amount in plan:
            project = self.projects[key]
            self.sim = at(d, 8, 30)
            body = {
                "type": "released_funds",
                "is_cash_advance": True,
                "issue_date": d.isoformat(),
                "recipient_name": C.PERSONAS[persona][0],
                "items": [
                    {
                        "description": "Ứng tiền mặt mua vật tư lẻ cho chantier",
                        "quantity": 1,
                        "unit_price": float(amount),
                    }
                ],
                "payment_method_id": self.methods[("A", "company")],
            }
            res = self.api.post(f"projects/{project.id}/invoices", "admin2", body)
            self.stamp("invoices", res["id"], self.sim)
            self.counts["cash advances"] += 1

    def _returns(self) -> None:
        plan = [("vitry", "cash"), ("saintmaur", "avoir"), ("vincennes", "cash"), ("boulogne", "avoir"), ("ivry", None)]
        for key, settled in plan:
            stores = ("Leroy Merlin", "Brico Dépôt", "Castorama") + (
                ("Point P", "Gedimat") if settled == "avoir" else ()
            )
            purchases = [
                p
                for p in self.materials[key]
                if p["store"] in stores and not p["items"][0]["description"].startswith("Livraison")
            ]
            if not purchases:
                continue
            source = self.rnd.choice(purchases[: max(1, len(purchases) - 2)])
            goods = [i for i in source["items"] if not i["description"].startswith("Livraison")]
            line = max(goods, key=lambda i: i["quantity"] * i["unit_price"])
            q = int(line["quantity"])
            qty = 1 if q <= 1 else self.rnd.randint(1, max(1, round(q * 0.4)))
            d = source["date"] + timedelta(days=self.rnd.randint(3, 9))
            while d.weekday() >= 5:
                d += timedelta(days=1)
            d = min(d, C.DATA_END)
            body: dict[str, Any] = {
                "type": "return",
                "issue_date": d.isoformat(),
                "recipient_name": source["store"],
                "items": [
                    {
                        "description": f"Retour : {line['description']}",
                        "quantity": qty,
                        "unit_price": -line["unit_price"],
                        "vat_rate": line["vat_rate"],
                    }
                ],
            }
            if settled:
                body["refunds_invoice_id"] = source["id"]
                body["settled_via"] = settled
            if settled == "avoir":
                later = [p for p in self.materials[key] if p["store"] == source["store"] and p["date"] > d]
                target = later[0] if later else None
                if target is not None:
                    total = sum(i["quantity"] * i["unit_price"] * (1 + i["vat_rate"] / 100) for i in body["items"])
                    if abs(total) <= target["total"]:
                        body["applied_to_invoice_id"] = target["id"]
            if settled is None:
                body["notes"] = "Trả hàng thừa, chưa có hóa đơn gốc"
            self.sim = at(d, 16, self.rnd.randint(0, 59))
            res = self.api.post(f"projects/{self.pid(key)}/invoices", self._expense_actor(self.projects[key]), body)
            self.stamp("invoices", res["id"], self.sim)
            self.counts["returns"] += 1

    def _refundables(self) -> None:
        personal = [
            (key, p)
            for key, items in self.materials.items()
            for p in items
            if p["method"] in ("owner_card", "hung_card") and self.projects[key].company == "A"
        ]
        personal.sort(key=lambda kp: kp[1]["date"])
        for idx, (key, p) in enumerate(personal):
            old = p["date"] < date(2026, 11, 1)
            if old and idx % 4 != 0:
                status, by = "refunded", ("bank" if idx % 3 == 0 else "company")
            elif idx % 5 == 1:
                status, by = "refund_pending", None
            else:
                status, by = "refundable", None
            self.sim = at(min(p["date"] + timedelta(days=self.rnd.randint(1, 12)), C.DATA_END), 21, 0)
            body: dict[str, Any] = {"refundable_status": "refundable"}
            self.api.patch(f"billing/materials-expenses/{p['id']}", "owner", body)
            if status != "refundable":
                body = {"refundable_status": status}
                if by:
                    body["refunded_by"] = by
                self.api.patch(f"billing/materials-expenses/{p['id']}", "owner", body)
            self.counts[f"refundable ({status})"] += 1

    def _attachments(self) -> None:
        chosen = []
        for key in ("vitry", "saintmaur", "vincennes", "montreuil", "boulogne", "ivry"):
            purchases = self.materials[key]
            chosen += self.rnd.sample(purchases, k=min(2, len(purchases)))
        for idx, p in enumerate(chosen):
            lines = [(i["description"], i["quantity"], i["unit_price"]) for i in p["items"]]
            if idx % 3 == 2:
                content = M.simple_pdf(
                    f"Facture {p['store']}",
                    f"Date : {p['date'].strftime('%d/%m/%Y')}",
                    [f"{q:g} x {d} — {u:.2f} € HT" for d, q, u in lines] + [f"Total TTC : {p['total']:.2f} €"],
                )
                filename, mime = (
                    f"facture-{p['store'].lower().replace(' ', '-')}-{p['date'].isoformat()}.pdf",
                    "application/pdf",
                )
            else:
                content = M.receipt_jpeg(p["store"], lines, p["total"], p["date"], seed=idx)
                filename, mime = f"ticket-{p['date'].strftime('%Y%m%d')}-{idx}.jpg", "image/jpeg"
            project_key = next(k for k, items in self.materials.items() if p in items)
            self.sim = at(p["date"], 20, 30)
            self.api.req(
                "POST",
                f"projects/{self.pid(project_key)}/invoices/{p['id']}/attachments",
                p["who"],
                data={"file": (io.BytesIO(content), filename, mime)},
            )
            self.counts["expense attachments"] += 1

    # -- 6b. labor calendar activities -------------------------------------------------------

    def seed_activities(self) -> None:
        """Site events on the labor calendar: start and handover, deliveries, hired equipment, visits."""
        rnd = self.act_rnd
        for project in self.projects.values():
            lang = "fr" if self._french(project) else "vi"
            events: list[tuple[date, int, int, str]] = [(project.start, 8, 0, C.ACTIVITY_START[lang])]
            if project.spec["end"] is not None:
                events.append((project.end, 16, 30, C.ACTIVITY_HANDOVER[lang]))
            for m in self.materials[project.key]:
                if not m.get("delivery"):
                    continue
                local = m["at"] + _PARIS_OFFSET
                names = [i["description"] for i in m["items"] if not i["description"].startswith("Livraison")]
                title = rnd.choice(C.ACTIVITY_DELIVERY[lang]).format(
                    store=m["store"], hour=f"{local.hour}h{local.minute:02d}", items=", ".join(names[:2])
                )
                events.append((m["date"], local.hour, local.minute, title))
            for s in self.services[project.key]:
                vi, fr = C.ACTIVITY_SERVICES[s["desc"]]
                events.append((s["date"], 8, rnd.randint(0, 40), fr if lang == "fr" else vi))
            texts = C.ACTIVITY_EVENTS[lang]
            group = texts[C.ACTIVITY_GROUP[project.spec["kind"]]]
            for d in weekdays(project.start, project.end):
                if rnd.random() < 0.06:
                    pool = texts["all"] + group[project.phase(d)]
                    events.append((d, rnd.randint(9, 17), rnd.randint(0, 59), rnd.choice(pool)))
            who = self.manager_of(project.key)
            for d, hour, minute, title in sorted(events):
                self.sim = at(d, hour, minute)
                res = self.api.post(
                    f"projects/{project.id}/labor-activities", who, {"date": d.isoformat(), "title": title}
                )
                self.stamp("labor_activities", res["id"], self.sim)
                self.counts["labor activities"] += 1

    # -- 7. billing (devis / factures) -------------------------------------------------------

    def seed_billing(self) -> None:
        self.factures: dict[str, list[dict]] = {}
        self.devis_ht: dict[str, float] = {}
        self.devis_vat: dict[str, float] = {}
        self._templates()
        docs = self._billing_plan()
        docs.sort(key=lambda d: d["issue"])
        for doc in docs:
            self._billing_doc(doc)

    def _templates(self) -> None:
        cid = self.companies["A"]
        self.sim = at(date(2026, 8, 26), 21)
        templates = [
            ("SDB complète (forfait)", "devis", "sdb_cuisine", 10),
            ("Peinture appartement au m²", "devis", "peinture", 10),
            ("Facture d'acompte 30 %", "facture", None, 10),
        ]
        for name, kind, lines_key, vat in templates:
            if lines_key:
                items = [
                    {"category": cat, "description": desc, "quantity": q, "unit_price": p, "vat_rate": v}
                    for cat, desc, q, p, v in C.DEVIS_LINES[lines_key]
                ]
            else:
                items = [
                    {"description": "Acompte de 30 % sur devis n° …", "quantity": 1, "unit_price": 0, "vat_rate": 10}
                ]
            body = {
                "company_id": cid,
                "name": name,
                "kind": kind,
                "items": items,
                "default_vat_rate": vat,
                "terms": C.TERMS_DEVIS if kind == "devis" else "Paiement à réception.",
            }
            res = self.api.post("billing-document-templates", "owner", body)
            self.stamp("billing_document_templates", res["id"], self.sim)
            self.counts["billing templates"] += 1
        self.sim = at(date(2026, 10, 1), 21)
        res = self.api.post(
            "billing-document-templates",
            "owner",
            {
                "company_id": self.companies["B"],
                "name": "Rénovation studio",
                "kind": "devis",
                "items": [
                    {"category": cat, "description": desc, "quantity": q, "unit_price": p, "vat_rate": v}
                    for cat, desc, q, p, v in C.DEVIS_LINES["appartement"][:4]
                ],
                "default_vat_rate": 10,
            },
        )
        self.stamp("billing_document_templates", res["id"], self.sim)
        self.counts["billing templates"] += 1

    def _billing_plan(self) -> list[dict]:
        D = date
        plan: list[dict] = []

        def devis(
            key,
            issue,
            transitions,
            project=True,
            client=None,
            kind=None,
            ref=None,
            who="owner",
            target=None,
            notes=None,
        ):
            spec = self.projects[key].spec if key else None
            if key and project and kind is None:
                # The signed devis carries the site's budget (less the avenant signed separately).
                avenant = C.DEVIS_AVENANTS.get(key)
                kind = avenant[0] if avenant else spec["kind"]
                target = spec["budget"] * (1 - avenant[2]) if avenant else spec["budget"]
            plan.append(
                {
                    "ref": ref,
                    "kind": "devis",
                    "issue": issue,
                    "transitions": transitions,
                    "project": key if project else None,
                    "client": client or spec["client"],
                    "lines": kind or spec["kind"],
                    "company": self.projects[key].company if key else "A",
                    "who": who,
                    "target": target,
                    "notes": notes,
                }
            )

        def facture(key, issue, transitions, share=None, label=None, from_devis=None, ref=None, who="owner"):
            spec = self.projects[key].spec
            plan.append(
                {
                    "ref": ref,
                    "kind": "facture",
                    "issue": issue,
                    "transitions": transitions,
                    "project": key,
                    "client": spec["client"],
                    "lines": spec["kind"],
                    "share": share,
                    "label": label,
                    "from_devis": from_devis,
                    "company": self.projects[key].company,
                    "who": who,
                }
            )

        # Accepted devis of every site (signed before the work started).
        devis("saintmaur", D(2026, 8, 12), [("sent", D(2026, 8, 12)), ("accepted", D(2026, 8, 20))], ref="dv-saintmaur")
        devis("creteil", D(2026, 8, 18), [("sent", D(2026, 8, 18)), ("accepted", D(2026, 8, 24))], ref="dv-creteil")
        devis("nanterre", D(2026, 8, 3), [("sent", D(2026, 8, 3)), ("accepted", D(2026, 8, 21))], ref="dv-nanterre")
        devis("vitry", D(2026, 8, 20), [("sent", D(2026, 8, 20)), ("accepted", D(2026, 8, 26))], ref="dv-vitry")
        devis("ivry", D(2026, 8, 25), [("sent", D(2026, 8, 25)), ("accepted", D(2026, 8, 28))], ref="dv-ivry")
        devis("vincennes", D(2026, 8, 31), [("sent", D(2026, 8, 31)), ("accepted", D(2026, 9, 3))], ref="dv-vincennes")
        devis("montreuil", D(2026, 9, 22), [("sent", D(2026, 9, 22)), ("accepted", D(2026, 9, 29))], ref="dv-montreuil")
        devis(
            "boulogne", D(2026, 10, 20), [("sent", D(2026, 10, 20)), ("accepted", D(2026, 10, 27))], ref="dv-boulogne"
        )
        devis("fontenay", D(2026, 11, 9), [("sent", D(2026, 11, 9)), ("accepted", D(2026, 11, 12))], ref="dv-fontenay")
        devis("paris11", D(2026, 10, 1), [("sent", D(2026, 10, 1)), ("accepted", D(2026, 10, 6))], ref="dv-paris11")
        devis(
            "levallois", D(2026, 10, 28), [("sent", D(2026, 10, 28)), ("accepted", D(2026, 11, 3))], ref="dv-levallois"
        )
        for key, (_main, kind, share, issue, accepted, label) in C.DEVIS_AVENANTS.items():
            devis(
                key,
                issue,
                [("sent", issue), ("accepted", accepted)],
                kind=kind,
                ref=f"dv-{key}-avenant",
                target=self.projects[key].spec["budget"] * share,
                notes=label,
            )
        # Prospects (no site yet): every other devis status.
        p = C.PROSPECTS
        devis(
            None,
            D(2026, 9, 10),
            [("sent", D(2026, 9, 10)), ("expired", D(2026, 10, 15))],
            project=False,
            client=(p[0][0], p[0][1], None),
            kind=p[0][2],
        )
        devis(
            None,
            D(2026, 9, 15),
            [("sent", D(2026, 9, 16)), ("expired", D(2026, 10, 20))],
            project=False,
            client=(p[5][0], p[5][1], None),
            kind=p[5][2],
        )
        devis(
            None,
            D(2026, 10, 8),
            [("sent", D(2026, 10, 8)), ("rejected", D(2026, 10, 21))],
            project=False,
            client=(p[4][0], p[4][1], None),
            kind=p[4][2],
        )
        devis(
            None,
            D(2026, 10, 20),
            [("sent", D(2026, 10, 20)), ("rejected", D(2026, 11, 2))],
            project=False,
            client=(p[6][0], p[6][1], None),
            kind=p[6][2],
            who="admin2",
        )
        devis(
            None,
            D(2026, 11, 18),
            [("sent", D(2026, 11, 18))],
            project=False,
            client=(p[3][0], p[3][1], None),
            kind=p[3][2],
        )
        devis(
            None,
            D(2026, 11, 25),
            [("sent", D(2026, 11, 25))],
            project=False,
            client=(p[0][0], p[0][1], None),
            kind=p[0][2],
            who="admin2",
        )
        devis(
            None,
            D(2026, 12, 1),
            [("sent", D(2026, 12, 1))],
            project=False,
            client=(p[1][0], p[1][1], None),
            kind=p[1][2],
        )
        devis(
            None,
            D(2026, 12, 3),
            [("sent", D(2026, 12, 3))],
            project=False,
            client=(p[2][0], p[2][1], None),
            kind=p[2][2],
        )
        devis(None, D(2026, 12, 4), [], project=False, client=(p[5][0], p[5][1], None), kind=p[5][2])
        devis(None, D(2026, 12, 7), [], project=False, client=(p[4][0], p[4][1], None), kind=p[4][2])
        devis(None, D(2026, 12, 8), [], project=False, client=(p[1][0], p[1][1], None), kind=p[1][2], who="admin2")
        devis("levallois", D(2026, 12, 2), [], kind="peinture")  # avenant draft on a B site

        # Factures.
        facture(
            "saintmaur",
            D(2026, 8, 24),
            [("sent", D(2026, 8, 24)), ("paid", D(2026, 9, 4))],
            share=0.3,
            label="Acompte 30 % à la commande",
        )
        facture(
            "vitry",
            D(2026, 8, 28),
            [("sent", D(2026, 8, 28)), ("paid", D(2026, 9, 8))],
            share=0.3,
            label="Acompte 30 % à la commande",
        )
        facture(
            "vincennes",
            D(2026, 9, 4),
            [("sent", D(2026, 9, 4)), ("paid", D(2026, 9, 28))],
            share=0.3,
            label="Acompte 30 % à la commande",
        )
        facture(
            "ivry",
            D(2026, 10, 15),
            [("sent", D(2026, 10, 15)), ("overdue", D(2026, 11, 16))],
            share=0.35,
            label="Situation n°1 — avancement 35 %",
            who="admin2",
        )
        facture(
            "saintmaur",
            D(2026, 10, 5),
            [("sent", D(2026, 10, 5)), ("paid", D(2026, 10, 28))],
            share=0.25,
            label="Situation n°1 — gros œuvre extension",
        )
        facture(
            "montreuil",
            D(2026, 10, 30),
            [("sent", D(2026, 10, 30)), ("overdue", D(2026, 12, 1))],
            from_devis="dv-montreuil",
            share=0.3,
            label="Situation n°1 — curage, réseaux et ouverture vitrine",
        )
        facture(
            "nanterre",
            D(2026, 10, 19),
            [("sent", D(2026, 10, 19)), ("paid", D(2026, 11, 18))],
            from_devis="dv-nanterre",
            share=0.7,
            label="Solde des travaux — 70 % (acompte 30 % déjà versé)",
        )
        facture(
            "boulogne",
            D(2026, 10, 28),
            [("sent", D(2026, 10, 28)), ("paid", D(2026, 11, 4))],
            share=0.3,
            label="Acompte 30 % à la commande",
        )
        facture(
            "vitry",
            D(2026, 10, 30),
            [("sent", D(2026, 10, 30)), ("paid", D(2026, 11, 16))],
            share=0.25,
            label="Situation n°1 — démolition, placo, réseaux",
        )
        facture(
            "vincennes",
            D(2026, 11, 2),
            [("sent", D(2026, 11, 2)), ("cancelled", D(2026, 11, 3))],
            share=0.4,
            label="Situation n°1 (erreur de montant — annulée)",
        )
        facture(
            "vincennes",
            D(2026, 11, 3),
            [("sent", D(2026, 11, 3)), ("paid", D(2026, 11, 25))],
            share=0.3,
            label="Situation n°1 — cloisons et électricité",
        )
        facture(
            "creteil",
            D(2026, 11, 9),
            [("sent", D(2026, 11, 9)), ("paid", D(2026, 11, 24))],
            from_devis="dv-creteil",
            share=0.7,
            label="Solde des travaux — 70 % (acompte 30 % déjà versé)",
        )
        facture(
            "saintmaur",
            D(2026, 11, 20),
            [("sent", D(2026, 11, 20))],
            share=0.2,
            label="Situation n°2 — charpente et couverture",
        )
        facture(
            "vitry",
            D(2026, 12, 2),
            [("sent", D(2026, 12, 2))],
            share=0.2,
            label="Situation n°2 — carrelage et faïence",
            who="admin2",
        )
        facture("fontenay", D(2026, 12, 5), [], from_devis="dv-fontenay", share=0.3, label="Acompte 30 % sur devis")
        facture("vitry", D(2026, 12, 7), [], share=0.15, label="Situation n°3 — peinture (brouillon)")
        facture(
            "paris11",
            D(2026, 10, 7),
            [("sent", D(2026, 10, 7)), ("paid", D(2026, 10, 20))],
            from_devis="dv-paris11",
            share=0.3,
            label="Acompte 30 %",
        )
        facture(
            "levallois",
            D(2026, 12, 1),
            [("sent", D(2026, 12, 1))],
            share=0.25,
            label="Situation n°1 — démolition et plâtrerie",
        )
        return plan

    def _scaled_items(self, kind: str, target_ttc: float | None) -> list[dict]:
        """Devis lines sized to the job: measured lines scale in quantity, lump sums in price.

        With a target, the total TTC lands on it (the project budget comes from the signed devis)."""
        base = C.DEVIS_LINES[kind]
        base_ttc = sum(q * p * (1 + v / 100) for _c, _d, q, p, v in base)
        factor = target_ttc / base_ttc if target_ttc else self.rnd.uniform(0.75, 1.5)
        items = []
        for cat, desc, q, p, v in base:
            jitter = self.rnd.uniform(0.92, 1.08)
            if q == 1:
                qty, price = 1, max(50.0, round(p * factor * jitter / 10) * 10.0)
            else:
                qty, price = max(1, round(q * factor * jitter)), float(p)
            items.append({"category": cat, "description": desc, "quantity": qty, "unit_price": price, "vat_rate": v})
        if target_ttc:
            ttc = sum(i["quantity"] * i["unit_price"] * (1 + i["vat_rate"] / 100) for i in items)
            lump = max((i for i in items if i["quantity"] == 1), key=lambda i: i["unit_price"], default=None)
            if lump is not None:
                lump["unit_price"] = round(lump["unit_price"] + (target_ttc - ttc) / (1 + lump["vat_rate"] / 100), 2)
        return items

    def _share_line(self, key: str, share: float, label: str) -> list[dict]:
        total_ht = self.devis_ht.get(key, 0.0)
        vat = self.devis_vat.get(key, 10)
        return [{"description": label, "quantity": 1, "unit_price": money(total_ht * share), "vat_rate": vat}]

    def _billing_doc(self, doc: dict) -> None:
        company = doc["company"]
        cid = self.companies[company]
        who = doc["who"] if company == "A" else "owner"
        client_name, client_address, client_email = doc["client"]
        self.sim = at(doc["issue"], 10, self.rnd.randint(0, 59))
        if doc["kind"] == "facture" and doc.get("from_devis"):
            source = self.billing_refs[doc["from_devis"]]
            res = self.api.post(
                f"billing-documents/{source}/convert-to-facture",
                who,
                {"company_id": cid},
            )
            doc_id = res["id"]
            # The app dates a converted facture today; move it back to when it was really issued.
            update: dict[str, Any] = {
                "issue_date": doc["issue"].isoformat(),
                "payment_due_date": (doc["issue"] + timedelta(days=30)).isoformat(),
                "payment_terms": "Virement à 30 jours",
            }
            if doc.get("share"):
                update["items"] = self._share_line(doc["project"], doc["share"], doc["label"])
            res = self.api.put(f"billing-documents/{doc_id}", who, update)
        else:
            if doc["kind"] == "devis":
                items = self._scaled_items(doc["lines"], doc.get("target"))
                if doc["transitions"] and doc["transitions"][-1][0] == "accepted" and doc.get("project"):
                    key = doc["project"]
                    self.devis_ht[key] = self.devis_ht.get(key, 0.0) + sum(
                        i["quantity"] * i["unit_price"] for i in items
                    )
                    self.devis_vat.setdefault(key, items[0]["vat_rate"])
            elif doc.get("share"):
                items = self._share_line(doc["project"], doc["share"], doc["label"])
            else:
                items = self._scaled_items(doc["lines"], None)
            body: dict[str, Any] = {
                "company_id": cid,
                "kind": doc["kind"],
                "issue_date": doc["issue"].isoformat(),
                "recipient_name": client_name,
                "recipient_address": client_address,
                "items": items,
            }
            if client_email:
                body["recipient_email"] = client_email
            if doc.get("project"):
                body["project_id"] = self.pid(doc["project"])
            if doc.get("notes"):
                body["notes"] = doc["notes"]
            if doc["kind"] == "devis":
                body["validity_until"] = (doc["issue"] + timedelta(days=30)).isoformat()
                body["terms"] = C.TERMS_DEVIS
                body["signature_block_text"] = C.SIGNATURE_TEXT
            else:
                body["payment_due_date"] = (doc["issue"] + timedelta(days=30)).isoformat()
                body["payment_terms"] = "Virement à 30 jours"
            res = self.api.post("billing-documents", who, body)
            doc_id = res["id"]
        if doc.get("ref"):
            self.billing_refs[doc["ref"]] = doc_id
        last = self.sim
        for status, when in doc["transitions"]:
            self.sim = at(when, 11, self.rnd.randint(0, 59))
            self.api.patch(f"billing-documents/{doc_id}/status", who, {"new_status": status})
            last = self.sim
        # Devis signed before the company moved to Folio were typed in on its first evening.
        onboarding = at(date(2026, 8, 24), 21, 0) if company == "A" else at(date(2026, 9, 28), 21, 0)
        created = max(at(doc["issue"], 10, 5), onboarding + timedelta(minutes=self.rnd.randint(0, 50)))
        self.stamp("billing_documents", doc_id, created, max(last, created))
        if doc["kind"] == "facture" and doc.get("project"):
            final = doc["transitions"][-1] if doc["transitions"] else ("draft", doc["issue"])
            self.factures.setdefault(doc["project"], []).append(
                {
                    "number": res.get("document_number"),
                    "status": final[0],
                    "when": final[1],
                    "due": doc["issue"] + timedelta(days=30),
                    "ttc": float(res.get("total_ttc") or 0),
                    "label": doc.get("label") or "",
                }
            )
        self.counts[f"{doc['kind']} ({doc['transitions'][-1][0] if doc['transitions'] else 'draft'})"] += 1

    # -- 8. chiffrage -----------------------------------------------------------------------

    def seed_chiffrage(self) -> None:
        plans = [
            ("vitry", "manager", C.CHIFFRAGE_ROOMS_VI, None),
            ("saintmaur", "manager", C.CHIFFRAGE_ROOMS_VI[:5], [0, 1, 2, 3, 5]),
            ("vincennes", "manager_fr", C.CHIFFRAGE_ROOMS_FR, None),
            ("boulogne", "owner", C.CHIFFRAGE_ROOMS_FR[:6], [1, 2, 3, 4, 5]),
        ]
        for key, who, rooms, poste_idx in plans:
            project = self.projects[key]
            base = project.start - timedelta(days=4)
            self.sim = at(base, 21)
            room_ids = []
            for name in rooms:
                res = self.api.post(f"projects/{project.id}/chiffrage/rooms", who, {"name": name})
                room_ids.append(res["id"])
                self.counts["chiffrage rooms"] += 1
            store_ids = {}
            for store, (address, url) in C.CHIFFRAGE_STORES.items():
                res = self.api.post(
                    f"projects/{project.id}/chiffrage/stores",
                    who,
                    {"name": store, "address": address, "website_url": url},
                )
                store_ids[store] = res["id"]
            postes = [C.CHIFFRAGE_POSTES[i] for i in poste_idx] if poste_idx else C.CHIFFRAGE_POSTES
            for p_index, (poste_name, articles) in enumerate(postes):
                res = self.api.post(f"projects/{project.id}/chiffrage/postes", who, {"name": poste_name})
                poste_id = res["id"]
                self.counts["chiffrage postes"] += 1
                for name, qty, unit, room_index, quotes in articles:
                    scale = {"saintmaur": 1.3, "vitry": 1.0, "vincennes": 0.8, "boulogne": 0.9}[key]
                    quantity = max(1, round(qty * scale)) if unit not in ("forfait",) else qty
                    body: dict[str, Any] = {"name": name, "quantity": str(quantity), "unit": unit}
                    if room_index is not None and room_index < len(room_ids):
                        body["room_id"] = room_ids[room_index]
                    art = self.api.post(f"projects/{project.id}/chiffrage/postes/{poste_id}/articles", who, body)
                    self.counts["chiffrage articles"] += 1
                    first_quote = None
                    for q_index, (store, price) in enumerate(quotes):
                        q = self.api.post(
                            f"projects/{project.id}/chiffrage/articles/{art['id']}/quotes",
                            who,
                            {"unit_price_ht": str(price), "tva_rate": "20", "store_id": store_ids[store]},
                        )
                        self.counts["chiffrage quotes"] += 1
                        if q_index == 0:
                            first_quote = q["id"]
                    if first_quote and self.rnd.random() < 0.85:
                        self.api.post(f"projects/{project.id}/chiffrage/quotes/{first_quote}/select", who)
                    # Shopping list: the first postes are bought (sometimes more than planned, some returned).
                    bought_phase = p_index < (3 if key in ("vitry", "saintmaur") else 2)
                    if bought_phase and self.rnd.random() < 0.8:
                        extra = self.rnd.choice([0, 0, 0, 1, 2]) if unit in ("u", "sac", "rouleau") else 0
                        upd: dict[str, Any] = {"purchased": True, "purchased_quantity": str(quantity + extra)}
                        if extra and self.rnd.random() < 0.6:
                            upd["returned_quantity"] = str(extra)
                        self.api.patch(f"projects/{project.id}/chiffrage/articles/{art['id']}", who, upd)
                        self.counts["chiffrage articles bought"] += 1

    # -- 9. planning, notes ----------------------------------------------------------------------

    def seed_tasks(self) -> None:
        for key, (creator, tasks) in C.TASKS.items():
            project = self.projects[key]
            allowed = self._project_users(key)
            for idx, (title, desc, status, priority, labels, assignee, due) in enumerate(tasks):
                created = C.TODAY - timedelta(days=self.rnd.randint(3, 40))
                self.sim = at(created, 8, self.rnd.randint(0, 59))
                body: dict[str, Any] = {"title": title, "status": status, "priority": priority, "labels": labels}
                if desc:
                    body["description"] = desc
                if assignee and assignee in allowed:
                    body["assignee_id"] = self.users[assignee]
                if due is not None:
                    body["due_date"] = (C.TODAY + timedelta(days=due)).isoformat()
                res = self.api.post(f"projects/{project.id}/tasks", creator, body)
                self.stamp("tasks", res["id"], self.sim)
                self.counts["tasks"] += 1

    def _project_users(self, key: str) -> set[str]:
        users = {"owner", "admin2"}
        for persona, sites in C.MANAGER_SITES.items():
            if key in sites:
                users.add(persona)
        return users

    def _note_facts(self, key: str) -> tuple[dict[str, str], dict[str, date]]:
        """Amounts and dates the journal mentions, taken from what was actually recorded."""

        def eur(x: float) -> str:
            return f"{x:,.0f}".replace(",", " ")

        facts: dict[str, str] = {}
        when: dict[str, date] = {}
        factures = self.factures.get(key, [])
        paid = [f for f in factures if f["status"] == "paid"]
        if key in self.acomptes:
            d, amount = self.acomptes[key]
            facts.update(acompte=eur(amount), acompte_date=f"{d:%d/%m}")
            when["acompte"] = d
        elif paid:
            first = min(paid, key=lambda f: f["when"])
            facts.update(acompte=eur(first["ttc"]), acompte_date=f"{first['when']:%d/%m}")
            when["acompte"] = first["when"]
        if paid:
            last = max(paid, key=lambda f: f["when"])
            facts.update(paid=eur(last["ttc"]), paid_date=f"{last['when']:%d/%m}", paid_label=last["label"])
            when["paid"] = last["when"]
        overdue = [f for f in factures if f["status"] == "overdue"]
        if overdue:
            facts.update(overdue_number=overdue[0]["number"] or "", overdue_due=f"{overdue[0]['due']:%d/%m}")
            when["overdue"] = overdue[0]["when"]
        return facts, when

    def seed_notes(self) -> None:
        for key, (who, notes) in C.NOTES.items():
            project = self.projects[key]
            facts, fact_days = self._note_facts(key)
            last_day = min(project.end, C.DATA_END)
            first_day = max(project.start, last_day - timedelta(days=60))
            for category, title, desc, done in notes:
                used = [name for name in ("acompte", "paid", "overdue") if "{" + name in desc]
                if used and used[0] not in fact_days:
                    continue  # nothing happened that this note could talk about
                desc = desc.format(**facts)
                if used:
                    created = fact_days[used[0]] + timedelta(days=self.rnd.randint(0, 1))
                else:
                    created = first_day + timedelta(days=self.rnd.randint(0, max((last_day - first_day).days, 0)))
                created = min(created, C.DATA_END)
                self.sim = at(created, 12, self.rnd.randint(0, 59))
                res = self.api.post(
                    f"projects/{project.id}/notes", who, {"title": title, "description": desc, "category": category}
                )
                updated = self.sim
                if done:
                    self.sim = at(min(created + timedelta(days=self.rnd.randint(0, 5)), C.DATA_END), 18)
                    self.api.patch(f"projects/{project.id}/notes/{res['id']}", who, {"status": "done"})
                    updated = self.sim
                self.stamp("notes", res["id"], at(created, 12, 0), updated)
                self.counts["notes"] += 1

    # -- 10. photos, documents, analyses -----------------------------------------------------------

    def seed_files(self) -> None:
        number = 0
        captions_vi = [
            "Hiện trạng trước khi phá dỡ",
            "Đi ống nước phòng tắm",
            "Dựng khung placo tầng 2",
            "Tủ điện mới",
            "Lát gạch phòng khách",
            "Ốp faïence phòng tắm",
            "Đổ bê tông móng",
            "Khung gỗ mái extension",
            "Sơn lót hoàn thiện",
            "Bàn giao từng phần",
        ]
        captions_fr = [
            "État des lieux avant travaux",
            "Saignées électriques",
            "Cloisons chambres",
            "Tableau électrique posé",
            "Faïence salle de bains",
            "Vitrine posée",
            "Laboratoire carrelé",
            "Peinture séjour",
        ]
        for key, count, who in (
            ("vitry", 10, "manager"),
            ("saintmaur", 8, "manager"),
            ("vincennes", 8, "manager_fr"),
            ("montreuil", 6, "manager_fr"),
            ("boulogne", 4, "owner"),
        ):
            project = self.projects[key]
            days = weekdays(project.start, project.end)
            captions = captions_fr if project.spec["manager"] == "manager_fr" else captions_vi
            for i in range(count):
                number += 1
                d = days[min(len(days) - 1, int(i * len(days) / count) + self.rnd.randint(0, 2))]
                caption = captions[i % len(captions)]
                content = M.site_photo(number, project.label, caption, d, seed=number)
                taken = at(d, self.rnd.randint(8, 16), self.rnd.randint(0, 59))
                self.sim = taken + timedelta(minutes=20)
                res = self.api.req(
                    "POST",
                    f"projects/{project.id}/photos",
                    who,
                    data={
                        "file": (io.BytesIO(content), f"IMG_{20260900 + number}.jpg", "image/jpeg"),
                        "caption": caption,
                        "captured_at": taken.isoformat(),
                    },
                )
                self.stamp("project_photos", res["id"], self.sim)
                self.counts["photos"] += 1

        docs = {
            "vitry": [
                ("Plan RDC et étage.pdf", "plan"),
                ("Devis signé Garnier.pdf", "devis"),
                ("Attestation assurance décennale 2026.pdf", "assurance"),
                ("Planning travaux.pdf", "planning"),
            ],
            "saintmaur": [
                ("Arrêté permis de construire.pdf", "permis"),
                ("Plan extension.pdf", "plan"),
                ("Étude de sol G2.pdf", "sol"),
            ],
            "vincennes": [
                ("Plan appartement.pdf", "plan"),
                ("PV réunion de chantier 12-11.pdf", "pv"),
                ("Extrait règlement de copropriété.pdf", "copro"),
            ],
            "montreuil": [("Plan local commercial.pdf", "plan"), ("Notice accessibilité ERP.pdf", "erp")],
        }
        for key, items in docs.items():
            project = self.projects[key]
            who = self.manager_of(key)
            for idx, (filename, kind) in enumerate(items):
                if kind == "plan":
                    rooms = C.CHIFFRAGE_ROOMS_FR if project.spec["manager"] == "manager_fr" else C.CHIFFRAGE_ROOMS_VI
                    content = M.plan_pdf(f"{filename[:-4]} — {project.label}", rooms[:6])
                else:
                    content = M.simple_pdf(
                        filename[:-4],
                        f"{project.label} — {C.COMPANY_A['legal_name']}",
                        [
                            f"Chantier : {project.spec['address']}.",
                            f"Client : {project.spec['client'][0]}.",
                            "Document de démonstration généré pour les tests de l'application.",
                        ],
                    )
                d = project.start + timedelta(days=idx * 9)
                self.sim = at(min(d, C.DATA_END), 19, 10 + idx)
                res = self.api.req(
                    "POST",
                    f"projects/{project.id}/documents",
                    who,
                    data={"file": (io.BytesIO(content), filename, "application/pdf")},
                )
                self.stamp("project_documents", res["id"], self.sim)
                self.counts["documents"] += 1

        analyses = [
            (
                "vitry",
                "Phân tích chi phí tháng 11 – Nhà 5 Vitry",
                "Chi phí vật tư tăng 12 % so với tháng 10 do mua gạch và faïence.",
                [("Vật tư", "18 420 €"), ("Nhân công", "31 870 €"), ("Dịch vụ (benne, location)", "1 980 €")],
            ),
            (
                "creteil",
                "Bilan chantier Créteil",
                "Chantier terminé le 6/11, marge finale 18 %.",
                [("Budget", "34 500 €"), ("Dépensé", "28 260 €"), ("Marge", "6 240 €")],
            ),
        ]
        for key, title, summary, rows in analyses:
            project = self.projects[key]
            self.sim = at(date(2026, 12, 1) if key == "vitry" else date(2026, 11, 12), 21)
            res = self.api.req(
                "POST",
                f"projects/{project.id}/analyses",
                "owner",
                data={
                    "file": (
                        io.BytesIO(M.analysis_html(title, project.label, rows, summary)),
                        "analyse.html",
                        "text/html",
                    ),
                    "title": title,
                    "summary": summary,
                },
            )
            self.stamp("project_analyses", res["id"], self.sim)
            self.counts["analyses"] += 1

    # -- 11. library and inventory ------------------------------------------------------------------

    def seed_library(self) -> None:
        cid = self.companies["A"]
        for imp_index, imp in enumerate(C.LIBRARY_IMPORTS):
            records = []
            for idx, (ref, name, price, category, size) in enumerate(imp["records"]):
                for purchase in range(self.rnd.randint(1, 3)):
                    d = date(2026, 9, 3) + timedelta(days=self.rnd.randint(0, 85))
                    rec: dict[str, Any] = {
                        "supplier_reference": ref,
                        "product_name": name,
                        "quantity": str(self.rnd.randint(1, 40)),
                        "unit_price": str(price),
                        "purchased_at": at(d, 11).isoformat(),
                        "source_document_ref": f"{imp['supplier_slug'].upper()}-{d.strftime('%Y%m%d')}-{idx}{purchase}",
                        "source_document_type": "ticket" if purchase % 2 == 0 else "commande",
                        "line_index": idx,
                        "category": category,
                    }
                    if size:
                        rec["size"] = size
                    records.append(rec)
            self.sim = at(date(2026, 11, 28), 21, imp_index)
            self.api.post(
                "bibliotheque/import",
                "owner",
                {
                    "company_id": cid,
                    "supplier_name": imp["supplier_name"],
                    "supplier_slug": imp["supplier_slug"],
                    "supplier_website_url": imp["supplier_website_url"],
                    "records": records,
                },
            )
            self.counts["library purchases"] += len(records)
        # One product added by hand.
        self.api.post(
            "bibliotheque/products",
            "manager",
            {
                "company_id": cid,
                "name": "Cheville à frapper 6x40 (boîte 100)",
                "supplier_name": "Würth",
                "category": "quincaillerie",
                "size": "6x40",
            },
        )

    def seed_inventory(self) -> None:
        cid = self.companies["A"]
        self.sim = at(date(2026, 9, 2), 20)
        warehouses = []
        for name, address in C.WAREHOUSES_A:
            res = self.api.post("inventory/warehouses", "owner", {"company_id": cid, "name": name, "address": address})
            warehouses.append(res["id"])
        for name, category, condition, qty, ref, where, desc in C.INVENTORY_A:
            body: dict[str, Any] = {
                "company_id": cid,
                "name": name,
                "category": category,
                "condition": condition,
                "quantity": qty,
            }
            if isinstance(where, int):
                body["location_type"] = "warehouse"
                body["warehouse_id"] = warehouses[where]
            else:
                body["location_type"] = "site"
                body["project_id"] = self.pid(where)
            if ref:
                body["reference"] = ref
            if desc:
                body["description"] = desc
            self.api.post("inventory/items", "manager" if category in ("power_tool", "hand_tool") else "owner", body)
            self.counts["inventory items"] += 1

    # -- 12. chat ---------------------------------------------------------------------------------------

    def seed_chat(self) -> None:
        start = at(date(2026, 11, 16), 7, 30)
        end = at(date(2026, 12, 8), 7, 50)
        channels = [("company", self.companies["A"], C.COMPANY_CHAT)] + [
            ("project", self.pid(key), msgs) for key, msgs in C.PROJECT_CHATS.items()
        ]
        self.chat_messages: list[tuple[str, str, datetime]] = []  # (channel key, message id, time)
        photo_done = False
        for kind, channel_id, messages in channels:
            channel = f"{kind}:{channel_id}"
            span = (end - start).total_seconds()
            times = sorted(start + timedelta(seconds=self.rnd.uniform(0, span)) for _ in messages)
            # Working-hours clock: nudge night times into the evening.
            times = [t if 5 <= (t + _PARIS_OFFSET).hour <= 21 else t.replace(hour=18) for t in times]
            times.sort()
            for (who, body, lang), when in zip(messages, times):
                self.sim = when
                res = self.api.post(f"chat/channels/{channel}/messages", who, {"body": body, "lang": lang})
                msg_id = res["id"] if "id" in res else res["message"]["id"]
                self.chat_messages.append((channel, msg_id, when))
                self.counts["chat messages"] += 1
                if not photo_done and kind == "project" and "lát" in body:
                    photo = M.site_photo(
                        99, self.projects["vitry"].label, "Phòng khách đang lát gạch", date(2026, 12, 3), 99
                    )
                    self.sim = when + timedelta(minutes=2)
                    res = self.api.req(
                        "POST",
                        f"chat/channels/{channel}/messages",
                        who,
                        data={"file": (io.BytesIO(photo), "lat-gach.jpg", "image/jpeg"), "lang": lang},
                    )
                    msg_id = res["id"] if "id" in res else res["message"]["id"]
                    self.chat_messages.append((channel, msg_id, self.sim))
                    self.counts["chat messages"] += 1
                    photo_done = True
        # Reactions from other members.
        members = {"company": ["owner", "admin2", "manager", "manager_fr", "member"]}
        for channel, msg_id, when in self.chat_messages:
            if self.rnd.random() < 0.28:
                kind, cid = channel.split(":", 1)
                if kind == "company":
                    pool = members["company"]
                else:
                    key = next(k for k, p in self.projects.items() if p.id == cid)
                    pool = sorted(self._project_users(key))
                reactor = self.rnd.choice(pool)
                self.sim = when + timedelta(minutes=self.rnd.randint(2, 90))
                try:
                    self.api.put(f"chat/messages/{msg_id}/reaction", reactor, {"emoji": self.rnd.choice(C.REACTIONS)})
                    self.counts["chat reactions"] += 1
                except SeedError:
                    pass  # own message or not a member: skip
        # Everyone has read their channels; the owner still has a few unread messages.
        own = {self.companies["A"], self.companies["B"], *[p.id for p in self.projects.values()]}
        for persona in self.users:
            listing = self.api.get("chat/channels", persona)
            items = listing if isinstance(listing, list) else listing.get("channels", listing.get("items", []))
            for ch in items:
                key = ch.get("channel_key") or ch.get("key")
                if key and key.startswith(("company:", "project:")) and key.split(":", 1)[1] in own:
                    self.api.post(f"chat/channels/{key}/read", persona)

    # -- 12b. cases the review rounds look for ------------------------------------------------------------
    # Added last and drawing nothing from the random streams, so every record above stays exactly
    # as it was (same values, same invoice numbers); a reseed only adds these rows.

    def seed_review_cases(self) -> None:
        self._same_day_photos()
        self._overpaid_month()

    def _same_day_photos(self) -> None:
        number = self.counts["photos"]
        for key, who, day, shots in C.SAME_DAY_PHOTOS:
            project = self.projects[key]
            # Uploaded together at the end of the round.
            last_hour, last_minute, _caption = shots[-1]
            uploaded = at(day, last_hour, last_minute) + timedelta(minutes=10)
            for hour, minute, caption in shots:
                number += 1
                taken = at(day, hour, minute)
                self.sim = uploaded
                res = self.api.req(
                    "POST",
                    f"projects/{project.id}/photos",
                    who,
                    data={
                        "file": (
                            io.BytesIO(M.site_photo(number, project.label, caption, day, seed=number)),
                            f"IMG_{20260900 + number}.jpg",
                            "image/jpeg",
                        ),
                        "caption": caption,
                        "captured_at": taken.isoformat(),
                    },
                )
                self.stamp("project_photos", res["id"], uploaded)
                self.counts["photos"] += 1

    def _overpaid_month(self) -> None:
        case = C.OVERPAID_MONTH_A
        project = self.projects[case.site]
        worker_id = self.workers[("A", case.worker)].rows[case.site]

        def month_figures(year: int, month: int) -> tuple[float, float]:
            first, last = month_bounds(year, month)
            summary = self.api.get(
                f"projects/{project.id}/labor-summary",
                "owner",
                query={"from": first.isoformat(), "to": last.isoformat()},
            )
            earned = sum(
                money(r.get("total_cost", 0))
                for r in summary.get("rows", summary.get("workers", []))
                if r["worker_id"] == worker_id
            )
            listing = self.api.get(
                f"projects/{project.id}/invoices",
                "owner",
                query={"type": "labor", "worker_id": worker_id, "service_month": f"{year}-{month:02d}"},
            )
            paid = sum(money(i["total_amount"]) for i in listing["invoices"])
            return money(earned), money(paid)

        year, month = case.month
        earned, paid = month_figures(year, month)
        u_year, u_month = case.unpaid_month
        u_earned, u_paid = month_figures(u_year, u_month)
        # The case only means something if the month is exactly settled and the next one is owed
        # more than the advance (so netting the two would show a smaller, still positive, debt).
        if not (earned > 0 and paid == earned and u_paid == 0 and u_earned > case.advance):
            raise SeedError(
                f"overpaid-month case: {case.worker} on {project.label} no longer has "
                f"{month:02d}/{year} settled (earned {earned}, paid {paid}) next to an unpaid "
                f"{u_month:02d}/{u_year} (earned {u_earned}, paid {u_paid}); pick another worker in "
                "C.OVERPAID_MONTH_A"
            )
        self._labor_invoice_at(
            project,
            "admin2",
            worker_id,
            case.worker,
            case.advance,
            case.description,
            (year, month),
            at(case.advance_day, 17, 40),
            self.methods[("A", "cash")],
        )
        notes = (
            ((year, month), case.note.format(advance=case.advance, salary=paid)),
            ((u_year, u_month), case.unpaid_note),
        )
        for (y, m), note in notes:
            self.sim = at(date(y, m, 1) + timedelta(days=calendar.monthrange(y, m)[1] + 5), 20)
            self.api.put(
                f"projects/{project.id}/labor-payment-notes",
                "admin2",
                {"month": f"{y}-{m:02d}", "worker_id": worker_id, "note": note},
            )
            self.counts["labor payment notes"] += 1
        _, after = month_figures(year, month)
        if money(after - earned) != money(case.advance):
            raise SeedError(f"overpaid-month case: {month:02d}/{year} paid {after}, expected {earned} + advance")

    def _labor_invoice_at(
        self,
        project: Project,
        who: str,
        worker_id: str,
        name: str,
        amount: float,
        description: str,
        service_month: tuple[int, int],
        when: datetime,
        method: str,
    ) -> None:
        """A wage payment at a fixed time (no draw from the shared random stream)."""
        self.sim = when
        year, month = service_month
        body = {
            "type": "labor",
            "issue_date": (when + _PARIS_OFFSET).date().isoformat(),
            "recipient_name": name,
            "items": [{"description": description, "quantity": 1, "unit_price": money(amount)}],
            "service_month": f"{year}-{month:02d}-01",
            "worker_id": worker_id,
            "payment_method_id": method,
        }
        res = self.api.post(f"projects/{project.id}/invoices", who, body)
        self.stamp("invoices", res["id"], self.sim)
        self.counts["wage payments"] += 1

    # -- 13. timestamps and bell ------------------------------------------------------------------------

    def finalize_timestamps(self) -> None:
        from sqlalchemy import text

        s = self.db.session
        A, B = UUID(self.companies["A"]), UUID(self.companies["B"])
        companies = [A, B]
        projects = [UUID(p.id) for p in self.projects.values()]
        users = [UUID(u) for u in self.users.values()]

        def run(sql: str, **params):
            s.execute(text(sql), params)

        # Accounts and companies.
        created = {
            "owner": at(date(2026, 8, 24), 9),
            "admin2": at(date(2026, 8, 24), 10, 5),
            "manager": at(date(2026, 8, 25), 8, 10),
            "manager_fr": at(date(2026, 8, 27), 18, 5),
            "member": at(date(2026, 8, 28), 7, 5),
        }
        for key, when in created.items():
            run("UPDATE users SET created_at=:t, updated_at=:t WHERE id=:id", t=naive(when), id=UUID(self.users[key]))
            run("UPDATE persons SET created_at=:t, updated_at=:t WHERE user_id=:id", t=when, id=UUID(self.users[key]))
            run(
                "UPDATE user_company_access SET attached_at=:t WHERE user_id=:id AND company_id=:c",
                t=when,
                id=UUID(self.users[key]),
                c=A,
            )
        run("UPDATE user_company_access SET attached_at=:t WHERE company_id=:c", t=at(date(2026, 9, 28), 20, 10), c=B)
        run("UPDATE companies SET created_at=:t, updated_at=:t WHERE id=:c", t=at(date(2026, 8, 24), 9, 5), c=A)
        run("UPDATE companies SET created_at=:t, updated_at=:t WHERE id=:c", t=at(date(2026, 9, 28), 20, 10), c=B)
        run(
            "UPDATE payment_methods SET created_at=c.created_at, updated_at=c.created_at FROM companies c "
            "WHERE c.id = payment_methods.company_id AND c.id = ANY(:cs)",
            cs=companies,
        )
        run(
            "UPDATE labor_roles SET created_at=(c.created_at AT TIME ZONE 'UTC'), updated_at=(c.created_at AT TIME ZONE 'UTC') "
            "FROM companies c WHERE c.id = labor_roles.company_id AND c.id = ANY(:cs)",
            cs=companies,
        )
        # Projects, assignments.
        for row in self.stamps.pop("projects", []):
            run(
                "UPDATE projects SET created_at=:t, updated_at=:t WHERE id=:id",
                t=naive(row["created"]),
                id=UUID(row["id"]),
            )
        run(
            "UPDATE user_projects SET assigned_at = p.created_at + interval '1 day' FROM projects p "
            "WHERE p.id = user_projects.project_id AND p.id = ANY(:ps)",
            ps=projects,
        )
        # People and their rows.
        for w in self.workers.values():
            hired = C.HIRED_LATE_A.get(w.name) if w.company == "A" else None
            when = at(hired or (date(2026, 8, 26) if w.company == "A" else date(2026, 10, 8)), 20)
            ids = [UUID(i) for i in w.rows.values()]
            run("UPDATE workers SET created_at=:t, updated_at=:t WHERE id = ANY(:ids)", t=naive(when), ids=ids)
            if w.person_id and not (w.company == "A" and w.name == C.PERSONAS["member"][0]):
                run("UPDATE persons SET created_at=:t, updated_at=:t WHERE id=:id", t=when, id=UUID(w.person_id))
            if w.person_id:
                run(
                    "UPDATE company_persons SET created_at=:t WHERE person_id=:id AND company_id = ANY(:cs)",
                    t=when,
                    id=UUID(w.person_id),
                    cs=companies,
                )
        run(
            "UPDATE worker_rate_changes SET created_at = effective_date - interval '2 days' + time '18:00' "
            "WHERE worker_id IN (SELECT id FROM workers WHERE project_id = ANY(:ps))",
            ps=projects,
        )
        # Attendance: logged in the evening of the day.
        run(
            "UPDATE labor_entries SET created_at = date + time '17:00' + (abs(hashtext(id::text)) % 150) * interval '1 minute' "
            "WHERE worker_id IN (SELECT id FROM workers WHERE project_id = ANY(:ps))",
            ps=projects,
        )
        run(
            "UPDATE labor_entries SET validated_at = (date + time '19:30')::timestamp AT TIME ZONE 'UTC' "
            "WHERE validated_at IS NOT NULL AND worker_id IN (SELECT id FROM workers WHERE project_id = ANY(:ps))",
            ps=projects,
        )
        for row in self.stamps.pop("labor_entries_change", []):
            run("UPDATE labor_entries SET change_requested_at=:t WHERE id=:id", t=row["created"], id=UUID(row["id"]))
        self.stamps.pop("labor_entries", None)
        self.stamps.pop("labor_entries_validated", None)
        run(
            "UPDATE labor_day_descriptions SET created_at = date + time '18:40', updated_at = date + time '18:40' "
            "WHERE project_id = ANY(:ps)",
            ps=projects,
        )
        for row in self.stamps.pop("labor_activities", []):
            run(
                "UPDATE labor_activities SET created_at=:t, updated_at=:t WHERE id=:id",
                t=naive(row["created"]),
                id=UUID(row["id"]),
            )
        run(
            "UPDATE labor_payment_notes SET created_at = month + interval '1 month 5 days' + time '20:00', "
            "updated_at = month + interval '1 month 5 days' + time '20:00' WHERE project_id = ANY(:ps)",
            ps=projects,
        )
        # Money.
        run(
            "UPDATE invoices SET created_at = issue_date + time '18:00' + (abs(hashtext(id::text)) % 120) * interval '1 minute', "
            "updated_at = issue_date + time '18:00' + (abs(hashtext(id::text)) % 120) * interval '1 minute' "
            "WHERE project_id = ANY(:ps)",
            ps=projects,
        )
        run(
            "UPDATE invoice_attachments SET uploaded_at = i.created_at + interval '3 minutes' FROM invoices i "
            "WHERE i.id = invoice_attachments.invoice_id AND i.project_id = ANY(:ps)",
            ps=projects,
        )
        for table in ("billing_documents", "billing_document_templates"):
            for row in self.stamps.pop(table, []):
                run(
                    f"UPDATE {table} SET created_at=:c, updated_at=:u WHERE id=:id",
                    c=row["created"],
                    u=row["updated"],
                    id=UUID(row["id"]),
                )
        # Chiffrage: prepared a couple of days after each site was created; purchases ~12 days later.
        for table in ("chiffrage_rooms", "chiffrage_stores", "chiffrage_postes", "chiffrage_units"):
            cols = "created_at = (p.created_at + interval '2 days') AT TIME ZONE 'UTC'"
            if table != "chiffrage_units":
                cols += ", updated_at = (p.created_at + interval '2 days') AT TIME ZONE 'UTC'"
            run(
                f"UPDATE {table} SET {cols} FROM projects p WHERE p.id = {table}.project_id AND p.id = ANY(:ps)",
                ps=projects,
            )
        run(
            "UPDATE chiffrage_articles SET created_at = po.created_at + (chiffrage_articles.position * interval '1 minute'), "
            "updated_at = po.created_at + (chiffrage_articles.position * interval '1 minute') "
            "FROM chiffrage_postes po WHERE po.id = chiffrage_articles.poste_id AND po.project_id = ANY(:ps)",
            ps=projects,
        )
        run(
            "UPDATE chiffrage_quotes SET created_at = a.created_at, updated_at = a.created_at "
            "FROM chiffrage_articles a JOIN chiffrage_postes po ON po.id = a.poste_id "
            "WHERE a.id = chiffrage_quotes.article_id AND po.project_id = ANY(:ps)",
            ps=projects,
        )
        run(
            "UPDATE chiffrage_articles SET purchased_at = chiffrage_articles.created_at + interval '12 days', "
            "updated_at = chiffrage_articles.created_at + interval '12 days' "
            "FROM chiffrage_postes po WHERE po.id = chiffrage_articles.poste_id AND chiffrage_articles.purchased_at IS NOT NULL "
            "AND po.project_id = ANY(:ps)",
            ps=projects,
        )
        # Planning, notes, files.
        for row in self.stamps.pop("tasks", []):
            run(
                "UPDATE tasks SET created_at=:c, updated_at=:u WHERE id=:id",
                c=naive(row["created"]),
                u=naive(row["updated"]),
                id=UUID(row["id"]),
            )
        for table in ("notes", "project_documents", "project_analyses", "project_photos"):
            cols = "created_at=:c" + (", updated_at=:u" if table in ("notes", "project_analyses") else "")
            for row in self.stamps.pop(table, []):
                run(f"UPDATE {table} SET {cols} WHERE id=:id", c=row["created"], u=row["updated"], id=UUID(row["id"]))
        self.stamps.pop("invoices", None)
        # Library and inventory.
        run(
            "UPDATE bibliotheque_purchases SET created_at = purchased_at WHERE product_id IN "
            "(SELECT id FROM bibliotheque_products WHERE company_id = ANY(:cs))",
            cs=companies,
        )
        run(
            "UPDATE bibliotheque_products SET created_at = COALESCE(first_purchased_at, :t), updated_at = COALESCE(last_purchased_at, :t) "
            "WHERE company_id = ANY(:cs)",
            cs=companies,
            t=at(date(2026, 11, 28), 21),
        )
        run(
            "UPDATE bibliotheque_suppliers SET created_at = :t WHERE company_id = ANY(:cs)",
            cs=companies,
            t=at(date(2026, 9, 3), 21),
        )
        run(
            "UPDATE inventory_warehouses SET created_at=:t, updated_at=:t WHERE company_id = ANY(:cs)",
            cs=companies,
            t=at(date(2026, 9, 2), 20),
        )
        run(
            "UPDATE inventory_items SET created_at=:t, updated_at=:t WHERE company_id = ANY(:cs)",
            cs=companies,
            t=at(date(2026, 9, 2), 20, 30),
        )
        # Chat: each message at its simulated time; reactions shortly after.
        for _channel, msg_id, when in getattr(self, "chat_messages", []):
            run("UPDATE chat_messages SET created_at=:t WHERE id=:id", t=when, id=UUID(msg_id))
        run(
            "UPDATE chat_message_reactions SET created_at = m.created_at + interval '7 minutes' FROM chat_messages m "
            "WHERE m.id = chat_message_reactions.message_id AND m.channel_id = ANY(:ch)",
            ch=companies + projects,
        )
        # Read markers: all read, except the owner's last messages in two channels.
        run(
            "UPDATE chat_channel_reads SET last_read_at = :t WHERE user_id = ANY(:us) AND channel_id = ANY(:ch)",
            t=at(date(2026, 12, 8), 7, 55),
            us=users,
            ch=companies + projects,
        )
        owner = UUID(self.users["owner"])
        for channel_id, unread in ((A, 3), (UUID(self.pid("vitry")), 2)):
            times = sorted(t for ch, _m, t in getattr(self, "chat_messages", []) if ch.endswith(str(channel_id)))
            if len(times) > unread:
                run(
                    "UPDATE chat_channel_reads SET last_read_at=:t WHERE user_id=:u AND channel_id=:c",
                    t=times[-unread - 1] + timedelta(seconds=30),
                    u=owner,
                    c=channel_id,
                )
        # Bell: events older than three days have been read.
        run(
            "UPDATE notification_events SET read_at = created_at + interval '2 hours' "
            "WHERE user_id = ANY(:us) AND created_at < :cut",
            us=users,
            cut=at(date(2026, 12, 5), 0),
        )
        s.commit()
        leftover = {k: len(v) for k, v in self.stamps.items() if v}
        if leftover:
            log.warning("unapplied stamps: %s", leftover)

    # -- run --------------------------------------------------------------------------------------------

    def run(self) -> None:
        self.billing_refs: dict[str, str] = {}
        steps = [
            ("companies & personas", self.seed_companies),
            ("payment methods & labor roles", self.seed_payment_methods_and_roles),
            ("projects", self.seed_projects),
            ("workers", self.seed_workers),
            ("rate changes", self.seed_rate_changes),
            ("attendance", self.seed_attendance),
            ("self-logged attendance", self.seed_self_attendance),
            ("departures", self.seed_departures),
            ("wages", self.seed_wages),
            ("expenses", self.seed_expenses),
            ("labor calendar activities", self.seed_activities),
            ("devis & factures", self.seed_billing),
            ("chiffrage", self.seed_chiffrage),
            ("planning", self.seed_tasks),
            ("notes", self.seed_notes),
            ("photos, documents, analyses", self.seed_files),
            ("library", self.seed_library),
            ("inventory", self.seed_inventory),
            ("chat", self.seed_chat),
            ("same-day photos, overpaid month", self.seed_review_cases),
            ("timestamps & bell", self.finalize_timestamps),
        ]
        for label, step in steps:
            t0 = time.monotonic()
            calls = self.api.calls
            step()
            print(f"  ✓ {label:<32} {self.api.calls - calls:5d} API calls  {time.monotonic() - t0:6.1f}s", flush=True)


# ---------------------------------------------------------------------------
# Row counts for the report
# ---------------------------------------------------------------------------

_COUNT_SQL = {
    "companies": "SELECT count(*) FROM companies WHERE id = ANY(:cs)",
    "users (personas)": "SELECT count(*) FROM users WHERE phone = ANY(:phones)",
    "user_company_access": "SELECT count(*) FROM user_company_access WHERE company_id = ANY(:cs)",
    "projects": "SELECT count(*) FROM projects WHERE company_id = ANY(:cs)",
    "user_projects": "SELECT count(*) FROM user_projects WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "persons": "SELECT count(DISTINCT person_id) FROM company_persons WHERE company_id = ANY(:cs)",
    "company_persons": "SELECT count(*) FROM company_persons WHERE company_id = ANY(:cs)",
    "labor_roles": "SELECT count(*) FROM labor_roles WHERE company_id = ANY(:cs)",
    "workers (rows, all sites)": "SELECT count(*) FROM workers WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "worker_rate_changes": "SELECT count(*) FROM worker_rate_changes WHERE worker_id IN (SELECT id FROM workers WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs)))",
    "labor_entries": "SELECT count(*) FROM labor_entries WHERE worker_id IN (SELECT id FROM workers WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs)))",
    "labor_entries pending": "SELECT count(*) FROM labor_entries WHERE status='pending' AND worker_id IN (SELECT id FROM workers WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs)))",
    "labor_day_descriptions": "SELECT count(*) FROM labor_day_descriptions WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "labor_activities": "SELECT count(*) FROM labor_activities WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "labor_payment_notes": "SELECT count(*) FROM labor_payment_notes WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "invoices (Chi phí)": "SELECT count(*) FROM invoices WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "invoice_attachments": "SELECT count(*) FROM invoice_attachments WHERE invoice_id IN (SELECT id FROM invoices WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs)))",
    "payment_methods": "SELECT count(*) FROM payment_methods WHERE company_id = ANY(:cs)",
    "billing_documents": "SELECT count(*) FROM billing_documents WHERE company_id = ANY(:cs)",
    "billing_document_templates": "SELECT count(*) FROM billing_document_templates WHERE company_id = ANY(:cs)",
    "chiffrage_postes": "SELECT count(*) FROM chiffrage_postes WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "chiffrage_articles": "SELECT count(*) FROM chiffrage_articles WHERE poste_id IN (SELECT id FROM chiffrage_postes WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs)))",
    "chiffrage_quotes": "SELECT count(*) FROM chiffrage_quotes WHERE article_id IN (SELECT a.id FROM chiffrage_articles a JOIN chiffrage_postes po ON po.id = a.poste_id WHERE po.project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs)))",
    "tasks": "SELECT count(*) FROM tasks WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "notes": "SELECT count(*) FROM notes WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "project_photos": "SELECT count(*) FROM project_photos WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "project_documents": "SELECT count(*) FROM project_documents WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "project_analyses": "SELECT count(*) FROM project_analyses WHERE project_id IN (SELECT id FROM projects WHERE company_id = ANY(:cs))",
    "bibliotheque_products": "SELECT count(*) FROM bibliotheque_products WHERE company_id = ANY(:cs)",
    "bibliotheque_purchases": "SELECT count(*) FROM bibliotheque_purchases WHERE product_id IN (SELECT id FROM bibliotheque_products WHERE company_id = ANY(:cs))",
    "inventory_items": "SELECT count(*) FROM inventory_items WHERE company_id = ANY(:cs)",
    "chat_messages": "SELECT count(*) FROM chat_messages WHERE channel_id = ANY(:ch)",
    "chat_message_reactions": "SELECT count(*) FROM chat_message_reactions WHERE message_id IN (SELECT id FROM chat_messages WHERE channel_id = ANY(:ch))",
    "notification_events (personas)": "SELECT count(*) FROM notification_events WHERE user_id IN (SELECT id FROM users WHERE phone = ANY(:phones))",
    "notification_events unread (owner)": "SELECT count(*) FROM notification_events WHERE read_at IS NULL AND user_id IN (SELECT id FROM users WHERE phone = :owner)",
}


def row_counts(session) -> dict[str, int]:
    from sqlalchemy import text

    companies = [
        r[0]
        for r in session.execute(
            text("SELECT id FROM companies WHERE legal_name = ANY(:n)"), {"n": list(C.OWN_COMPANY_NAMES)}
        )
    ]
    projects = [
        r[0] for r in session.execute(text("SELECT id FROM projects WHERE company_id = ANY(:cs)"), {"cs": companies})
    ]
    params = {
        "cs": companies,
        "ch": companies + projects,
        "phones": [p for _n, p, _r in C.PERSONAS.values()],
        "owner": C.PERSONAS["owner"][1],
    }
    return {label: session.execute(text(sql), params).scalar() or 0 for label, sql in _COUNT_SQL.items()}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--reset", action="store_true", help="delete only this seed's data (persona accounts kept), then reseed"
    )
    parser.add_argument(
        "--purge", action="store_true", help="delete only this seed's data, persona accounts included, and stop"
    )
    parser.add_argument("--seed", type=int, default=2026, help="random seed (default 2026)")
    parser.add_argument("--allow-remote-db", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    _guard_environment(args.allow_remote_db)
    # Local secrets are short on purpose; the JWT library warns on every token.
    warnings.filterwarnings("ignore", message=".*HMAC key.*")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    # The API logs every notification push attempt; keep the seed output readable.
    for noisy in ("app", "werkzeug", "botocore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.ERROR)

    from app import create_app, db
    from scripts.seed_realistic_purge import ResetRefused, purge, resolve_scope

    app = create_app(_seed_config())
    with app.app_context():
        from wiring import get_container

        if args.reset or args.purge:
            # --reset keeps the five persona accounts (sessions saved by testers stay valid);
            # --purge removes them too.
            try:
                counts = purge(db.session, storage=get_container().attachment_storage, keep_accounts=not args.purge)
            except ResetRefused as exc:
                print(f"RESET REFUSED: {exc}", file=sys.stderr)
                return 1
            print("Deleted the realistic seed's previous data:" if counts else "Nothing to delete.")
            for table, n in sorted(counts.items()):
                print(f"  {table:<34} {n}")
            if args.purge:
                return 0
            print("Kept the persona accounts (saved sign-in sessions stay valid).")
        elif not resolve_scope(db.session).empty:
            print("The realistic QA companies or personas already exist. Use --reset to rebuild them.", file=sys.stderr)
            return 1

        print("Seeding the realistic QA dataset (Xây Dựng Minh An + Rénovation Lumière)...", flush=True)
        t0 = time.monotonic()
        seeder = Seeder(app, seed=args.seed)
        seeder.run()
        print(f"Done in {time.monotonic() - t0:.0f}s, {seeder.api.calls} API calls.")
        print("\nRow counts (seed companies only):")
        for label, n in row_counts(db.session).items():
            print(f"  {label:<38} {n}")
        print("\nPersonas (login code 424242):")
        for key, (name, phone, role) in C.PERSONAS.items():
            print(f"  {key:<10} {name:<18} {phone}  {role}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
