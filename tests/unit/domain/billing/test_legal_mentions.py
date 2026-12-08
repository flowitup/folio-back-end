"""S3-BE-3: the registry of legal lines (app.domain.billing.legal_mentions) and the "Objet" copy."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.domain.billing.document_wording import objet_from_site
from app.domain.billing.enums import BillingDocumentKind
from app.domain.billing.legal_mentions import (
    EXTRA_LINES_KEY,
    LEGAL_MENTIONS,
    PRINTED_LINES_KEY,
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
    copy = snapshot_legal_mentions(company, FACTURE)
    values = {k: v for k, v in copy.items() if k != PRINTED_LINES_KEY}
    assert values == company and copy is not company and copy["extra_lines"] is not company["extra_lines"]
    assert snapshot_legal_mentions(None, DEVIS) == {"lines": []} == snapshot_legal_mentions({}, FACTURE)


# ---------------------------------------------------------------------------
# H8 (PO ruling of 15:47Z on Q8; SM wave 6): the label is kept with the value at creation
# ---------------------------------------------------------------------------


def _changed(**changes: dict) -> tuple:
    """The registry with some entries changed, e.g. _changed(escompte={"label": "Escompte"})."""
    return tuple(replace(m, **changes[m.key]) if m.key in changes else m for m in LEGAL_MENTIONS)


def test_the_copy_stores_each_line_with_its_label_for_the_documents_kind_in_print_order():
    company = {
        "escompte": "néant",
        "forme_juridique_capital": "SARL au capital de 10 000 €",
        "gestion_dechets": "déchetterie agréée",
        "extra_lines": [{"text": "Membre d'une AGA", "prints_on": "facture"}],
    }
    assert snapshot_legal_mentions(company, FACTURE)[PRINTED_LINES_KEY] == [
        {"key": "forme_juridique_capital", "label": "", "value": "SARL au capital de 10 000 €"},
        {"key": "escompte", "label": "Escompte pour paiement anticipé", "value": "néant"},
        {"key": "extra_lines", "label": "", "value": "Membre d'une AGA"},
    ]
    assert snapshot_legal_mentions(company, DEVIS)[PRINTED_LINES_KEY] == [
        {"key": "forme_juridique_capital", "label": "", "value": "SARL au capital de 10 000 €"},
        {"key": "gestion_dechets", "label": "Gestion des déchets", "value": "déchetterie agréée"},
    ]


def test_a_later_registry_change_never_reaches_a_copy_already_made(monkeypatch):
    from app.domain.billing import legal_mentions as registry

    copy = snapshot_legal_mentions({"penalites_retard": "taux légal × 3", "escompte": "néant"}, FACTURE)
    before = printed_lines(copy, FACTURE)
    assert before == ["Pénalités de retard : taux légal × 3", "Escompte pour paiement anticipé : néant"]

    # The label of row 9 changes, and row 11 moves to the devis only: the copy prints as on its first day.
    monkeypatch.setattr(
        registry,
        "LEGAL_MENTIONS",
        _changed(
            penalites_retard={"label": "Taux des pénalités de retard"},
            escompte={"label": "Escompte", "prints_on": "devis"},
        ),
    )
    assert registry.printed_lines(copy, FACTURE) == before
    # A copy made after the change takes the new registry.
    again = registry.snapshot_legal_mentions({"penalites_retard": "taux légal × 3", "escompte": "néant"}, FACTURE)
    assert registry.printed_lines(again, FACTURE) == ["Taux des pénalités de retard : taux légal × 3"]


def test_a_copy_without_stored_lines_reads_todays_registry(monkeypatch):
    """A copy made between S3-BE-3 and H8 holds the values only: it prints with the registry's labels."""
    from app.domain.billing import legal_mentions as registry

    old_copy = {"penalites_retard": "taux légal × 3"}
    assert printed_lines(old_copy, FACTURE) == ["Pénalités de retard : taux légal × 3"]
    monkeypatch.setattr(registry, "LEGAL_MENTIONS", _changed(penalites_retard={"label": "Taux de pénalités"}))
    assert registry.printed_lines(old_copy, FACTURE) == ["Taux de pénalités : taux légal × 3"]


def test_stored_lines_print_value_alone_when_the_label_is_empty_and_skip_blank_values():
    copy = {
        PRINTED_LINES_KEY: [
            {"key": "mention_tva", "label": "", "value": "TVA non applicable, art. 293 B du CGI"},
            {"key": "escompte", "label": "Escompte pour paiement anticipé", "value": "  "},
            {"key": "rc_pro", "label": "Assurance RC professionnelle", "value": " Assureur, RC-1 "},
            "not a line",
        ]
    }
    assert printed_lines(copy, DEVIS) == [
        "TVA non applicable, art. 293 B du CGI",
        "Assurance RC professionnelle : Assureur, RC-1",
    ]


def test_the_stored_lines_key_is_not_a_registry_key_and_a_company_cannot_send_it():
    keys = {m.key for m in LEGAL_MENTIONS}
    assert PRINTED_LINES_KEY not in keys and EXTRA_LINES_KEY not in keys
    with pytest.raises(InvalidLegalMentionsError, match="unknown key lines"):
        normalize_legal_mentions({PRINTED_LINES_KEY: []})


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
