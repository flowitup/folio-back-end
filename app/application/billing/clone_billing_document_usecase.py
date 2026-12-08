"""CloneBillingDocumentUseCase — clone an existing billing document into a new draft.

Phase 05 tightening:
  - company_id must always resolve to a non-None value after the clone logic.
  - Legacy CompanyProfile fallback removed.
  - If no explicit company_id and source doc has none, raises MissingCompanyProfileError.
"""

from __future__ import annotations

from uuid import UUID

from app.application.billing._helpers import (
    _assert_billing_doc_access,
    _build_doc_from_inputs,
    _effective_prefix_from_company,
    _snapshot_issuer_from_company,
    _stamp_new_document,
)
from app.application.billing.dtos import BillingDocumentResponse, CloneBillingDocumentInput
from app.application.billing.ports import (
    BillingDocumentRepositoryPort,
    BillingNumberCounterRepositoryPort,
    CompanyRepositoryPort,
    ProjectReadPort,
    TransactionalSessionPort,
    UserCompanyAccessRepositoryPort,
    assert_company_admin,
    assert_project_link_access,
    project_in_company,
    assert_user_company_access,
)
from app.domain.billing.enums import BillingDocumentKind
from app.domain.billing.exceptions import BillingDocumentNotFoundError, MissingCompanyProfileError
from app.domain.billing.numbering import next_document_number
from app.domain.time import business_today


class CloneBillingDocumentUseCase:
    """Clone an existing billing document into a new draft.

    Clone semantics (per spec):
      - Copies: items, recipient_*, notes, terms, signature_block_text.
      - Resets: id (new UUID), document_number (new atomic number), status=draft,
                issue_date=today, validity_until / payment_due_date recomputed.
      - Issuer snapshot taken from CURRENT company.
      - source_devis_id is NOT copied (plain clone, not a convert).
      - kind: use override_kind if supplied, else same kind as source.
      - company_id: use inp.company_id if supplied, else source doc's company_id.
      - If resolved company_id is None, raises MissingCompanyProfileError.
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
        inp: CloneBillingDocumentInput,
        db_session: TransactionalSessionPort,
    ) -> BillingDocumentResponse:
        # 1. Load and authorise source document
        source = self._doc_repo.find_by_id(inp.source_id)
        if source is None:
            raise BillingDocumentNotFoundError(inp.source_id)
        _assert_billing_doc_access(source, inp.user_id, self._access_repo)

        # 2. Resolve effective company_id: prefer explicit override, then source doc's
        effective_company_id: UUID | None = inp.company_id if inp.company_id is not None else source.company_id

        # 3. company_id must always be non-None after phase 05 tightening
        if effective_company_id is None:
            raise MissingCompanyProfileError(inp.user_id)

        # 4. Validate attachment and snapshot from Company entity
        company = assert_user_company_access(self._access_repo, self._company_repo, inp.user_id, effective_company_id)
        if company is None:
            raise MissingCompanyProfileError(inp.user_id)

        # Only company admins may create company billing documents.
        assert_company_admin(self._access_repo, inp.user_id, effective_company_id)

        issuer_snapshot = _snapshot_issuer_from_company(company)
        effective_prefix = _effective_prefix_from_company(company) or ""
        counter_key: UUID = effective_company_id

        # 5. Determine target kind
        target_kind = inp.override_kind if inp.override_kind is not None else source.kind

        # H1: Verify project:read access if source doc has a project_id
        assert_project_link_access(self._project_repo, source.project_id, inp.user_id, self._access_repo)

        # 6. Atomically generate new document number
        today = business_today()  # the Paris day, not UTC's: it dates and numbers the copy
        sequence = self._counter_repo.next_value(counter_key, target_kind, today.year)
        document_number = next_document_number(
            prefix_override=effective_prefix,
            kind=target_kind,
            year=today.year,
            sequence=sequence,
        )

        # 7. Build new doc — dates reset, issuer from current company.
        # H2: When changing kind, zero out incompatible fields to avoid DB CHECK constraint.
        source_payment_terms = source.payment_terms
        signature_block_text = source.signature_block_text
        if target_kind == BillingDocumentKind.DEVIS and source.kind != BillingDocumentKind.DEVIS:
            source_payment_terms = None
        if target_kind == BillingDocumentKind.FACTURE and source.kind == BillingDocumentKind.DEVIS:
            # A facture needs payment terms (a mandatory mention): take the
            # company's default, as create and convert do. The devis 'Bon pour
            # accord / signature du client' block has no place on a facture.
            source_payment_terms = source_payment_terms or company.default_payment_terms
            signature_block_text = None

        doc = _build_doc_from_inputs(
            user_id=inp.user_id,
            company_id=effective_company_id,
            kind=target_kind,
            document_number=document_number,
            issuer_snapshot=issuer_snapshot,
            recipient_name=source.recipient_name,
            items=source.items,
            issue_date=today,
            # A copy issued by another company does not keep the source's project: a
            # document stays on its own company's projects.
            project_id=(
                source.project_id
                if project_in_company(self._project_repo, source.project_id, effective_company_id)
                else None
            ),
            recipient_address=source.recipient_address,
            recipient_email=source.recipient_email,
            recipient_siret=source.recipient_siret,
            notes=source.notes,
            terms=source.terms,
            signature_block_text=signature_block_text,
            payment_terms=source_payment_terms,
            source_devis_id=None,  # plain clone — no audit trail link
        )

        # The copy takes the company's lines and its site's "Objet" as they are today.
        doc = _stamp_new_document(doc, company, self._project_repo)
        saved = self._doc_repo.save(doc)
        db_session.commit()
        return BillingDocumentResponse.from_entity(saved)
