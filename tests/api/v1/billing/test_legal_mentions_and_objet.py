"""S3-BE-3 (plan.md §4.3, po.md §3, owner card 3 = A): legal lines and "Objet" on NEW documents.

- The company profile carries ``legal_mentions`` (registry keys + up to five free lines);
  GET also sends ``legal_mentions_schema`` so the web form is drawn from the registry.
- Each of the five creation paths (create, clone, convert to facture, import, from a
  template) copies the company's lines and the site's address ("Objet") onto the document.
- A document that existed before (both copies NULL) prints exactly as before, whatever the
  company fills in later; numbers and counters are untouched.
"""

from __future__ import annotations

from io import BytesIO
from uuid import UUID

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.domain.billing.document_wording import LATE_PAYMENT_NOTE

ADDRESS = "12 rue de la Paix\n94400 Vitry-sur-Seine"
ADDRESS_ONE_LINE = "12 rue de la Paix, 94400 Vitry-sur-Seine"
BUILT_IN_NOTE_START = "Indemnité forfaitaire de retard de paiement : 40 €"

FILLED = {
    "forme_juridique_capital": "SARL au capital de 10 000 €",
    "immatriculation": "RCS Créteil 900 123 456",
    "decennale_assureur": "Assureur Démo Mutuelle",
    "decennale_coordonnees": "1 place de l'Assurance, 75008 Paris",
    "decennale_couverture": "France métropolitaine",
    "decennale_contrat": "DEC-2026-0042",
    "penalites_retard": "trois fois le taux d'intérêt légal",
    "indemnite_recouvrement": "40 € (art. L441-10 du Code de commerce)",
    "escompte": "aucun escompte pour paiement anticipé",
}
DEVIS_LINES = [
    "SARL au capital de 10 000 €",
    "RCS Créteil 900 123 456",
    "Assurance décennale : Assureur Démo Mutuelle",
    "Coordonnées de l'assureur ou du garant : 1 place de l'Assurance, 75008 Paris",
    "Couverture géographique de l'assurance décennale : France métropolitaine",
    "N° de contrat d'assurance décennale : DEC-2026-0042",
]
FACTURE_ONLY_LINES = [
    "Pénalités de retard : trois fois le taux d'intérêt légal",
    "Indemnité forfaitaire pour frais de recouvrement : 40 € (art. L441-10 du Code de commerce)",
    "Escompte pour paiement anticipé : aucun escompte pour paiement anticipé",
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _values(copy: dict) -> dict:
    """The company values a document copied, without the printed lines stored beside them (H8)."""
    return {key: value for key, value in copy.items() if key != "lines"}


@pytest.fixture(scope="module")
def sites(invitation_app):
    """Three sites of the test company the admin owns: with an address, without, and a second one."""
    from app import db
    from app.infrastructure.database.models import ProjectModel

    admin_id = UUID(invitation_app._test_admin_user_id)
    company_id = UUID(invitation_app._test_company_id)
    with invitation_app.app_context():
        with_address = ProjectModel(name="Chantier Vitry", owner_id=admin_id, company_id=company_id)
        with_address.address = ADDRESS
        no_address = ProjectModel(name="Chantier sans adresse", owner_id=admin_id, company_id=company_id)
        other = ProjectModel(name="Chantier Ivry", owner_id=admin_id, company_id=company_id)
        other.address = "3 quai Marcel Boyer, 94200 Ivry-sur-Seine"
        db.session.add_all([with_address, no_address, other])
        db.session.commit()
        return {"address": str(with_address.id), "no_address": str(no_address.id), "other": str(other.id)}


def _company_url(invitation_app) -> str:
    return f"/api/v1/companies/{invitation_app._test_company_id}"


def _set_mentions(inv_client, token, invitation_app, mentions):
    resp = inv_client.put(_company_url(invitation_app), json={"legal_mentions": mentions}, headers=_auth(token))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


def _create(inv_client, token, invitation_app, kind="devis", project_id=None, **extra):
    body = {
        "kind": kind,
        "recipient_name": "SCI Les Tilleuls",
        "company_id": invitation_app._test_company_id,
        "items": [{"description": "Carrelage", "quantity": "2", "unit_price": "150", "vat_rate": "10"}],
        **extra,
    }
    if project_id is not None:
        body["project_id"] = project_id
    resp = inv_client.post("/api/v1/billing-documents", json=body, headers=_auth(token))
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()


def _pdf_lines(inv_client, token, doc_id) -> list[str]:
    resp = inv_client.get(f"/api/v1/billing-documents/{doc_id}/pdf", headers=_auth(token))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    reader = PdfReader(BytesIO(resp.data))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    return [line.strip() for line in text.replace(" ", " ").replace(" ", " ").splitlines()]


def _xlsx_values(inv_client, token, doc_id) -> list[str]:
    resp = inv_client.get(f"/api/v1/billing-documents/{doc_id}/xlsx", headers=_auth(token))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    book = load_workbook(BytesIO(resp.data))
    return [str(c.value) for ws in book.worksheets for row in ws.iter_rows() for c in row if c.value is not None]


def _make_old(invitation_app, doc_id):
    """What every document that exists at release looks like: both copies NULL."""
    from app import db
    from app.infrastructure.database.models.billing_document import BillingDocumentModel

    with invitation_app.app_context():
        row = db.session.get(BillingDocumentModel, UUID(doc_id))
        row.issuer_legal_mentions = None
        row.objet_text = None
        db.session.commit()


def _accept(inv_client, token, doc_id):
    for status in ("sent", "accepted"):
        resp = inv_client.patch(
            f"/api/v1/billing-documents/{doc_id}/status", json={"new_status": status}, headers=_auth(token)
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)


# ---------------------------------------------------------------------------
# Company profile
# ---------------------------------------------------------------------------


def test_get_company_sends_the_lines_and_the_schema(inv_client, admin_token, invitation_app):
    _set_mentions(inv_client, admin_token, invitation_app, {})
    resp = inv_client.get(_company_url(invitation_app), headers=_auth(admin_token))
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["legal_mentions"] == {}
    schema = body["legal_mentions_schema"]
    keys = [f["key"] for f in schema["fields"]]
    assert keys[:3] == ["forme_juridique_capital", "immatriculation", "decennale_assureur"]
    assert len(keys) == 16 and "penalites_retard" in keys and "indemnite_recouvrement" in keys
    assert all(f["max_length"] == 300 and f["name"] for f in schema["fields"])
    assert schema["extra_lines"] == {
        "key": "extra_lines",
        "max_lines": 5,
        "max_length": 300,
        "prints_on": ["devis", "facture", "both"],
    }


def test_put_stores_filled_lines_and_drops_blank_ones(inv_client, admin_token, invitation_app):
    body = _set_mentions(
        inv_client,
        admin_token,
        invitation_app,
        {
            "forme_juridique_capital": "  SARL au capital de 10 000 €  ",
            "immatriculation": "   ",
            "extra_lines": [{"text": "Ligne libre", "prints_on": "facture"}, {"text": "", "prints_on": "both"}],
        },
    )
    assert body["legal_mentions"] == {
        "forme_juridique_capital": "SARL au capital de 10 000 €",
        "extra_lines": [{"text": "Ligne libre", "prints_on": "facture"}],
    }
    # Absent: unchanged. Null: unchanged too (only {} clears).
    other = inv_client.put(
        _company_url(invitation_app), json={"legal_name": "Folio Test SARL"}, headers=_auth(admin_token)
    )
    assert other.get_json()["legal_mentions"]["forme_juridique_capital"] == "SARL au capital de 10 000 €"
    null = inv_client.put(_company_url(invitation_app), json={"legal_mentions": None}, headers=_auth(admin_token))
    assert null.status_code == 200 and null.get_json()["legal_mentions"] != {}
    assert _set_mentions(inv_client, admin_token, invitation_app, {})["legal_mentions"] == {}


@pytest.mark.parametrize(
    "mentions",
    [
        {"unknown_key": "x"},
        {"immatriculation": "x" * 301},
        {"immatriculation": 12},
        {"extra_lines": [{"text": "a", "prints_on": "both"}] * 6},
        {"extra_lines": [{"text": "a", "prints_on": "never"}]},
        {"extra_lines": [{"text": "x" * 301, "prints_on": "both"}]},
        {"extra_lines": "one line"},
    ],
)
def test_put_refuses_what_the_registry_does_not_allow_and_saves_nothing(
    inv_client, admin_token, invitation_app, mentions
):
    _set_mentions(inv_client, admin_token, invitation_app, {"escompte": "néant"})
    resp = inv_client.put(_company_url(invitation_app), json={"legal_mentions": mentions}, headers=_auth(admin_token))
    # The route's validation answer (as for a bad SIRET): 422, with the reason; never cut silently.
    assert resp.status_code == 422, resp.get_data(as_text=True)
    assert resp.get_json()["details"][0]["loc"] == ["legal_mentions"]
    got = inv_client.get(_company_url(invitation_app), headers=_auth(admin_token)).get_json()
    assert got["legal_mentions"] == {"escompte": "néant"}


def test_a_member_reads_the_lines_but_cannot_edit_them(inv_client, admin_token, member_token, invitation_app):
    _set_mentions(inv_client, admin_token, invitation_app, {"escompte": "néant"})
    resp = inv_client.put(
        _company_url(invitation_app), json={"legal_mentions": {"escompte": "x"}}, headers=_auth(member_token)
    )
    assert resp.status_code == 403
    read = inv_client.get(_company_url(invitation_app), headers=_auth(member_token))
    assert read.status_code == 200 and read.get_json()["legal_mentions"] == {"escompte": "néant"}


# ---------------------------------------------------------------------------
# New documents: the copy, on all five creation paths
# ---------------------------------------------------------------------------


def test_create_copies_the_lines_and_the_site_address(inv_client, admin_token, invitation_app, sites):
    _set_mentions(inv_client, admin_token, invitation_app, FILLED)
    doc = _create(inv_client, admin_token, invitation_app, project_id=sites["address"])
    assert _values(doc["issuer_legal_mentions"]) == FILLED
    assert doc["objet_text"] == ADDRESS_ONE_LINE


def test_site_without_address_gives_its_name_and_no_site_no_objet(inv_client, admin_token, invitation_app, sites):
    _set_mentions(inv_client, admin_token, invitation_app, {})
    named = _create(inv_client, admin_token, invitation_app, project_id=sites["no_address"])
    assert named["objet_text"] == "Chantier sans adresse"
    assert "Objet : Chantier sans adresse" in _pdf_lines(inv_client, admin_token, named["id"])
    bare = _create(inv_client, admin_token, invitation_app)
    assert bare["objet_text"] is None and _values(bare["issuer_legal_mentions"]) == {}
    lines = _pdf_lines(inv_client, admin_token, bare["id"])
    assert not any(line.startswith("Objet") for line in lines)
    assert "Veuillez trouver ci-après notre devis." in lines


def test_clone_template_and_convert_copy_too(inv_client, admin_token, invitation_app, sites):
    _set_mentions(inv_client, admin_token, invitation_app, {"escompte": "néant"})
    devis = _create(inv_client, admin_token, invitation_app, project_id=sites["address"])

    clone = inv_client.post(f"/api/v1/billing-documents/{devis['id']}/clone", json={}, headers=_auth(admin_token))
    assert clone.status_code == 201, clone.get_data(as_text=True)
    assert _values(clone.get_json()["issuer_legal_mentions"]) == {"escompte": "néant"}
    assert clone.get_json()["objet_text"] == ADDRESS_ONE_LINE

    template = inv_client.post(
        "/api/v1/billing-document-templates",
        json={
            "kind": "devis",
            "name": "Modèle S3-BE-3",
            "company_id": invitation_app._test_company_id,
            "items": [{"description": "Peinture", "quantity": "1", "unit_price": "800", "vat_rate": "20"}],
        },
        headers=_auth(admin_token),
    )
    assert template.status_code == 201, template.get_data(as_text=True)
    from_template = inv_client.post(
        f"/api/v1/billing-documents/from-template/{template.get_json()['id']}",
        json={
            "recipient_name": "SCI Les Tilleuls",
            "company_id": invitation_app._test_company_id,
            "project_id": sites["other"],
        },
        headers=_auth(admin_token),
    )
    assert from_template.status_code == 201, from_template.get_data(as_text=True)
    assert _values(from_template.get_json()["issuer_legal_mentions"]) == {"escompte": "néant"}
    assert from_template.get_json()["objet_text"] == "3 quai Marcel Boyer, 94200 Ivry-sur-Seine"

    _accept(inv_client, admin_token, devis["id"])
    facture = inv_client.post(
        f"/api/v1/billing-documents/{devis['id']}/convert-to-facture", json={}, headers=_auth(admin_token)
    )
    assert facture.status_code == 201, facture.get_data(as_text=True)
    assert _values(facture.get_json()["issuer_legal_mentions"]) == {"escompte": "néant"}
    assert facture.get_json()["objet_text"] == ADDRESS_ONE_LINE


def test_an_imported_document_is_old_and_its_clone_is_new(inv_client, admin_token, invitation_app, sites):
    """PO ruling Q7 (15:34Z): an imported document was issued before Folio; it takes no copy and prints as
    before, profile filled or not. A clone of it is a new document and takes today's lines."""
    _set_mentions(inv_client, admin_token, invitation_app, {})
    resp = inv_client.post(
        "/api/v1/billing-documents/import",
        json={
            "kind": "facture",
            "recipient_name": "SCI Les Tilleuls",
            "company_id": invitation_app._test_company_id,
            "document_number": "IMP-S3BE3-001",
            "status": "sent",
            "project_id": sites["address"],
            "items": [{"description": "Reprise", "quantity": "1", "unit_price": "100", "vat_rate": "20"}],
        },
        headers=_auth(admin_token),
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    imported = resp.get_json()
    assert imported["document_number"] == "IMP-S3BE3-001"
    assert imported["issuer_legal_mentions"] is None and imported["objet_text"] is None

    pdf_before = _pdf_lines(inv_client, admin_token, imported["id"])
    xlsx_before = _xlsx_values(inv_client, admin_token, imported["id"])
    assert any(line.startswith("Objet : Chantier Vitry") for line in pdf_before)  # the old Objet, read live
    assert f"Objet : {ADDRESS_ONE_LINE}" not in pdf_before
    assert sum(line.startswith(BUILT_IN_NOTE_START) for line in pdf_before) == 1

    _set_mentions(inv_client, admin_token, invitation_app, FILLED)
    assert _pdf_lines(inv_client, admin_token, imported["id"]) == pdf_before
    assert _xlsx_values(inv_client, admin_token, imported["id"]) == xlsx_before

    clone = inv_client.post(f"/api/v1/billing-documents/{imported['id']}/clone", json={}, headers=_auth(admin_token))
    assert clone.status_code == 201, clone.get_data(as_text=True)
    assert _values(clone.get_json()["issuer_legal_mentions"]) == FILLED
    assert clone.get_json()["objet_text"] == ADDRESS_ONE_LINE


ROW_9 = "Pénalités de retard : trois fois le taux d'intérêt légal"
ROW_10 = "Indemnité forfaitaire pour frais de recouvrement : 40 € (art. L441-10 du Code de commerce)"


def _plain(value: str) -> str:
    return value.replace("\u00a0", " ").replace("\u202f", " ")


@pytest.mark.parametrize(
    ("mentions", "own_lines", "built_in_note"),
    [
        ({}, [], 1),
        ({"penalites_retard": FILLED["penalites_retard"]}, [ROW_9], 1),
        ({"indemnite_recouvrement": FILLED["indemnite_recouvrement"]}, [ROW_10], 0),
        (
            {
                "penalites_retard": FILLED["penalites_retard"],
                "indemnite_recouvrement": FILLED["indemnite_recouvrement"],
            },
            [ROW_9, ROW_10],
            0,
        ),
    ],
    ids=["rows-9-and-10-empty", "row-9-only", "row-10-only", "both"],
)
def test_only_row_10_replaces_the_built_in_note_on_a_new_facture(
    inv_client, admin_token, invitation_app, sites, mentions, own_lines, built_in_note
):
    """PO ruling Q6 (15:34Z), PDF text and XLSX cells: the built-in 40 € sentence prints at most once."""
    _set_mentions(inv_client, admin_token, invitation_app, mentions)
    facture = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    pdf = _pdf_lines(inv_client, admin_token, facture["id"])
    cells = [_plain(v) for v in _xlsx_values(inv_client, admin_token, facture["id"])]
    for values in (pdf, cells):
        for line in own_lines:
            assert line in values
        assert sum(v.startswith(BUILT_IN_NOTE_START) for v in values) == built_in_note


def test_moving_a_new_document_to_another_site_keeps_its_legal_lines(inv_client, admin_token, invitation_app, sites):
    """PO ruling Q9 (15:34Z): the Objet is taken again from the new site; the legal lines stay those of the
    creation day."""
    _set_mentions(inv_client, admin_token, invitation_app, {"escompte": "néant"})
    facture = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    _set_mentions(inv_client, admin_token, invitation_app, {"escompte": "2 % à 8 jours"})
    resp = inv_client.put(
        f"/api/v1/billing-documents/{facture['id']}", json={"project_id": sites["other"]}, headers=_auth(admin_token)
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    moved = resp.get_json()
    assert moved["objet_text"] == "3 quai Marcel Boyer, 94200 Ivry-sur-Seine"
    assert _values(moved["issuer_legal_mentions"]) == {"escompte": "néant"}
    lines = _pdf_lines(inv_client, admin_token, facture["id"])
    assert "Objet : 3 quai Marcel Boyer, 94200 Ivry-sur-Seine" in lines
    assert "Escompte pour paiement anticipé : néant" in lines
    assert not any("2 % à 8 jours" in line for line in lines)


def test_converting_an_old_devis_gives_a_new_facture_and_leaves_the_devis_as_it_was(
    inv_client, admin_token, invitation_app, sites
):
    _set_mentions(inv_client, admin_token, invitation_app, {})
    devis = _create(inv_client, admin_token, invitation_app, project_id=sites["address"])
    _make_old(invitation_app, devis["id"])
    before = _pdf_lines(inv_client, admin_token, devis["id"])
    assert any(line.startswith("Objet : Chantier Vitry — 12 rue de la Paix") for line in before)

    _set_mentions(inv_client, admin_token, invitation_app, FILLED)
    _accept(inv_client, admin_token, devis["id"])
    facture = inv_client.post(
        f"/api/v1/billing-documents/{devis['id']}/convert-to-facture", json={}, headers=_auth(admin_token)
    ).get_json()
    assert _values(facture["issuer_legal_mentions"]) == FILLED
    assert facture["objet_text"] == ADDRESS_ONE_LINE

    got = inv_client.get(f"/api/v1/billing-documents/{devis['id']}", headers=_auth(admin_token)).get_json()
    assert got["issuer_legal_mentions"] is None and got["objet_text"] is None
    assert _pdf_lines(inv_client, admin_token, devis["id"]) == before


# ---------------------------------------------------------------------------
# Old documents never change; new ones are frozen at creation
# ---------------------------------------------------------------------------


def test_an_old_document_prints_the_same_before_and_after_the_profile_is_filled(
    inv_client, admin_token, invitation_app, sites
):
    _set_mentions(inv_client, admin_token, invitation_app, {})
    facture = _create(
        inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"], notes="Accès par la cour"
    )
    _make_old(invitation_app, facture["id"])
    pdf_before = _pdf_lines(inv_client, admin_token, facture["id"])
    xlsx_before = _xlsx_values(inv_client, admin_token, facture["id"])
    assert any(line.startswith(BUILT_IN_NOTE_START) for line in pdf_before)

    _set_mentions(
        inv_client, admin_token, invitation_app, {**FILLED, "extra_lines": [{"text": "Libre", "prints_on": "both"}]}
    )
    assert _pdf_lines(inv_client, admin_token, facture["id"]) == pdf_before
    assert _xlsx_values(inv_client, admin_token, facture["id"]) == xlsx_before
    got = inv_client.get(f"/api/v1/billing-documents/{facture['id']}", headers=_auth(admin_token)).get_json()
    assert got["document_number"] == facture["document_number"]


def test_an_old_document_stays_sql_null_not_json_null(inv_client, admin_token, invitation_app, sites):
    """An old document is found in the database with IS NULL, also after it is saved again."""
    import sqlalchemy as sa

    from app import db
    from app.infrastructure.database.models.billing_document import BillingDocumentModel

    _set_mentions(inv_client, admin_token, invitation_app, {})
    doc = _create(inv_client, admin_token, invitation_app)
    _make_old(invitation_app, doc["id"])
    resp = inv_client.put(
        f"/api/v1/billing-documents/{doc['id']}", json={"notes": "Encore"}, headers=_auth(admin_token)
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["issuer_legal_mentions"] is None

    with invitation_app.app_context():
        row = db.session.execute(
            sa.select(
                BillingDocumentModel.issuer_legal_mentions.is_(None), BillingDocumentModel.objet_text.is_(None)
            ).where(BillingDocumentModel.id == UUID(doc["id"]))
        ).one()
    assert tuple(row) == (True, True)


def test_a_draft_keeps_its_lines_and_a_clone_takes_the_new_ones(inv_client, admin_token, invitation_app, sites):
    _set_mentions(inv_client, admin_token, invitation_app, {"penalites_retard": "taux légal × 3"})
    draft = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    _set_mentions(inv_client, admin_token, invitation_app, {"penalites_retard": "taux BCE + 10 points"})

    # An edit of the draft (same site sent again) keeps both copies.
    edited = inv_client.put(
        f"/api/v1/billing-documents/{draft['id']}",
        json={"notes": "modifié", "project_id": sites["address"]},
        headers=_auth(admin_token),
    )
    assert edited.status_code == 200, edited.get_data(as_text=True)
    assert _values(edited.get_json()["issuer_legal_mentions"]) == {"penalites_retard": "taux légal × 3"}
    assert edited.get_json()["objet_text"] == ADDRESS_ONE_LINE
    assert "Pénalités de retard : taux légal × 3" in _pdf_lines(inv_client, admin_token, draft["id"])

    clone = inv_client.post(f"/api/v1/billing-documents/{draft['id']}/clone", json={}, headers=_auth(admin_token))
    assert _values(clone.get_json()["issuer_legal_mentions"]) == {"penalites_retard": "taux BCE + 10 points"}


def test_a_new_document_moved_to_another_site_takes_that_sites_objet(inv_client, admin_token, invitation_app, sites):
    _set_mentions(inv_client, admin_token, invitation_app, {})
    doc = _create(inv_client, admin_token, invitation_app)
    assert doc["objet_text"] is None
    linked = inv_client.put(
        f"/api/v1/billing-documents/{doc['id']}", json={"project_id": sites["other"]}, headers=_auth(admin_token)
    ).get_json()
    assert linked["objet_text"] == "3 quai Marcel Boyer, 94200 Ivry-sur-Seine"
    unlinked = inv_client.put(
        f"/api/v1/billing-documents/{doc['id']}", json={"project_id": None}, headers=_auth(admin_token)
    ).get_json()
    assert unlinked["objet_text"] is None and _values(unlinked["issuer_legal_mentions"]) == {}


# ---------------------------------------------------------------------------
# What new documents print (po.md §3.6)
# ---------------------------------------------------------------------------


def test_every_field_empty_a_new_facture_differs_only_by_objet(inv_client, admin_token, invitation_app, sites):
    _set_mentions(inv_client, admin_token, invitation_app, {})
    facture = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    new_lines = _pdf_lines(inv_client, admin_token, facture["id"])
    assert f"Objet : {ADDRESS_ONE_LINE}" in new_lines
    assert any(line.startswith(BUILT_IN_NOTE_START) for line in new_lines)

    _make_old(invitation_app, facture["id"])
    old_lines = _pdf_lines(inv_client, admin_token, facture["id"])
    diff = [(a, b) for a, b in zip(old_lines, new_lines) if a != b]
    assert len(old_lines) == len(new_lines)
    assert diff == [(next(line for line in old_lines if line.startswith("Objet")), f"Objet : {ADDRESS_ONE_LINE}")]


def test_filled_fields_print_on_the_new_devis_and_facture_without_empty_labels(
    inv_client, admin_token, invitation_app, sites
):
    _set_mentions(inv_client, admin_token, invitation_app, FILLED)
    devis = _pdf_lines(
        inv_client, admin_token, _create(inv_client, admin_token, invitation_app, project_id=sites["address"])["id"]
    )
    facture_doc = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    facture = _pdf_lines(inv_client, admin_token, facture_doc["id"])

    for line in DEVIS_LINES:
        assert line in devis and line in facture
    for line in FACTURE_ONLY_LINES:
        assert line in facture and line not in devis
    # Row 10 is filled, so it replaces the built-in note: never twice (PO ruling Q6).
    assert not any(line.startswith(BUILT_IN_NOTE_START) for line in facture)
    # No label of an empty field (RC pro, médiateur, déchets, ...).
    joined = "\n".join(devis + facture)
    for label in ("Assurance RC professionnelle", "Médiateur de la consommation", "Gestion des déchets", "Catégorie"):
        assert label not in joined
    assert f"Objet : {ADDRESS_ONE_LINE}" in devis and f"Objet : {ADDRESS_ONE_LINE}" in facture

    cells = _xlsx_values(inv_client, admin_token, facture_doc["id"])
    for line in DEVIS_LINES + FACTURE_ONLY_LINES:
        assert line in cells
    assert ADDRESS_ONE_LINE in cells and LATE_PAYMENT_NOTE not in cells


def test_long_values_and_five_free_lines_still_lay_out(inv_client, admin_token, invitation_app, sites):
    from app.domain.billing.legal_mentions import LEGAL_MENTIONS

    long = {m.key: (m.key + " ") * 40 for m in LEGAL_MENTIONS}
    long = {k: v[:300] for k, v in long.items()}
    long["extra_lines"] = [{"text": f"Ligne libre {i} " + "x" * 280, "prints_on": "both"} for i in range(5)]
    _set_mentions(inv_client, admin_token, invitation_app, long)
    facture = _create(
        inv_client,
        admin_token,
        invitation_app,
        kind="facture",
        project_id=sites["address"],
    )
    lines = _pdf_lines(inv_client, admin_token, facture["id"])
    joined = " ".join(lines)
    assert "COORDONNÉES BANCAIRES" in joined or "Total" in joined
    assert "Ligne libre 4" in joined
    cells = _xlsx_values(inv_client, admin_token, facture["id"])
    assert any(c.startswith("Ligne libre 4") for c in cells)
    # Excel never grows a merged row: each long line's row is sized for its wrapped lines (TL should-fix,
    # wave 5). 294 to 300 characters of 7-pt text over A..L wrap to 3 lines of about 140 at most.
    heights = _xlsx_legal_line_heights(inv_client, admin_token, facture["id"])
    assert len(heights) == 14 + 5  # 9 keys print on both, 5 on the facture only, then the five free lines
    assert all(height is not None and height >= 30 for height in heights.values()), heights
    _set_mentions(inv_client, admin_token, invitation_app, {})


def _xlsx_legal_line_heights(inv_client, token, doc_id) -> dict[str, object]:
    """Text -> row height (None = Excel's default) of the small-font legal lines in column A."""
    resp = inv_client.get(f"/api/v1/billing-documents/{doc_id}/xlsx", headers=_auth(token))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    ws = load_workbook(BytesIO(resp.data)).worksheets[0]
    return {
        str(row[0].value): ws.row_dimensions[row[0].row].height
        for row in ws.iter_rows(min_col=1, max_col=1)
        if row[0].value is not None
        and row[0].font.sz == 7
        and not _plain(str(row[0].value)).startswith(BUILT_IN_NOTE_START)
    }


def test_a_short_legal_line_keeps_the_default_row_height(inv_client, admin_token, invitation_app, sites):
    _set_mentions(inv_client, admin_token, invitation_app, {"escompte": "néant"})
    facture = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    assert _xlsx_legal_line_heights(inv_client, admin_token, facture["id"]) == {
        "Escompte pour paiement anticipé : néant": None
    }


# ---------------------------------------------------------------------------
# H8 (PO ruling of 15:47Z on Q8, po-check-wave5.md; SM wave 6): each line keeps its creation day's label
# ---------------------------------------------------------------------------


def _relabel(monkeypatch, key: str, label: str) -> None:
    """A later change of a French label in the registry (data, one line)."""
    from dataclasses import replace

    from app.domain.billing import legal_mentions as registry

    monkeypatch.setattr(
        registry,
        "LEGAL_MENTIONS",
        tuple(replace(m, label=label) if m.key == key else m for m in registry.LEGAL_MENTIONS),
    )


def _drop_stored_lines(invitation_app, doc_id):
    """What a copy made between S3-BE-3 and H8 looks like: the values only."""
    from app import db
    from app.infrastructure.database.models.billing_document import BillingDocumentModel

    with invitation_app.app_context():
        row = db.session.get(BillingDocumentModel, UUID(doc_id))
        row.issuer_legal_mentions = {k: v for k, v in row.issuer_legal_mentions.items() if k != "lines"}
        db.session.commit()


def test_a_later_label_change_never_changes_a_new_facture_already_made(
    inv_client, admin_token, invitation_app, sites, monkeypatch
):
    _set_mentions(inv_client, admin_token, invitation_app, {"penalites_retard": FILLED["penalites_retard"]})
    facture = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    assert facture["issuer_legal_mentions"]["lines"] == [
        {"key": "penalites_retard", "label": "Pénalités de retard", "value": FILLED["penalites_retard"]}
    ]
    pdf_before = _pdf_lines(inv_client, admin_token, facture["id"])
    xlsx_before = _xlsx_values(inv_client, admin_token, facture["id"])
    assert ROW_9 in pdf_before and ROW_9 in [_plain(v) for v in xlsx_before]

    _relabel(monkeypatch, "penalites_retard", "Taux des pénalités de retard")
    assert _pdf_lines(inv_client, admin_token, facture["id"]) == pdf_before
    assert _xlsx_values(inv_client, admin_token, facture["id"]) == xlsx_before

    # A facture created after the change prints the new label.
    new_row_9 = "Taux des pénalités de retard : " + FILLED["penalites_retard"]
    later = _create(inv_client, admin_token, invitation_app, kind="facture", project_id=sites["address"])
    later_pdf = _pdf_lines(inv_client, admin_token, later["id"])
    assert new_row_9 in later_pdf and ROW_9 not in later_pdf
    assert new_row_9 in [_plain(v) for v in _xlsx_values(inv_client, admin_token, later["id"])]

    # A copy without stored labels (made before H8) still prints, with the registry's label of the day:
    # PDF text and XLSX cells (PO Note 3 of 16:23Z; the judges' two documents on the test database).
    _drop_stored_lines(invitation_app, facture["id"])
    old_copy_pdf = _pdf_lines(inv_client, admin_token, facture["id"])
    assert new_row_9 in old_copy_pdf and ROW_9 not in old_copy_pdf
    assert sum(line.startswith(BUILT_IN_NOTE_START) for line in old_copy_pdf) == 1
    old_copy_cells = [_plain(v) for v in _xlsx_values(inv_client, admin_token, facture["id"])]
    assert new_row_9 in old_copy_cells and ROW_9 not in old_copy_cells
    assert sum(cell.startswith(BUILT_IN_NOTE_START) for cell in old_copy_cells) == 1
    _set_mentions(inv_client, admin_token, invitation_app, {})
