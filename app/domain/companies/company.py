"""Company domain entity for the companies bounded context.

Immutable dataclass representing a shared legal entity managed by admins.
Users attach to companies via invite tokens; billing documents reference
companies at create time via an issuer snapshot (not a live FK read).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Company:
    """Immutable company entity.

    All fields map 1-to-1 to the ``companies`` DB table columns.
    Sensitive fields (siret, tva_number, iban, bic) are masked for
    non-admin callers via ``mask_company`` in masking.py — this entity
    always stores the raw values; masking is applied at the read boundary.
    """

    # --- identity ---
    id: UUID
    legal_name: str

    # --- contact / address ---
    address: str

    # --- legal / financial identifiers (sensitive) ---
    siret: Optional[str]
    tva_number: Optional[str]
    iban: Optional[str]
    bic: Optional[str]

    # --- branding ---
    logo_url: Optional[str]

    # --- billing defaults (moved from company_profile) ---
    default_payment_terms: Optional[str]
    prefix_override: Optional[str]

    # --- audit ---
    created_by: UUID
    created_at: datetime
    updated_at: datetime

    # --- onboarding: short reusable code that attaches whoever types it as a member ---
    join_code: Optional[str] = None

    # --- ISO 3166-1 alpha-2 region used to resolve a national-format phone
    # (e.g. "06 12 34 56 78") to E.164 for this company's persons/company_persons
    # rows (Phase 2 onboarding). Ops-settable; defaults to France. ---
    default_phone_region: str = "FR"

    # --- sections hidden from the navigation of every member (see sections.HIDEABLE_SECTIONS) ---
    hidden_sections: tuple[str, ...] = ()

    # --- legal lines printed on NEW quotes and invoices (S3-BE-3; registry and rules in
    # app.domain.billing.legal_mentions). {} = none filled. ---
    legal_mentions: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # Mutation helper
    # ------------------------------------------------------------------

    def with_updates(self, **kwargs: object) -> "Company":
        """Return a new Company with the given fields replaced.

        All other fields are carried over unchanged (frozen dataclass semantics).
        """
        return dataclasses.replace(self, **kwargs)

    # ------------------------------------------------------------------
    # Equality + hashing by identity
    # ------------------------------------------------------------------

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Company):
            return NotImplemented
        return self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)
