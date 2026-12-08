"""Legal lines a company prints on its NEW quotes and invoices (S3-BE-3, C3, J3-012).

plan.md §4.3 and po.md §3: the accountant's list is not final, so the lines are data
(``companies.legal_mentions``, JSON), not columns. This registry names every known key:
the French label printed before the value ("" = the value prints alone), where it prints
(devis, facture or both), its maximum length, and its order (the order of po.md §3.2).
Besides the registry keys, ``extra_lines`` holds up to five free lines, each printed on
devis, facture or both, so a line the accountant adds never needs code.

A line prints only when its value is not blank: no label and no empty line otherwise.
A document copies the company's lines when it is created (``issuer_legal_mentions``) and
never again; a document created before this change has no copy and prints as before.

The copy also keeps each line as it prints on that document, label and value together
(``lines``, H8): a later change of the registry (a label, where a line prints, the order, a
key dropped) never changes a document already created. A copy without ``lines`` (made before
H8) reads the registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from app.domain.billing.enums import BillingDocumentKind

DEVIS = "devis"
FACTURE = "facture"
BOTH = "both"
PRINTS_ON = (DEVIS, FACTURE, BOTH)

MAX_LINE_LENGTH = 300
EXTRA_LINES_KEY = "extra_lines"
MAX_EXTRA_LINES = 5
# H8 (PO ruling of 15:47Z on Q8, po-check-wave5.md; po.md §3.4): in a document's copy, the lines
# as they print on it, each ``{key, label, value}`` in print order, written once at creation.
# Never a registry key, so a company can never send it (normalize refuses unknown keys).
PRINTED_LINES_KEY = "lines"


@dataclass(frozen=True)
class LegalMention:
    """One known legal line: its key, the French term of po.md §3.2 (``name``, for the form),
    the French label printed before the value (``label``; "" = the value prints alone),
    where it prints, and its maximum length."""

    key: str
    name: str
    label: str
    prints_on: str
    max_length: int = MAX_LINE_LENGTH


# po.md §3.2, rows 1 to 17 in order (row 3, SIRET and TVA, already exists in the issuer block;
# row 18 is extra_lines). The labels are French because the documents are French.
LEGAL_MENTIONS: tuple[LegalMention, ...] = (
    LegalMention("forme_juridique_capital", "Forme juridique et capital", "", BOTH),
    LegalMention("immatriculation", "Immatriculation (RCS, RNE ou Répertoire des métiers)", "", BOTH),
    LegalMention("decennale_assureur", "Assurance décennale : nom de l'assureur", "Assurance décennale", BOTH),
    LegalMention(
        "decennale_coordonnees",
        "Assurance décennale : coordonnées de l'assureur ou du garant",
        "Coordonnées de l'assureur ou du garant",
        BOTH,
    ),
    LegalMention(
        "decennale_couverture",
        "Assurance décennale : couverture géographique",
        "Couverture géographique de l'assurance décennale",
        BOTH,
    ),
    LegalMention(
        "decennale_contrat",
        "Assurance décennale : n° de contrat",
        "N° de contrat d'assurance décennale",
        BOTH,
    ),
    LegalMention("rc_pro", "Assurance RC professionnelle (assureur, n°)", "Assurance RC professionnelle", BOTH),
    LegalMention("penalites_retard", "Taux des pénalités de retard", "Pénalités de retard", FACTURE),
    LegalMention(
        "indemnite_recouvrement",
        "Indemnité forfaitaire de recouvrement",
        "Indemnité forfaitaire pour frais de recouvrement",
        FACTURE,
    ),
    LegalMention("escompte", "Escompte pour paiement anticipé", "Escompte pour paiement anticipé", FACTURE),
    LegalMention("mention_tva", "Mention de TVA particulière", "", BOTH),
    LegalMention("devis_gratuit_ou_payant", "Devis gratuit ou payant", "", DEVIS),
    LegalMention("mediateur", "Médiateur de la consommation", "Médiateur de la consommation", BOTH),
    LegalMention("gestion_dechets", "Gestion des déchets", "Gestion des déchets", DEVIS),
    LegalMention("categorie_operation", "Catégorie de l'opération", "Catégorie de l'opération", FACTURE),
    LegalMention("option_tva_debits", "Option TVA sur les débits", "", FACTURE),
)

_BY_KEY: dict[str, LegalMention] = {m.key: m for m in LEGAL_MENTIONS}

# The company's own late-payment lines (po.md §3.2 rows 9 and 10). On a NEW facture where
# either is filled, it replaces the built-in note (LATE_PAYMENT_NOTE), which never prints
# twice; old factures keep the built-in note (po.md §12, plan §4.3 ruling 2).
# The built-in note of a facture is the fixed 40 € recovery indemnity. Only the company's own line for
# that same mention (row 10) replaces it; row 9 is the late-payment rate, another mention (PO ruling Q6,
# 15:34Z, po-check-wave5.md: "only row 10 replaces the built-in note").
BUILT_IN_NOTE_KEY = "indemnite_recouvrement"


class InvalidLegalMentionsError(ValueError):
    """The legal lines sent for a company break the registry's rules (unknown key, too long, ...)."""


def _text(key: str, value: Any, max_length: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidLegalMentionsError(f"{key}: must be text")
    text = value.strip()
    if len(text) > max_length:
        # Said, never cut silently (po.md §3.3).
        raise InvalidLegalMentionsError(f"{key}: at most {max_length} characters ({len(text)} given)")
    return text


def _extra_lines(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise InvalidLegalMentionsError(f"{EXTRA_LINES_KEY}: must be a list")
    if len(value) > MAX_EXTRA_LINES:
        raise InvalidLegalMentionsError(f"{EXTRA_LINES_KEY}: at most {MAX_EXTRA_LINES} lines")
    lines: list[dict[str, str]] = []
    for i, line in enumerate(value):
        name = f"{EXTRA_LINES_KEY}[{i}]"
        if not isinstance(line, Mapping) or set(line) - {"text", "prints_on"}:
            raise InvalidLegalMentionsError(f"{name}: expected {{text, prints_on}}")
        prints_on = line.get("prints_on", BOTH)
        if prints_on not in PRINTS_ON:
            raise InvalidLegalMentionsError(f"{name}.prints_on: one of {', '.join(PRINTS_ON)}")
        text = _text(f"{name}.text", line.get("text"), MAX_LINE_LENGTH)
        if text:
            lines.append({"text": text, "prints_on": prints_on})
    return lines


def normalize_legal_mentions(value: Any) -> dict[str, Any]:
    """The stored form of a company's legal lines: registry keys with a filled value, then
    ``extra_lines`` when one is filled. Blank values are dropped (a blank line never prints).

    Raises InvalidLegalMentionsError for an unknown key, a value that is not text, a value
    longer than its maximum, more than five extra lines, or a wrong ``prints_on``.
    """
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise InvalidLegalMentionsError("legal_mentions: must be an object")
    unknown = sorted(set(value) - set(_BY_KEY) - {EXTRA_LINES_KEY})
    if unknown:
        raise InvalidLegalMentionsError(f"legal_mentions: unknown key {', '.join(unknown)}")
    result: dict[str, Any] = {}
    for mention in LEGAL_MENTIONS:
        text = _text(mention.key, value.get(mention.key), mention.max_length)
        if text:
            result[mention.key] = text
    extra = _extra_lines(value.get(EXTRA_LINES_KEY))
    if extra:
        result[EXTRA_LINES_KEY] = extra
    return result


def _prints_on(where: str, kind: BillingDocumentKind) -> bool:
    return where == BOTH or where == kind.value


def _registry_lines(mentions: Mapping[str, Any], kind: BillingDocumentKind) -> list[dict[str, str]]:
    """The lines *mentions* print on a document of *kind* under today's registry: its keys in
    registry order (with today's label), then the free lines; blank values never print."""
    lines: list[dict[str, str]] = []
    for mention in LEGAL_MENTIONS:
        value = mentions.get(mention.key)
        if not isinstance(value, str) or not value.strip() or not _prints_on(mention.prints_on, kind):
            continue
        lines.append({"key": mention.key, "label": mention.label, "value": value.strip()})
    for line in mentions.get(EXTRA_LINES_KEY) or ():
        text = line.get("text") if isinstance(line, Mapping) else None
        if isinstance(text, str) and text.strip() and _prints_on(line.get("prints_on", BOTH), kind):
            lines.append({"key": EXTRA_LINES_KEY, "label": "", "value": text.strip()})
    return lines


def snapshot_legal_mentions(company_mentions: Optional[Mapping[str, Any]], kind: BillingDocumentKind) -> dict[str, Any]:
    """The copy a new document of *kind* takes when it is created: a fresh dict, never None.

    The company's filled values, plus ``lines``: each line as it prints on this document, its
    French label stored with its value (H8). A document's kind never changes after creation.
    A copy with no line still marks the document as new (it prints the new "Objet" rule).
    """
    values = normalize_legal_mentions(dict(company_mentions or {}))
    return {**values, PRINTED_LINES_KEY: _registry_lines(values, kind)}


def printed_lines(mentions: Optional[Mapping[str, Any]], kind: BillingDocumentKind) -> list[str]:
    """The legal lines a document of *kind* prints: "<label> : <value>", or the value alone.

    A copy made since H8 prints its stored ``lines`` as they are (label, order and kind as on
    the day the document was created). A copy without them reads today's registry.
    """
    if not mentions:
        return []
    stored = mentions.get(PRINTED_LINES_KEY)
    lines = stored if isinstance(stored, list) else _registry_lines(mentions, kind)
    printed: list[str] = []
    for line in lines:
        value = line.get("value") if isinstance(line, Mapping) else None
        if not isinstance(value, str) or not value.strip():
            continue
        label = line.get("label")
        printed.append(f"{label} : {value.strip()}" if isinstance(label, str) and label else value.strip())
    return printed


def replaces_late_payment_note(mentions: Optional[Mapping[str, Any]], kind: BillingDocumentKind) -> bool:
    """True when a facture carries the company's own line for the 40 € recovery indemnity (row 10),
    which then replaces the built-in note. Row 9 (the rate) alone does not: the note stays."""
    if kind != BillingDocumentKind.FACTURE or not mentions:
        return False
    value = mentions.get(BUILT_IN_NOTE_KEY)
    return isinstance(value, str) and bool(value.strip())


def legal_mentions_schema() -> dict[str, Any]:
    """What GET /companies/<id> sends as ``legal_mentions_schema``, so a form is drawn from the registry."""
    return {
        "fields": [
            {
                "key": m.key,
                "name": m.name,
                "label": m.label,
                "prints_on": m.prints_on,
                "max_length": m.max_length,
                "order": i,
            }
            for i, m in enumerate(LEGAL_MENTIONS, start=1)
        ],
        "extra_lines": {
            "key": EXTRA_LINES_KEY,
            "max_lines": MAX_EXTRA_LINES,
            "max_length": MAX_LINE_LENGTH,
            "prints_on": list(PRINTS_ON),
        },
    }
