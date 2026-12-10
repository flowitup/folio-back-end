"""Project repository port."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import List, Optional, Protocol, Tuple
from uuid import UUID

from app.domain.entities.project import Project


@dataclass(frozen=True, slots=True)
class ProjectSpent:
    """Spend rollup for a single project, split by who funded it.

    Labor is accrued from attendance entries and settled by labor-type invoices. The
    invoices record *who paid*, not extra cost, so they never add to ``total`` — counting
    both would bill the same work twice. Whatever accrued but has not been settled is
    ``labor_unpaid``: owed to workers, not yet spent by anyone.

    ``labor_unpaid`` reconciles per worker and per month — the sum over (worker, month) of
    ``max(0, accrued − paid)`` — so paying one worker ahead never cancels another's due, a
    month paid too much never cancels another month (each month's wages stand alone), and
    a labor invoice carrying no ``worker_id`` or no ``service_month`` settles no month. It
    is therefore not ``labor_accrued − labor_paid``.

    ``invoiced`` is the ledger figure: every non-``released_funds`` invoice, credit notes
    included (they carry negative lines). Unlike ``total`` it contains no accrual, so it
    equals what the invoice list adds up to on screen.

    Invariant, asserted by test::

        by_credits + personal + unassigned + labor_unpaid == total

    ``personal`` is the personal purse only: expenses paid with a method flagged
    ``is_personal_payment`` and not reimbursed by the company — the Expense page's rule.
    ``unassigned`` is spend in no purse (no method, or a method flagged neither company
    nor personal); it used to be folded into ``personal``.

    ``personal_by_type`` breaks the personal share down by invoice type
    (``materials_services`` | ``others`` | ``refund`` | ``labor``); its values sum to
    ``personal``. ``unassigned_by_type`` does the same for ``unassigned``.
    """

    total: Decimal
    invoiced: Decimal
    by_credits: Decimal
    personal: Decimal
    labor_accrued: Decimal
    labor_paid: Decimal
    labor_unpaid: Decimal
    personal_by_type: dict[str, Decimal]
    unassigned: Decimal = Decimal("0")
    unassigned_by_type: dict[str, Decimal] = field(default_factory=dict)
    # ``labor_unpaid`` by service month ("YYYY-MM"), only the months still owed: the same
    # (worker, month) shortfalls, summed per month instead of over all months, so the
    # values add up to ``labor_unpaid`` exactly (S3-BE-11, the company overview).
    labor_unpaid_by_month: dict[str, Decimal] = field(default_factory=dict)
    # The same shortfalls kept per worker row: {worker id: {"YYYY-MM": amount still owed}},
    # only the months still owed, so for every month the workers' amounts add up to
    # ``labor_unpaid_by_month`` exactly (the company overview's workers still owed).
    labor_unpaid_by_worker: dict[UUID, dict[str, Decimal]] = field(default_factory=dict)


class ProjectSpentReaderPort(ABC):
    """Port for reading aggregated project spend (labor + non-released_funds invoices)."""

    @abstractmethod
    def sum_spent_by_projects(self, project_ids: list[UUID]) -> dict[UUID, ProjectSpent]:
        """Return {project_id: ProjectSpent} for each id.

        IDs with no labor entries or qualifying invoices map to zero on both figures.
        Refund invoices carry negative line items and naturally net down the totals.
        """
        ...


class IProjectRepository(ABC):
    """Port for project persistence operations."""

    @abstractmethod
    def create(self, project: Project, company_id: Optional[UUID] = None) -> Project:
        """Create a new project, optionally attaching it to a company.

        `company_id` is kept out of the `Project` domain entity (deliberately
        infrastructure-only, see `app.infrastructure.database.models.project`)
        so it is threaded through as a separate argument here.
        """
        ...

    @abstractmethod
    def find_by_id(self, project_id: UUID) -> Optional[Project]:
        """Find project by ID. Returns None if not found."""
        ...

    @abstractmethod
    def list_all(self) -> List[Project]:
        """List all projects (admin only)."""
        ...

    @abstractmethod
    def list_for_user_and_companies(self, user_id: UUID, company_ids: List[UUID]) -> List[Project]:
        """List projects visible to a non-platform-admin caller.

        A project is visible when the caller owns it, is a `user_projects`
        member of it, OR it belongs to one of `company_ids` (the companies
        where the caller holds the "admin" company role — see
        `app.application.billing.ports.admin_company_ids`). Replaces the old
        `project:create`-as-see-everything proxy: `company_ids` is the only
        source of "sees more than their own memberships" visibility now, and
        it is scoped to the caller's own companies, never global.
        """
        ...

    @abstractmethod
    def update(self, project: Project) -> Project:
        """Update existing project."""
        ...

    @abstractmethod
    def delete(self, project_id: UUID) -> bool:
        """Delete project. Returns True if deleted."""
        ...

    @abstractmethod
    def get_project_users(self, project_id: UUID) -> List[Tuple[UUID, str]]:
        """Get users assigned to a project. Returns list of (id, email) tuples."""
        ...


class ProjectStorageKeyReaderPort(ABC):
    """Port listing the object-store keys a project's rows point at.

    Deleting a project removes those rows through FK cascades, which cannot reach the
    object store; the keys must be read before the delete or the files are orphaned.
    """

    @abstractmethod
    def storage_keys_for_project(self, project_id: UUID) -> List[str]:
        """Every key of the project's documents and photos (soft-deleted ones and photo
        thumbnails included), its invoices' attachments, its analyses and its chiffrage
        article images."""
        ...


class ObjectDeleterPort(Protocol):
    """The one storage operation project deletion needs (S3AttachmentStorage satisfies it)."""

    def delete(self, key: str) -> None: ...
