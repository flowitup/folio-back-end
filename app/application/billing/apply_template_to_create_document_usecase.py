"""ApplyTemplateToCreateDocumentUseCase — create a document pre-filled from a template.

If company_id is None the document is issued by the template's company (templates are
company-wide); only a legacy template with no company falls back to the caller's primary
company. With neither, raises MissingCompanyProfileError.
"""

from __future__ import annotations

from uuid import UUID

from app.application.billing._helpers import (
    _assert_billing_template_access,
    _build_doc_from_inputs,
    _effective_prefix_from_company,
    _snapshot_issuer_from_company,
    _stamp_new_document,
)
from app.application.billing.dtos import ApplyTemplateInput, BillingDocumentResponse
from app.application.billing.ports import (
    BillingDocumentRepositoryPort,
    BillingNumberCounterRepositoryPort,
    BillingTemplateRepositoryPort,
    CompanyRepositoryPort,
    ProjectReadPort,
    TransactionalSessionPort,
    UserCompanyAccessRepositoryPort,
    assert_company_admin,
    assert_project_in_company,
    assert_project_link_access,
    assert_user_company_access,
)
from app.domain.billing.exceptions import (
    BillingTemplateNotFoundError,
    MissingCompanyProfileError,
)
from app.domain.billing.numbering import next_document_number
from app.domain.time import business_today


class ApplyTemplateToCreateDocumentUseCase:
    """Create a new billing document pre-filled from a template.

    The template supplies: kind, items, notes, terms.
    The caller supplies: recipient_*, project_id, issue_date.
    The current company supplies: issuer snapshot + payment_terms default.

    Validation:
      - Template must exist; its author or a company admin of its company may use it.
      - If company_id is None, the template's company issues the document (a legacy
        template with no company: the caller's primary company).
      - A company_id other than the template's company is refused (ValueError).
      - If user has no attached companies, raises MissingCompanyProfileError (409).
      - User must be attached to the resolved company.
    """

    def __init__(
        self,
        doc_repo: BillingDocumentRepositoryPort,
        template_repo: BillingTemplateRepositoryPort,
        counter_repo: BillingNumberCounterRepositoryPort,
        project_repo: ProjectReadPort,
        company_repo: CompanyRepositoryPort,
        access_repo: UserCompanyAccessRepositoryPort,
    ) -> None:
        self._doc_repo = doc_repo
        self._template_repo = template_repo
        self._counter_repo = counter_repo
        self._project_repo = project_repo
        self._company_repo = company_repo
        self._access_repo = access_repo

    def execute(
        self,
        inp: ApplyTemplateInput,
        db_session: TransactionalSessionPort,
    ) -> BillingDocumentResponse:
        # 1. Verify project:read access if project_id supplied (H1 — auth boundary)
        assert_project_link_access(self._project_repo, inp.project_id, inp.user_id, self._access_repo)

        # 2. Load and authorise template
        template = self._template_repo.find_by_id(inp.template_id)
        if template is None:
            raise BillingTemplateNotFoundError(inp.template_id)
        _assert_billing_template_access(template, inp.user_id, self._access_repo)

        # 3. Resolve company_id: the requested issuer, else the template's own company,
        # else (legacy template with no company) the caller's primary company.
        template_company_id = getattr(template, "company_id", None)
        if inp.company_id is not None and template_company_id is not None and inp.company_id != template_company_id:
            raise ValueError("The template belongs to another company than the requested issuer")
        company_id = inp.company_id or template_company_id
        if company_id is None:
            # Find the primary access row for this user
            accesses = self._access_repo.list_for_user(inp.user_id)
            primary = next((a for a in accesses if a.is_primary), None)
            if primary is None:
                raise MissingCompanyProfileError(inp.user_id)
            company_id = primary.company_id

        company = assert_user_company_access(self._access_repo, self._company_repo, inp.user_id, company_id)
        if company is None:
            raise MissingCompanyProfileError(inp.user_id)

        # Only company admins may create company billing documents.
        assert_company_admin(self._access_repo, inp.user_id, company_id)
        assert_project_in_company(self._project_repo, inp.project_id, company_id)

        issuer_snapshot = _snapshot_issuer_from_company(company)
        effective_prefix = _effective_prefix_from_company(company) or ""
        counter_key: UUID = company_id  # resolved above (may differ from inp.company_id if primary fallback)
        default_payment_terms = company.default_payment_terms

        # 4. Validate recipient name
        recipient_name = inp.recipient_name.strip() if inp.recipient_name else ""
        if not recipient_name:
            raise ValueError("Recipient name is required")

        # Same rule as a create: a document needs a line. Checked before the counter so a
        # template with no lines does not use up a document number.
        if not template.items:
            raise ValueError("At least one line item is required")

        # 5. Resolve issue_date and atomically generate document number
        # Today on the business (Paris) calendar: in the hour or two after midnight the
        # UTC day is still the day before, and on 1 January the year before.
        issue_date = inp.issue_date if inp.issue_date is not None else business_today()
        sequence = self._counter_repo.next_value(counter_key, template.kind, issue_date.year)
        document_number = next_document_number(
            prefix_override=effective_prefix,
            kind=template.kind,
            year=issue_date.year,
            sequence=sequence,
        )

        # 6. Resolve payment_terms from company default (facture only)
        payment_terms = None
        if template.kind.value == "facture":
            payment_terms = default_payment_terms

        # 7. Build document — items and notes/terms copied from template
        doc = _build_doc_from_inputs(
            user_id=inp.user_id,
            company_id=company_id,  # resolved company_id (primary fallback applied)
            kind=template.kind,
            document_number=document_number,
            issuer_snapshot=issuer_snapshot,
            recipient_name=recipient_name,
            items=template.items,
            issue_date=issue_date,
            project_id=inp.project_id,
            recipient_address=inp.recipient_address,
            recipient_email=inp.recipient_email,
            recipient_siret=inp.recipient_siret,
            notes=template.notes,
            terms=template.terms,
            payment_terms=payment_terms,
        )

        doc = _stamp_new_document(doc, company, self._project_repo)
        saved = self._doc_repo.save(doc)
        db_session.commit()
        return BillingDocumentResponse.from_entity(saved)
