"""CreateBillingDocumentUseCase — create a new billing document from scratch.

Phase 05 tightening:
  - company_id is now REQUIRED in CreateBillingDocumentInput.
  - Legacy CompanyProfile / company_profile_routes retired in C2 cleanup.
"""

from __future__ import annotations

from app.application.billing._helpers import (
    _build_doc_from_inputs,
    _effective_prefix_from_company,
    _items_from_inputs,
    _snapshot_issuer_from_company,
    _stamp_new_document,
)
from app.application.billing.dtos import BillingDocumentResponse, CreateBillingDocumentInput
from app.application.billing.ports import (
    BillingDocumentRepositoryPort,
    BillingNumberCounterRepositoryPort,
    CompanyRepositoryPort,
    ProjectReadPort,
    TransactionalSessionPort,
    UserCompanyAccessRepositoryPort,
    assert_company_admin,
    assert_project_in_company,
    assert_project_link_access,
    assert_user_company_access,
)
from app.domain.billing.dates import validate_document_dates, validate_kind_fields
from app.domain.billing.exceptions import MissingCompanyProfileError
from app.domain.billing.numbering import next_document_number
from app.domain.time import business_today


class CreateBillingDocumentUseCase:
    """Create a new billing document.

    Pre-conditions:
      - company_id is required; user must be attached to that company.
      - At least one line item required.
      - Number generated atomically via counter repo (SELECT FOR UPDATE).

    The entire operation runs inside the caller-supplied db_session transaction.
    """

    def __init__(
        self,
        doc_repo: BillingDocumentRepositoryPort,
        counter_repo: BillingNumberCounterRepositoryPort,
        project_repo: ProjectReadPort,
        company_repo: CompanyRepositoryPort,
        access_repo: UserCompanyAccessRepositoryPort,
    ) -> None:
        self._doc_repo = doc_repo
        self._counter_repo = counter_repo
        self._project_repo = project_repo
        self._company_repo = company_repo
        self._access_repo = access_repo

    def execute(
        self,
        inp: CreateBillingDocumentInput,
        db_session: TransactionalSessionPort,
    ) -> BillingDocumentResponse:
        # 1. Verify project:read access if project_id supplied (H1 — auth boundary)
        assert_project_link_access(self._project_repo, inp.project_id, inp.user_id, self._access_repo)

        # 2. company_id is required — validate attachment and snapshot from Company entity
        if inp.company_id is None:
            raise MissingCompanyProfileError(inp.user_id)

        company = assert_user_company_access(self._access_repo, self._company_repo, inp.user_id, inp.company_id)
        if company is None:
            # repos not wired (unlikely in prod) — surface as missing-profile error
            raise MissingCompanyProfileError(inp.user_id)

        # Only company admins may create/manage the company's billing.
        assert_company_admin(self._access_repo, inp.user_id, inp.company_id)
        assert_project_in_company(self._project_repo, inp.project_id, inp.company_id)

        issuer_snapshot = _snapshot_issuer_from_company(company)
        effective_prefix = _effective_prefix_from_company(company) or ""
        counter_key = inp.company_id
        default_payment_terms = company.default_payment_terms

        validate_kind_fields(inp.kind, inp.validity_until, inp.payment_due_date, inp.payment_terms)

        # 3. Validate + convert items
        if not inp.items:
            raise ValueError("At least one line item is required")
        items = _items_from_inputs(inp.items)

        # 4. Validate recipient name
        recipient_name = inp.recipient_name.strip() if inp.recipient_name else ""
        if not recipient_name:
            raise ValueError("Recipient name is required")

        # 5. Atomically generate document number
        # Default to today on the business (Paris) calendar, not UTC's: it also picks the number's year.
        issue_date = inp.issue_date if inp.issue_date is not None else business_today()
        validate_document_dates(issue_date, inp.validity_until, inp.payment_due_date)
        year = issue_date.year
        sequence = self._counter_repo.next_value(counter_key, inp.kind, year)
        document_number = next_document_number(
            prefix_override=effective_prefix,
            kind=inp.kind,
            year=year,
            sequence=sequence,
        )

        # 6. Resolve payment_terms: use input value or fall back to company default
        payment_terms = inp.payment_terms
        if payment_terms is None and inp.kind.value == "facture":
            payment_terms = default_payment_terms

        # 7. Build and persist document
        doc = _build_doc_from_inputs(
            user_id=inp.user_id,
            company_id=inp.company_id,
            kind=inp.kind,
            document_number=document_number,
            issuer_snapshot=issuer_snapshot,
            recipient_name=recipient_name,
            items=items,
            issue_date=inp.issue_date,
            project_id=inp.project_id,
            recipient_address=inp.recipient_address,
            recipient_email=inp.recipient_email,
            recipient_siret=inp.recipient_siret,
            notes=inp.notes,
            terms=inp.terms,
            signature_block_text=inp.signature_block_text,
            validity_until=inp.validity_until,
            payment_due_date=inp.payment_due_date,
            payment_terms=payment_terms,
        )

        doc = _stamp_new_document(doc, company, self._project_repo)
        saved = self._doc_repo.save(doc)
        db_session.commit()
        return BillingDocumentResponse.from_entity(saved)
