"""S3-BE-3: the registry of legal lines (app.domain.billing.legal_mentions) and the "Objet" copy."""

from __future__ import annotations

import pytest

from app.domain.billing.document_wording import objet_from_site
from app.domain.billing.enums import BillingDocumentKind
from app.domain.billing.legal_mentions import (
    LEGAL_MENTIONS,
    InvalidLegalMentionsError,
    normalize_legal_mentions,
    printed_lines,
    replaces_late_payment_note,
    snapshot_legal_mentions,
)

DEVIS = BillingDocumentKind.DEVIS
FACTURE = BillingDocumentKind.FACTURE


def test_the_registry_follows_po_md_rows_1_to_17_without_siret():
    keys = [m.key for m in LEGAL_MENTIONS]
    assert len(keys) == len(set(keys)) == 16
    assert keys[0] == "forme_juridique_capital" and keys[-1] == "option_tva_debits"
    where = {m.key: m.prints_on for m in LEGAL_MENTIONS}
    assert where["penalites_retard"] == where["indemnite_recouvrement"] == where["escompte"] == "facture"
    assert where["devis_gratuit_ou_payant"] == where["gestion_dechets"] == "devis"
    assert where["decennale_assureur"] == "both"


def test_normalize_keeps_filled_values_in_registry_order_and_drops_blank_ones():
    got = normalize_legal_mentions(
        {
            "escompte": " néant ",
            "immatriculation": "",
            "forme_juridique_capital": "SAS",
            "extra_lines": [{"text": " a "}, {"text": "  ", "prints_on": "devis"}],
        }
    )
    assert list(got) == ["forme_juridique_capital", "escompte", "extra_lines"]
    assert got["escompte"] == "néant"
    assert got["extra_lines"] == [{"text": "a", "prints_on": "both"}]
    assert normalize_legal_mentions(None) == {} == normalize_legal_mentions({"extra_lines": []})


@pytest.mark.parametrize(
    "value",
    [
        ["not", "an", "object"],
        {"siret": "123"},
        {"escompte": "x" * 301},
        {"escompte": 3},
        {"extra_lines": [{"text": "a"}] * 6},
        {"extra_lines": [{"text": "a", "prints_on": "both", "label": "x"}]},
        {"extra_lines": [{"text": "a", "prints_on": "invoice"}]},
    ],
)
def test_normalize_refuses_and_says_why(value):
    with pytest.raises(InvalidLegalMentionsError):
        normalize_legal_mentions(value)


def test_a_value_of_exactly_300_characters_is_kept_whole():
    assert normalize_legal_mentions({"escompte": "é" * 300})["escompte"] == "é" * 300


def test_printed_lines_per_kind_with_labels_and_free_lines():
    mentions = {
        "forme_juridique_capital": "SARL au capital de 10 000 €",
        "decennale_assureur": "Assureur",
        "penalites_retard": "3 × taux légal",
        "gestion_dechets": "Tri sur place",
        "extra_lines": [
            {"text": "Sur devis", "prints_on": "devis"},
            {"text": "Sur facture", "prints_on": "facture"},
            {"text": "Partout", "prints_on": "both"},
        ],
    }
    assert printed_lines(mentions, DEVIS) == [
        "SARL au capital de 10 000 €",
        "Assurance décennale : Assureur",
        "Gestion des déchets : Tri sur place",
        "Sur devis",
        "Partout",
    ]
    assert printed_lines(mentions, FACTURE) == [
        "SARL au capital de 10 000 €",
        "Assurance décennale : Assureur",
        "Pénalités de retard : 3 × taux légal",
        "Sur facture",
        "Partout",
    ]
    assert printed_lines(None, FACTURE) == [] == printed_lines({}, DEVIS)


def test_only_the_row_10_line_replaces_the_built_in_note_on_factures_only():
    """PO ruling Q6 (15:34Z): the built-in note is the 40 € indemnity, row 10's subject; row 9 is the rate."""
    assert not replaces_late_payment_note({"penalites_retard": "x"}, FACTURE)
    assert replaces_late_payment_note({"indemnite_recouvrement": "40 €"}, FACTURE)
    assert replaces_late_payment_note({"penalites_retard": "x", "indemnite_recouvrement": "40 €"}, FACTURE)
    assert not replaces_late_payment_note({"indemnite_recouvrement": "   "}, FACTURE)
    assert not replaces_late_payment_note({"indemnite_recouvrement": "40 €"}, DEVIS)
    assert not replaces_late_payment_note({"escompte": "néant"}, FACTURE)
    assert not replaces_late_payment_note({}, FACTURE) and not replaces_late_payment_note(None, FACTURE)


def test_the_snapshot_is_a_fresh_dict_never_none():
    company = {"escompte": "néant", "extra_lines": [{"text": "a", "prints_on": "both"}]}
    copy = snapshot_legal_mentions(company)
    assert copy == company and copy is not company and copy["extra_lines"] is not company["extra_lines"]
    assert snapshot_legal_mentions(None) == {} and snapshot_legal_mentions({}) == {}


@pytest.mark.parametrize(
    ("name", "address", "expected"),
    [
        ("Chantier Vitry", "12 rue de la Paix\n94400 Vitry-sur-Seine", "12 rue de la Paix, 94400 Vitry-sur-Seine"),
        ("Chantier Vitry", "  \n ", "Chantier Vitry"),
        ("Chantier Vitry", None, "Chantier Vitry"),
        ("  ", None, None),
        (None, None, None),
    ],
)
def test_objet_is_the_site_address_on_one_line_else_its_name(name, address, expected):
    assert objet_from_site(name, address) == expected
