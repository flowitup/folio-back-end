"""ListProjectBillingDocumentsUseCase — list billing docs linked to a project.

Access to the list is gated by project:read (owner, member, or admin of the project's
company). Billing data itself stays with the people who may open each document: a
company admin (or platform ops) sees every document linked to the project, anyone
else only the documents they own — the same rule as opening one document.
"""

from __future__ import annotations

from datetime import date
from typing import Callable, Optional
from uuid import UUID

from app.application.billing._helpers import _assert_billing_doc_access
from app.application.billing.dtos import ProjectBillingDocumentList, ProjectBillingDocumentSummary
from app.application.billing.ports import (
    BillingDocumentRepositoryPort,
    ProjectReadPort,
    UserCompanyAccessRepositoryPort,
    assert_project_read_access,
)
from app.domain.billing.exceptions import ForbiddenBillingDocumentError
from app.domain.companies.roles import CompanyRole
from app.domain.time import business_today
from app.domain.billing.receivables import document_steps, not_yet_invoiced_parts


class ListProjectBillingDocumentsUseCase:
    """Return all billing documents linked to a project.

    Raises ForbiddenProjectAccessError if the caller is not a project member/owner or an admin
    of the project's company.
    Raises ValueError if the project does not exist.
    """

    def __init__(
        self,
        doc_repo: BillingDocumentRepositoryPort,
        project_repo: ProjectReadPort,
        access_repo: Optional[UserCompanyAccessRepositoryPort] = None,
        today: Callable[[], date] = business_today,
    ) -> None:
        self._doc_repo = doc_repo
        self._project_repo = project_repo
        self._access_repo = access_repo
        self._today = today

    def execute(
        self,
        project_id: UUID,
        user_id: UUID,
        is_platform_ops: bool = False,
    ) -> list[ProjectBillingDocumentSummary]:
        return self.execute_list(project_id, user_id, is_platform_ops).documents

    def execute_list(
        self,
        project_id: UUID,
        user_id: UUID,
        is_platform_ops: bool = False,
    ) -> ProjectBillingDocumentList:
        """The list, plus Q3 ("Chưa lập hóa đơn" with its two parts) for a company admin.

        Q3 is read over every document of the project, and only for an administrator of the
        project's company or platform ops (who see every document anyway): anyone else gets
        no client-invoice figure (po §4 "Who").
        """
        assert_project_read_access(self._project_repo, project_id, user_id, self._access_repo)
        all_docs = self._doc_repo.list_by_project(project_id)
        docs = all_docs if is_platform_ops else [d for d in all_docs if self._can_open(d, user_id)]
        shows_receivables = is_platform_ops or self._is_company_admin(project_id, user_id)
        today = self._today()
        return ProjectBillingDocumentList(
            documents=[ProjectBillingDocumentSummary.from_entity(d, today) for d in docs],
            shows_receivables=shows_receivables,
            not_yet_invoiced=not_yet_invoiced_parts(all_docs) if shows_receivables else None,
            summary=document_steps(all_docs, today) if shows_receivables else None,
            as_of=today if shows_receivables else None,
        )

    def _is_company_admin(self, project_id: UUID, user_id: UUID) -> bool:
        if self._access_repo is None or self._project_repo is None:
            return False
        project = self._project_repo.find_by_id(project_id)
        company_id = getattr(project, "company_id", None) if project is not None else None
        if company_id is None:
            return False
        access = self._access_repo.find(user_id, company_id)
        return access is not None and access.role == CompanyRole.ADMIN.value

    def _can_open(self, doc, user_id: UUID) -> bool:
        try:
            _assert_billing_doc_access(doc, user_id, self._access_repo)
        except ForbiddenBillingDocumentError:
            return False
        return True
