"""S3-BE-3: what NEW documents print, measured against the pinned baseline of 3179a87.

The four baseline documents, given the copies a document takes since S3-BE-3:
- with every legal field empty, the PDF text differs from the baseline by the "Objet" line
  only (it becomes the site's address), and the XLSX by the "Objet/Opération" rows only;
- with lines filled, they print in the registry's order, on the kinds they belong to, and the
  company's own late-payment line replaces the built-in note on the facture.
The documents of the baseline itself (both copies None) are checked, unchanged, by
test_billing_document_render_baseline.py.
"""

from __future__ import annotations

import json

import pytest

from app.domain.billing.document_wording import LATE_PAYMENT_NOTE
from tests.unit.infrastructure.test_billing_document_render_baseline import (
    FIXTURE,
    _clean,
    cases,
    pdf_lines,
    xlsx_cells,
)

SITE_ADDRESS = "14 avenue Jean Jaurès, 94400 Vitry-sur-Seine"
BUILT_IN_NOTE = _clean(LATE_PAYMENT_NOTE)  # as the cells are read: non-breaking spaces made plain
OLD_OBJET = "Objet : Rénovation appartement Vitry — 14 avenue Jean Jaurès, 94400 Vitry-sur-Seine"


@pytest.fixture(scope="module")
def baseline() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _as_new(case: dict, mentions: dict) -> dict:
    """The same document, created since S3-BE-3: it carries its own copies."""
    objet = SITE_ADDRESS if case["project"] is not None else None
    doc = case["doc"].with_updates(issuer_legal_mentions=mentions, objet_text=objet)
    return {**case, "doc": doc}


@pytest.mark.parametrize("name", sorted(cases()))
def test_with_every_field_empty_the_pdf_differs_only_by_objet(name, baseline):
    old = baseline[name]["pdf"]
    new = pdf_lines(_as_new(cases()[name], {}))
    assert len(new) == len(old)
    diff = [(a, b) for a, b in zip(old, new) if a != b]
    if cases()[name]["project"] is None:
        assert diff == []  # no site: no Objet line, as today
    else:
        assert diff == [(OLD_OBJET, f"Objet : {SITE_ADDRESS}")]


@pytest.mark.parametrize("name", sorted(cases()))
def test_with_every_field_empty_the_xlsx_differs_only_by_objet(name, baseline):
    old = baseline[name]["xlsx"]
    new = xlsx_cells(_as_new(cases()[name], {}))
    changed = {k for k in set(old) | set(new) if old.get(k) != new.get(k)}
    if cases()[name]["project"] is None:
        assert changed == set()
        return
    # "Objet/Opération" stays; under it, the address on one line replaces name + address.
    sheet = next(iter(old)).split("!")[0]
    objet_label = next(k for k, v in old.items() if v == "Objet/Opération")  # e.g. "Facture!B12"
    row = int(objet_label.split("!B")[1])
    assert changed == {f"{sheet}!C{row + 1}", f"{sheet}!C{row + 2}"}
    assert new[f"{sheet}!C{row + 1}"] == SITE_ADDRESS and f"{sheet}!C{row + 2}" not in new


def test_filled_lines_print_on_the_facture_and_replace_the_built_in_note():
    mentions = {
        "forme_juridique_capital": "SARL au capital de 10 000 €",
        "penalites_retard": "trois fois le taux d'intérêt légal",
        "indemnite_recouvrement": "40 € (art. L441-10 du Code de commerce)",
        "gestion_dechets": "Évacuation en déchetterie agréée",
        "extra_lines": [{"text": "Membre d'une association agréée", "prints_on": "both"}],
    }
    facture = _as_new(cases()["facture_on_site"], mentions)
    lines = pdf_lines(facture)
    tail = lines[lines.index("SARL au capital de 10 000 €") :]
    assert tail[:4] == [
        "SARL au capital de 10 000 €",
        "Pénalités de retard : trois fois le taux d'intérêt légal",
        "Indemnité forfaitaire pour frais de recouvrement : 40 € (art. L441-10 du Code de commerce)",
        "Membre d'une association agréée",
    ]
    assert not any(line.startswith("Indemnité forfaitaire de retard de paiement") for line in lines)
    assert not any("déchetterie" in line for line in lines)  # a devis-only line
    cells = set(xlsx_cells(facture).values())
    assert {"SARL au capital de 10 000 €", "Membre d'une association agréée"} <= cells
    assert BUILT_IN_NOTE not in cells


def test_filled_lines_print_on_the_devis_without_the_facture_ones():
    mentions = {"penalites_retard": "trois fois le taux légal", "gestion_dechets": "Évacuation en déchetterie"}
    devis = _as_new(cases()["devis_on_site"], mentions)
    lines = pdf_lines(devis)
    assert "Gestion des déchets : Évacuation en déchetterie" in lines
    assert not any("Pénalités" in line for line in lines)
    assert "Gestion des déchets : Évacuation en déchetterie" in set(xlsx_cells(devis).values())


def test_a_facture_with_the_rate_only_prints_it_and_keeps_the_built_in_note_once():
    """PO ruling Q6 (15:34Z): row 9 (the rate) does not replace the 40 € note; never twice."""
    facture = _as_new(cases()["facture_on_site"], {"penalites_retard": "trois fois le taux légal"})
    lines = pdf_lines(facture)
    assert "Pénalités de retard : trois fois le taux légal" in lines
    assert sum(line.startswith("Indemnité forfaitaire de retard de paiement : 40 €") for line in lines) == 1
    assert list(xlsx_cells(facture).values()).count(BUILT_IN_NOTE) == 1


def test_a_facture_without_its_own_late_payment_line_keeps_the_built_in_note():
    facture = _as_new(cases()["facture_on_site"], {"escompte": "néant"})
    lines = pdf_lines(facture)
    assert "Escompte pour paiement anticipé : néant" in lines
    assert any(line.startswith("Indemnité forfaitaire de retard de paiement : 40 €") for line in lines)
    assert BUILT_IN_NOTE in set(xlsx_cells(facture).values())
