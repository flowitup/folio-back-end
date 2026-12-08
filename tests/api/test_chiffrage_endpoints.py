"""Integration tests for the project-scoped chiffrage endpoints.

Authorization split used throughout:
  writer_token -> holds ``*:*``, may write
  reader_token     -> holds ``project:read`` only, read-only
"""

from __future__ import annotations

import uuid

import pytest

from tests.auth_login_helper import mint_access_token
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _base(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/chiffrage"


@pytest.fixture(scope="module")
def chiffrage_world(invitation_app):
    """A project owned by a writer, plus a read-only member — built via the ORM.

    The shared invitation fixture inserts memberships with raw SQL, which the
    Project relationship never picks up (project.user_ids comes back empty), so
    require_project_access denies even legitimate members — the sibling invoices
    endpoints return 403 for that same user. Building this world through the ORM
    keeps the suite testing the authorization rules rather than that artefact.
    """
    from app import db
    from app.infrastructure.database.models import ProjectModel, UserModel

    with invitation_app.app_context():

        writer = UserModel(email="chiffrage-writer@test.com", is_active=True)
        reader = UserModel(email="chiffrage-reader@test.com", is_active=True)
        db.session.add_all([writer, reader])
        db.session.flush()

        project = ProjectModel(
            name="Chiffrage Test Project", owner_id=writer.id, company_id=company_for_projects(db.session, writer.id)
        )
        project.users.append(reader)  # ORM append -> project.user_ids is populated
        other = ProjectModel(
            name="Chiffrage Other Project", owner_id=writer.id, company_id=company_for_projects(db.session, writer.id)
        )
        db.session.add_all([project, other])
        db.session.commit()

        # The writer owns both projects (→ company manager, assigned) and the
        # reader is a plain member of the first one: capability now comes from
        # those company roles, not from the legacy roles above.
        seed_company_tenancy(invitation_app)

        return {
            "project_id": str(project.id),
            "other_project_id": str(other.id),
            "writer": ("chiffrage-writer@test.com", "Writer1234!"),
            "reader": ("chiffrage-reader@test.com", "Reader1234!"),
        }


def _token(client, credentials) -> str:
    email, _password = credentials
    return mint_access_token(client, email)


@pytest.fixture
def writer_token(inv_client, chiffrage_world) -> str:
    return _token(inv_client, chiffrage_world["writer"])


@pytest.fixture
def reader_token(inv_client, chiffrage_world) -> str:
    """Project member holding project:read only — may read, may not write."""
    return _token(inv_client, chiffrage_world["reader"])


@pytest.fixture
def project_id(chiffrage_world) -> str:
    return chiffrage_world["project_id"]


@pytest.fixture
def poste(inv_client, writer_token, project_id) -> dict:
    resp = inv_client.post(
        f"{_base(project_id)}/postes",
        json={"name": "Lumière"},
        headers=_auth(writer_token),
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()


@pytest.fixture
def article(inv_client, writer_token, project_id, poste) -> dict:
    resp = inv_client.post(
        f"{_base(project_id)}/postes/{poste['id']}/articles",
        json={"name": "Spot encastré", "quantity": "12", "unit": "u"},
        headers=_auth(writer_token),
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()


def _add_quote(client, token, project_id, article_id, supplier, price, tva="20"):
    resp = client.post(
        f"{_base(project_id)}/articles/{article_id}/quotes",
        json={"supplier_name": supplier, "unit_price_ht": price, "tva_rate": tva},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()


def _article_in_tree(tree: dict, article_id: str) -> dict:
    for p in tree["postes"]:
        for a in p["articles"]:
            if a["id"] == article_id:
                return a
    raise AssertionError(f"article {article_id} missing from tree")


class TestTreeAndTotals:
    def test_empty_project_returns_zero_totals(self, inv_client, reader_token, project_id):
        resp = inv_client.get(_base(project_id), headers=_auth(reader_token))
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["total_ht"] == 0.0
        assert data["total_ttc"] == 0.0
        assert data["unpriced_article_count"] == 0

    def test_article_without_quote_is_counted_unpriced_not_free(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        found = _article_in_tree(tree, article["id"])
        assert found["effective_source"] == "none"
        assert found["total_ht"] == 0.0
        assert tree["unpriced_article_count"] >= 1

    def test_cheapest_quote_drives_the_total_until_one_is_retained(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        _add_quote(inv_client, writer_token, project_id, article["id"], "Leroy Merlin", "10.75")
        _add_quote(inv_client, writer_token, project_id, article["id"], "Point P", "12.40")

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        found = _article_in_tree(tree, article["id"])
        assert found["effective_source"] == "cheapest"
        assert found["total_ht"] == 129.00  # 12 x 10.75
        assert found["total_ttc"] == 154.80

    def test_retained_quote_overrides_a_cheaper_one(self, inv_client, writer_token, reader_token, project_id, article):
        _add_quote(inv_client, writer_token, project_id, article["id"], "Leroy Merlin", "10.75")
        dearer = _add_quote(inv_client, writer_token, project_id, article["id"], "Rexel", "11.90")

        resp = inv_client.post(f"{_base(project_id)}/quotes/{dearer['id']}/select", headers=_auth(writer_token))
        assert resp.status_code == 200

        found = _article_in_tree(
            inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json(), article["id"]
        )
        assert found["effective_source"] == "selected"
        assert found["total_ht"] == 142.80  # 12 x 11.90
        assert sum(1 for q in found["quotes"] if q["is_selected"]) == 1

    def test_selecting_another_quote_clears_the_previous_selection(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        first = _add_quote(inv_client, writer_token, project_id, article["id"], "A", "10.00")
        second = _add_quote(inv_client, writer_token, project_id, article["id"], "B", "11.00")

        inv_client.post(f"{_base(project_id)}/quotes/{first['id']}/select", headers=_auth(writer_token))
        inv_client.post(f"{_base(project_id)}/quotes/{second['id']}/select", headers=_auth(writer_token))

        found = _article_in_tree(
            inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json(), article["id"]
        )
        selected = [q["id"] for q in found["quotes"] if q["is_selected"]]
        assert selected == [second["id"]]

    def test_unretaining_a_quote_falls_back_to_the_cheapest(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        _add_quote(inv_client, writer_token, project_id, article["id"], "Cheap", "10.00")
        dear = _add_quote(inv_client, writer_token, project_id, article["id"], "Dear", "11.00")
        url = f"{_base(project_id)}/quotes/{dear['id']}/select"
        inv_client.post(url, headers=_auth(writer_token))

        assert inv_client.delete(url, headers=_auth(reader_token)).status_code == 403
        resp = inv_client.delete(url, headers=_auth(writer_token))
        assert resp.status_code == 200
        assert resp.get_json()["is_selected"] is False
        assert inv_client.delete(url, headers=_auth(writer_token)).status_code == 200  # idempotent

        found = _article_in_tree(
            inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json(), article["id"]
        )
        assert found["effective_source"] == "cheapest"
        assert not any(q["is_selected"] for q in found["quotes"])

        # A cheaper price recorded later now drives the total.
        _add_quote(inv_client, writer_token, project_id, article["id"], "Cheaper", "9.00")
        found = _article_in_tree(
            inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json(), article["id"]
        )
        assert found["total_ht"] == 108.00  # 12 x 9.00

    def test_unretaining_another_quote_keeps_the_retained_one(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        first = _add_quote(inv_client, writer_token, project_id, article["id"], "A", "10.00")
        second = _add_quote(inv_client, writer_token, project_id, article["id"], "B", "11.00")
        inv_client.post(f"{_base(project_id)}/quotes/{second['id']}/select", headers=_auth(writer_token))

        resp = inv_client.delete(f"{_base(project_id)}/quotes/{first['id']}/select", headers=_auth(writer_token))
        assert resp.status_code == 200

        found = _article_in_tree(
            inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json(), article["id"]
        )
        assert [q["id"] for q in found["quotes"] if q["is_selected"]] == [second["id"]]

    def test_deleting_the_retained_quote_falls_back_to_cheapest(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        cheap = _add_quote(inv_client, writer_token, project_id, article["id"], "Cheap", "10.00")
        dear = _add_quote(inv_client, writer_token, project_id, article["id"], "Dear", "11.00")
        inv_client.post(f"{_base(project_id)}/quotes/{dear['id']}/select", headers=_auth(writer_token))

        resp = inv_client.delete(f"{_base(project_id)}/quotes/{dear['id']}", headers=_auth(writer_token))
        assert resp.status_code == 204

        found = _article_in_tree(
            inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json(), article["id"]
        )
        assert found["effective_source"] == "cheapest"
        assert found["effective_quote_id"] == cheap["id"]

    def test_displayed_lines_sum_exactly_to_the_displayed_totals(
        self, inv_client, writer_token, reader_token, project_id, poste
    ):
        """A one-cent gap between rows and the total is an accounting bug."""
        specs = [("A", "3", "33.33", "10"), ("B", "7", "12.34", "20"), ("C", "11", "5.55", "5.5")]
        for name, qty, price, tva in specs:
            art = inv_client.post(
                f"{_base(project_id)}/postes/{poste['id']}/articles",
                json={"name": name, "quantity": qty, "unit": "u"},
                headers=_auth(writer_token),
            ).get_json()
            _add_quote(inv_client, writer_token, project_id, art["id"], "S", price, tva)

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        for p in tree["postes"]:
            assert round(sum(a["total_ht"] for a in p["articles"]), 2) == p["subtotal_ht"]
            assert round(sum(a["total_ttc"] for a in p["articles"]), 2) == p["subtotal_ttc"]
        assert round(sum(p["subtotal_ht"] for p in tree["postes"]), 2) == tree["total_ht"]
        assert round(sum(p["subtotal_ttc"] for p in tree["postes"]), 2) == tree["total_ttc"]


class TestUnits:
    def test_presets_are_listed_and_flagged(self, inv_client, reader_token, project_id):
        resp = inv_client.get(f"{_base(project_id)}/units", headers=_auth(reader_token))
        assert resp.status_code == 200
        units = resp.get_json()
        symbols = [u["symbol"] for u in units]
        assert "u" in symbols and "m²" in symbols
        assert all(u["is_preset"] and u["id"] is None for u in units if u["symbol"] in {"u", "m²"})

    def test_custom_unit_is_added_and_listed(self, inv_client, writer_token, reader_token, project_id):
        resp = inv_client.post(f"{_base(project_id)}/units", json={"symbol": "sac 25kg"}, headers=_auth(writer_token))
        assert resp.status_code == 201
        assert resp.get_json()["is_preset"] is False

        units = inv_client.get(f"{_base(project_id)}/units", headers=_auth(reader_token)).get_json()
        custom = [u for u in units if u["symbol"] == "sac 25kg"]
        assert len(custom) == 1 and custom[0]["id"] is not None

    def test_duplicate_custom_unit_is_rejected(self, inv_client, writer_token, project_id):
        inv_client.post(f"{_base(project_id)}/units", json={"symbol": "botte"}, headers=_auth(writer_token))
        resp = inv_client.post(f"{_base(project_id)}/units", json={"symbol": "botte"}, headers=_auth(writer_token))
        assert resp.status_code == 409

    def test_symbol_colliding_with_a_preset_is_rejected(self, inv_client, writer_token, project_id):
        """Allowing it would render the same symbol twice in the merged select."""
        resp = inv_client.post(f"{_base(project_id)}/units", json={"symbol": "u"}, headers=_auth(writer_token))
        assert resp.status_code == 409

    def test_article_with_an_unknown_unit_is_rejected(self, inv_client, writer_token, project_id, poste):
        """This is what makes the front-end dropdown authoritative."""
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Bad", "quantity": "1", "unit": "parsec"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400

    def test_a_custom_unit_in_use_cannot_be_deleted_and_its_articles_stay_editable(
        self, inv_client, writer_token, reader_token, project_id, poste
    ):
        created = inv_client.post(
            f"{_base(project_id)}/units", json={"symbol": "palette"}, headers=_auth(writer_token)
        ).get_json()
        art = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Carrelage", "quantity": "2", "unit": "palette"},
            headers=_auth(writer_token),
        ).get_json()

        resp = inv_client.delete(f"{_base(project_id)}/units/{created['id']}", headers=_auth(writer_token))
        assert resp.status_code == 409

        found = _article_in_tree(inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json(), art["id"])
        assert found["unit"] == "palette"

        # Once no article uses it, the unit can go.
        moved = inv_client.patch(
            f"{_base(project_id)}/articles/{art['id']}", json={"unit": "u"}, headers=_auth(writer_token)
        )
        assert moved.status_code == 200
        resp = inv_client.delete(f"{_base(project_id)}/units/{created['id']}", headers=_auth(writer_token))
        assert resp.status_code == 204

    @pytest.mark.parametrize("symbol", ["U", "Sac", "M2", "m3"])
    def test_case_variants_of_presets_are_refused(self, inv_client, writer_token, project_id, symbol):
        resp = inv_client.post(f"{_base(project_id)}/units", json={"symbol": symbol}, headers=_auth(writer_token))
        assert resp.status_code == 409

    def test_case_variant_of_a_custom_unit_is_refused(self, inv_client, writer_token, project_id):
        first = inv_client.post(f"{_base(project_id)}/units", json={"symbol": "Benne"}, headers=_auth(writer_token))
        assert first.status_code == 201
        resp = inv_client.post(f"{_base(project_id)}/units", json={"symbol": "benne"}, headers=_auth(writer_token))
        assert resp.status_code == 409

    def test_resending_the_unchanged_unit_of_an_article_is_accepted(
        self, inv_client, writer_token, project_id, poste, monkeypatch
    ):
        art = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Parpaing", "quantity": "2", "unit": "u"},
            headers=_auth(writer_token),
        ).get_json()
        resp = inv_client.patch(
            f"{_base(project_id)}/articles/{art['id']}",
            json={"name": "Parpaing 20", "unit": "u", "quantity": "-0"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["quantity"] == 0
        assert str(body["quantity"]) != "-0.0"


class TestReorder:
    def _articles(self, client, token, project_id, poste_id):
        tree = client.get(_base(project_id), headers=_auth(token)).get_json()
        poste = next(p for p in tree["postes"] if p["id"] == poste_id)
        return [a["name"] for a in poste["articles"]]

    def test_drop_between_two_neighbours_lands_strictly_between_them(
        self, inv_client, writer_token, reader_token, project_id, poste
    ):
        made = []
        for name in ("A", "B", "C"):
            made.append(
                inv_client.post(
                    f"{_base(project_id)}/postes/{poste['id']}/articles",
                    json={"name": name, "quantity": "1", "unit": "u"},
                    headers=_auth(writer_token),
                ).get_json()
            )
        a, b, c = made

        resp = inv_client.post(
            f"{_base(project_id)}/articles/{c['id']}/reorder",
            json={"before_id": a["id"], "after_id": b["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert a["position"] < resp.get_json()["position"] < b["position"]
        assert self._articles(inv_client, reader_token, project_id, poste["id"]) == ["A", "C", "B"]

    def test_drop_at_head_moves_before_everything(self, inv_client, writer_token, reader_token, project_id, poste):
        made = []
        for name in ("A", "B"):
            made.append(
                inv_client.post(
                    f"{_base(project_id)}/postes/{poste['id']}/articles",
                    json={"name": name, "quantity": "1", "unit": "u"},
                    headers=_auth(writer_token),
                ).get_json()
            )
        inv_client.post(
            f"{_base(project_id)}/articles/{made[1]['id']}/reorder",
            json={"after_id": made[0]["id"]},
            headers=_auth(writer_token),
        )
        assert self._articles(inv_client, reader_token, project_id, poste["id"]) == ["B", "A"]

    def test_article_cannot_be_reordered_into_another_poste(self, inv_client, writer_token, project_id, poste):
        other = inv_client.post(
            f"{_base(project_id)}/postes", json={"name": "Plomberie"}, headers=_auth(writer_token)
        ).get_json()
        here = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Ici", "quantity": "1", "unit": "u"},
            headers=_auth(writer_token),
        ).get_json()
        there = inv_client.post(
            f"{_base(project_id)}/postes/{other['id']}/articles",
            json={"name": "Ailleurs", "quantity": "1", "unit": "u"},
            headers=_auth(writer_token),
        ).get_json()

        resp = inv_client.post(
            f"{_base(project_id)}/articles/{here['id']}/reorder",
            json={"before_id": there["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400


class TestPosteProgress:
    def test_a_new_poste_starts_as_todo_without_a_note(self, poste):
        assert poste["status"] == "todo"
        assert poste["progress_note"] is None
        assert poste["progress_at"] is None

    def test_status_and_note_are_saved_and_listed(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.patch(
            f"{_base(project_id)}/postes/{poste['id']}",
            json={"status": "doing", "progress_note": "Đã chọn mẫu, chờ báo giá"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)
        body = resp.get_json()
        assert body["status"] == "doing"
        assert body["progress_note"] == "Đã chọn mẫu, chờ báo giá"
        assert body["progress_at"] is not None
        assert body["name"] == "Lumière"
        tree = inv_client.get(_base(project_id), headers=_auth(writer_token)).get_json()
        listed = next(p for p in tree["postes"] if p["id"] == poste["id"])
        assert listed["status"] == "doing"
        assert listed["progress_note"] == "Đã chọn mẫu, chờ báo giá"

    def test_renaming_keeps_the_progress(self, inv_client, writer_token, project_id, poste):
        url = f"{_base(project_id)}/postes/{poste['id']}"
        inv_client.patch(url, json={"status": "wait"}, headers=_auth(writer_token))
        resp = inv_client.patch(url, json={"name": "Éclairage"}, headers=_auth(writer_token))
        assert resp.get_json()["status"] == "wait"

    def test_an_unknown_status_is_rejected(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.patch(
            f"{_base(project_id)}/postes/{poste['id']}",
            json={"status": "paused"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_a_reader_cannot_change_the_progress(self, inv_client, reader_token, project_id, poste):
        resp = inv_client.patch(
            f"{_base(project_id)}/postes/{poste['id']}",
            json={"status": "done"},
            headers=_auth(reader_token),
        )
        assert resp.status_code == 403


class TestPatchDoesNotDropFields:
    def test_patching_only_the_note_keeps_every_other_field(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        resp = inv_client.patch(
            f"{_base(project_id)}/articles/{article['id']}",
            json={"note": "prévoir 2 de rab"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["name"] == "Spot encastré"
        assert body["quantity"] == 12.0
        assert body["unit"] == "u"
        assert body["note"] == "prévoir 2 de rab"

    def test_quote_price_round_trips_at_stored_precision(self, inv_client, writer_token, project_id, article):
        """A TTC-entered price is stored with 4 decimals; reading it back must not round it to cents."""
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "Leroy", "9.9917")
        assert quote["unit_price_ht"] == 9.9917
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"note": "only the note", "unit_price_ht": str(quote["unit_price_ht"])},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert resp.get_json()["unit_price_ht"] == 9.9917

    def test_patching_only_the_price_keeps_the_supplier(self, inv_client, writer_token, project_id, article):
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "Point P", "12.40")
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"unit_price_ht": "11.00"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["supplier_name"] == "Point P"
        assert body["unit_price_ht"] == 11.00
        assert body["tva_rate"] == 20.0


class TestPosteStores:
    """Where to go and buy — shops belong to the project and prices point at them.

    Names are unique per project, so each test here uses its own shop names:
    the app fixture is module-scoped and every test shares one project.
    """

    def test_a_project_holds_several_shops_in_order(self, inv_client, writer_token, reader_token, project_id):
        for name, addr in [
            ("Leroy Merlin Ivry", "45 av de Verdun, 94200 Ivry-sur-Seine"),
            ("Point P Vitry", "12 rue Charles Fourier, 94400 Vitry"),
            ("Rexel Paris 13", None),
        ]:
            body = {"name": name}
            if addr:
                body["address"] = addr
            resp = inv_client.post(
                f"{_base(project_id)}/stores",
                json=body,
                headers=_auth(writer_token),
            )
            assert resp.status_code == 201, resp.get_data(as_text=True)

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        # Module-scoped app fixture: sibling tests share the project, so filter.
        mine = ["Leroy Merlin Ivry", "Point P Vitry", "Rexel Paris 13"]
        assert [s["name"] for s in tree["stores"] if s["name"] in mine] == mine
        by_name = {s["name"]: s for s in tree["stores"]}
        assert by_name["Leroy Merlin Ivry"]["address"] == "45 av de Verdun, 94200 Ivry-sur-Seine"
        assert by_name["Rexel Paris 13"]["address"] is None

    def test_a_new_poste_carries_no_shop_of_its_own(self, inv_client, writer_token, reader_token, project_id):
        """Shops live on the project now; a poste never owns its own list."""
        created = inv_client.post(
            f"{_base(project_id)}/postes", json={"name": "Plomberie"}, headers=_auth(writer_token)
        ).get_json()
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        target = next(p for p in tree["postes"] if p["id"] == created["id"])
        assert "stores" not in target
        assert isinstance(tree["stores"], list)

    def test_the_same_shop_name_cannot_be_entered_twice(self, inv_client, writer_token, project_id):
        """Two spellings of one shop would split its basket, so the second is refused."""
        first = inv_client.post(
            f"{_base(project_id)}/stores", json={"name": "Brico Dépôt Créteil"}, headers=_auth(writer_token)
        )
        assert first.status_code == 201
        again = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "  brico dépôt créteil "},
            headers=_auth(writer_token),
        )
        assert again.status_code == 409

    def test_the_deprecated_poste_scoped_create_still_works(
        self, inv_client, writer_token, reader_token, project_id, poste
    ):
        """Backend and frontend deploy in parallel; the old path must not 404."""
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/stores",
            json={"name": "Weldom Legacy"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201
        assert resp.get_json()["project_id"] == project_id
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert "Weldom Legacy" in [s["name"] for s in tree["stores"]]

    def test_shop_can_be_renamed_without_losing_its_address(self, inv_client, writer_token, project_id, poste):
        store = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Castorama Rename", "address": "45 av de Verdun"},
            headers=_auth(writer_token),
        ).get_json()
        resp = inv_client.patch(
            f"{_base(project_id)}/stores/{store['id']}",
            json={"name": "Castorama Ivry"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["name"] == "Castorama Ivry"
        # The field-drop landmine: an omitted field must survive the PATCH.
        assert body["address"] == "45 av de Verdun"

    def test_address_can_be_cleared_explicitly(self, inv_client, writer_token, project_id, poste):
        store = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Rexel", "address": "à confirmer"},
            headers=_auth(writer_token),
        ).get_json()
        resp = inv_client.patch(
            f"{_base(project_id)}/stores/{store['id']}",
            json={"address": None},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert resp.get_json()["address"] is None

    def test_deleting_a_shop_leaves_the_others(self, inv_client, writer_token, reader_token, project_id):
        a = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Shop A"},
            headers=_auth(writer_token),
        ).get_json()
        inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Shop B"},
            headers=_auth(writer_token),
        )
        assert (
            inv_client.delete(f"{_base(project_id)}/stores/{a['id']}", headers=_auth(writer_token)).status_code == 204
        )
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        names = [s["name"] for s in tree["stores"]]
        assert "Shop B" in names and "Shop A" not in names

    def test_deleting_a_poste_leaves_the_project_shops_alone(self, inv_client, writer_token, project_id):
        """Shops outlive the sections that shopped there — they are project-level."""
        created = inv_client.post(
            f"{_base(project_id)}/postes", json={"name": "Sol"}, headers=_auth(writer_token)
        ).get_json()
        store = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Saint Maclou"},
            headers=_auth(writer_token),
        ).get_json()
        inv_client.delete(f"{_base(project_id)}/postes/{created['id']}", headers=_auth(writer_token))
        resp = inv_client.patch(
            f"{_base(project_id)}/stores/{store['id']}",
            json={"address": "still here"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200

    def test_blank_shop_name_is_rejected(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "   "},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400

    def test_overlong_shop_name_is_rejected(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "x" * 161},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_website_is_saved_and_returned_in_the_tree(self, inv_client, writer_token, reader_token, project_id, poste):
        created = inv_client.post(
            f"{_base(project_id)}/stores",
            json={
                "name": "Leroy Merlin Website Test",
                "address": "45 av de Verdun",
                "website_url": "https://www.leroymerlin.fr/magasin/ivry",
            },
            headers=_auth(writer_token),
        ).get_json()
        assert created["website_url"] == "https://www.leroymerlin.fr/magasin/ivry"

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        store = next(s for s in tree["stores"] if s["id"] == created["id"])
        assert store["website_url"] == "https://www.leroymerlin.fr/magasin/ivry"

    def test_website_is_optional(self, inv_client, writer_token, project_id):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Rexel Optional Website"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201
        assert resp.get_json()["website_url"] is None

    def test_patching_only_the_website_keeps_name_and_address(self, inv_client, writer_token, project_id, poste):
        store = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Point P", "address": "12 rue Charles Fourier"},
            headers=_auth(writer_token),
        ).get_json()
        resp = inv_client.patch(
            f"{_base(project_id)}/stores/{store['id']}",
            json={"website_url": "https://www.pointp.fr"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["website_url"] == "https://www.pointp.fr"
        # The field-drop landmine: omitted fields must survive the PATCH.
        assert body["name"] == "Point P"
        assert body["address"] == "12 rue Charles Fourier"

    def test_website_can_be_cleared_explicitly(self, inv_client, writer_token, project_id, poste):
        store = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Brico", "website_url": "https://example.com"},
            headers=_auth(writer_token),
        ).get_json()
        resp = inv_client.patch(
            f"{_base(project_id)}/stores/{store['id']}",
            json={"website_url": None},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert resp.get_json()["website_url"] is None

    def test_blank_website_is_normalised_to_null(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Castorama", "website_url": "   "},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201
        assert resp.get_json()["website_url"] is None

    def test_overlong_website_is_rejected(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Shop", "website_url": "https://x.fr/" + "a" * 500},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_blank_address_is_normalised_to_null(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Brico Dépôt", "address": "   "},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201
        assert resp.get_json()["address"] is None

    def test_read_only_member_cannot_add_a_shop(self, inv_client, reader_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Leroy Merlin"},
            headers=_auth(reader_token),
        )
        assert resp.status_code == 403

    def test_unknown_shop_is_404(self, inv_client, writer_token, project_id):
        resp = inv_client.patch(
            f"{_base(project_id)}/stores/{uuid.uuid4()}",
            json={"name": "x"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404


class _FakeImageStorage:
    """In-memory stand-in for the S3 adapter: same three methods, a dict inside."""

    def __init__(self) -> None:
        self.objects: dict = {}

    def put(self, key, fileobj, content_type):
        self.objects[key] = (fileobj.read(), content_type)

    def get_stream(self, key):
        import io

        raw, ct = self.objects[key]
        return io.BytesIO(raw), len(raw), ct

    @staticmethod
    def build_key(article_id):
        return f"chiffrage-articles/{article_id}/image"


_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestArticleImage:
    """Photos for the things to buy."""

    @pytest.fixture(autouse=True)
    def fake_storage(self, invitation_app):
        """Swap the S3 adapter for an in-memory one, restoring it afterwards."""
        from wiring import get_container

        with invitation_app.app_context():
            c = get_container()
            original = c.chiffrage_image_storage
            fake = _FakeImageStorage()
            c.chiffrage_image_storage = fake
            c.upload_chiffrage_article_image_usecase._storage = fake
            c.set_chiffrage_article_image_from_url_usecase._storage = fake
            c.get_chiffrage_article_image_usecase._storage = fake
            yield fake
            c.chiffrage_image_storage = original
            c.upload_chiffrage_article_image_usecase._storage = original
            c.set_chiffrage_article_image_from_url_usecase._storage = original
            c.get_chiffrage_article_image_usecase._storage = original

    def _upload(self, inv_client, token, project_id, article_id, data=_PNG, ct="image/png"):
        import io

        return inv_client.post(
            f"{_base(project_id)}/articles/{article_id}/image",
            data={"image": (io.BytesIO(data), "photo.png", ct)},
            content_type="multipart/form-data",
            headers=_auth(token),
        )

    def test_uploaded_photo_is_stored_and_streamed_back(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        assert self._upload(inv_client, writer_token, project_id, article["id"]).status_code == 201

        resp = inv_client.get(f"{_base(project_id)}/articles/{article['id']}/image", headers=_auth(reader_token))
        assert resp.status_code == 200
        assert resp.data == _PNG
        # User-supplied bytes must never be sniffed into something renderable.
        assert resp.headers["X-Content-Type-Options"] == "nosniff"

    def test_tree_points_at_the_article_own_image(self, inv_client, writer_token, reader_token, project_id, article):
        self._upload(inv_client, writer_token, project_id, article["id"])
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        found = _article_in_tree(tree, article["id"])
        assert found["image_ref"] == {"kind": "article", "id": article["id"]}

    def test_article_without_a_photo_has_no_image_ref(self, inv_client, reader_token, project_id, article):
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, article["id"])["image_ref"] is None

    def test_missing_image_is_404_not_500(self, inv_client, reader_token, project_id, article):
        resp = inv_client.get(f"{_base(project_id)}/articles/{article['id']}/image", headers=_auth(reader_token))
        assert resp.status_code == 404

    def test_photo_can_be_detached(self, inv_client, writer_token, reader_token, project_id, article):
        self._upload(inv_client, writer_token, project_id, article["id"])
        assert (
            inv_client.delete(
                f"{_base(project_id)}/articles/{article['id']}/image", headers=_auth(writer_token)
            ).status_code
            == 204
        )
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, article["id"])["image_ref"] is None

    def test_non_image_upload_is_rejected(self, inv_client, writer_token, project_id, article):
        resp = self._upload(inv_client, writer_token, project_id, article["id"], b"%PDF-1.4", "application/pdf")
        assert resp.status_code == 415

    def test_non_image_bytes_labelled_as_png_are_rejected(
        self, inv_client, writer_token, project_id, article, fake_storage
    ):
        html = b"<!doctype html><html><body><script>alert(1)</script>"
        resp = self._upload(inv_client, writer_token, project_id, article["id"], html, "image/png")
        assert resp.status_code == 415
        assert fake_storage.objects == {}

    def test_photo_is_stored_under_the_type_its_bytes_are(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"x" * 16
        assert self._upload(inv_client, writer_token, project_id, article["id"], jpeg, "image/png").status_code == 201
        resp = inv_client.get(f"{_base(project_id)}/articles/{article['id']}/image", headers=_auth(reader_token))
        assert resp.data == jpeg
        assert resp.headers["Content-Type"] == "image/jpeg"

    def test_missing_multipart_field_is_422(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/image",
            data={},
            content_type="multipart/form-data",
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_read_only_member_cannot_upload(self, inv_client, reader_token, project_id, article):
        assert self._upload(inv_client, reader_token, project_id, article["id"]).status_code == 403

    def test_image_from_url_refuses_a_host_off_the_allowlist(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/image-from-url",
            json={"url": "https://evil.example.com/x.png"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400

    def test_image_from_url_refuses_plain_http(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/image-from-url",
            json={"url": "http://media.adeo.com/x.png"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400

    def test_image_from_url_refuses_a_link_local_address(self, inv_client, writer_token, project_id, article):
        # The classic SSRF target — must not be reachable through this endpoint.
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/image-from-url",
            json={"url": "https://169.254.169.254/latest/meta-data/"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400

    def test_image_from_url_stores_an_allowlisted_image(
        self, inv_client, writer_token, reader_token, project_id, article, monkeypatch
    ):
        import httpx

        class _Resp:
            status_code = 200
            content = _PNG
            headers = {"content-type": "image/png"}

        monkeypatch.setattr(httpx, "get", lambda *a, **kw: _Resp())
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/image-from-url",
            json={"url": "https://media.adeo.com/some/product.png"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)

        got = inv_client.get(f"{_base(project_id)}/articles/{article['id']}/image", headers=_auth(reader_token))
        assert got.status_code == 200 and got.data == _PNG

    def test_cross_project_article_image_is_404(self, inv_client, writer_token, chiffrage_world, project_id, article):
        other = chiffrage_world["other_project_id"]
        resp = self._upload(inv_client, writer_token, other, article["id"])
        assert resp.status_code == 404


class TestRooms:
    """The chantier's pièces: declared once, reused by every poste."""

    def _room(self, inv_client, token, project_id, name):
        return inv_client.post(f"{_base(project_id)}/rooms", json={"name": name}, headers=_auth(token))

    def test_rooms_are_listed_in_declared_order(self, inv_client, writer_token, reader_token, project_id):
        for n in ("Salon", "Cuisine", "Chambre 1"):
            assert self._room(inv_client, writer_token, project_id, n).status_code == 201
        rooms = inv_client.get(f"{_base(project_id)}/rooms", headers=_auth(reader_token)).get_json()
        names = [r["name"] for r in rooms]
        assert names[:3] == ["Salon", "Cuisine", "Chambre 1"]

    def test_duplicate_room_name_is_rejected(self, inv_client, writer_token, project_id):
        self._room(inv_client, writer_token, project_id, "Garage")
        assert self._room(inv_client, writer_token, project_id, "Garage").status_code == 409

    def test_room_names_differing_only_in_case_are_duplicates(self, inv_client, writer_token, project_id):
        """Same rule as shop names: 'buanderie' is the room 'Buanderie' again."""
        assert self._room(inv_client, writer_token, project_id, "Buanderie").status_code == 201
        assert self._room(inv_client, writer_token, project_id, "buanderie").status_code == 409

        dressing = self._room(inv_client, writer_token, project_id, "Dressing").get_json()
        rename = f"{_base(project_id)}/rooms/{dressing['id']}"
        resp = inv_client.patch(rename, json={"name": "BUANDERIE"}, headers=_auth(writer_token))
        assert resp.status_code == 409
        # Re-casing a room's own name is not a clash with itself.
        assert inv_client.patch(rename, json={"name": "DRESSING"}, headers=_auth(writer_token)).status_code == 200

    def test_blank_room_name_is_rejected(self, inv_client, writer_token, project_id):
        # Rejected by the schema (strip + min_length), so 422 rather than 400.
        assert self._room(inv_client, writer_token, project_id, "   ").status_code == 422

    def test_room_is_shared_across_postes(self, inv_client, writer_token, reader_token, project_id, poste):
        room = self._room(inv_client, writer_token, project_id, "Salle de bain").get_json()
        other = inv_client.post(
            f"{_base(project_id)}/postes", json={"name": "Peinture"}, headers=_auth(writer_token)
        ).get_json()
        # The same room id is attachable from two different postes.
        for target in (poste["id"], other["id"]):
            resp = inv_client.post(
                f"{_base(project_id)}/postes/{target}/articles",
                json={"name": "Item", "quantity": "1", "unit": "u", "room_id": room["id"]},
                headers=_auth(writer_token),
            )
            assert resp.status_code == 201, resp.get_data(as_text=True)
            assert resp.get_json()["room_id"] == room["id"]

    def test_article_can_be_created_without_a_room(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Divers", "quantity": "1", "unit": "u"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201
        assert resp.get_json()["room_id"] is None

    def test_article_can_be_moved_to_another_room(self, inv_client, writer_token, project_id, poste):
        a = self._room(inv_client, writer_token, project_id, "Entrée").get_json()
        b = self._room(inv_client, writer_token, project_id, "Couloir").get_json()
        art = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Spot", "quantity": "2", "unit": "u", "room_id": a["id"]},
            headers=_auth(writer_token),
        ).get_json()
        resp = inv_client.patch(
            f"{_base(project_id)}/articles/{art['id']}",
            json={"room_id": b["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["room_id"] == b["id"]
        # The field-drop landmine: the rest of the line survives the move.
        assert body["name"] == "Spot" and body["quantity"] == 2.0

    def test_renaming_a_room_keeps_its_articles(self, inv_client, writer_token, reader_token, project_id, poste):
        room = self._room(inv_client, writer_token, project_id, "Sejour").get_json()
        art = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Applique", "quantity": "1", "unit": "u", "room_id": room["id"]},
            headers=_auth(writer_token),
        ).get_json()
        assert (
            inv_client.patch(
                f"{_base(project_id)}/rooms/{room['id']}",
                json={"name": "Séjour"},
                headers=_auth(writer_token),
            ).status_code
            == 200
        )
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        # Articles hold the id, so a rename does not detach them.
        assert _article_in_tree(tree, art["id"])["room_id"] == room["id"]
        assert any(r["name"] == "Séjour" for r in tree["rooms"])

    def test_deleting_a_room_keeps_its_articles_as_unassigned(
        self, inv_client, writer_token, reader_token, project_id, poste
    ):
        room = self._room(inv_client, writer_token, project_id, "Cellier").get_json()
        art = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Étagère", "quantity": "1", "unit": "u", "room_id": room["id"]},
            headers=_auth(writer_token),
        ).get_json()
        assert (
            inv_client.delete(f"{_base(project_id)}/rooms/{room['id']}", headers=_auth(writer_token)).status_code == 204
        )
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        found = _article_in_tree(tree, art["id"])
        # The item survives the room it was planned for.
        assert found is not None and found["room_id"] is None

    def test_room_of_another_project_cannot_be_attached(
        self, inv_client, writer_token, chiffrage_world, project_id, poste
    ):
        other = chiffrage_world["other_project_id"]
        foreign = inv_client.post(
            f"/api/v1/projects/{other}/chiffrage/rooms",
            json={"name": "Salon"},
            headers=_auth(writer_token),
        )
        if foreign.status_code != 201:
            pytest.skip("writer has no access to the sibling project")
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "X", "quantity": "1", "unit": "u", "room_id": foreign.get_json()["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

    def test_read_only_member_cannot_declare_a_room(self, inv_client, reader_token, project_id):
        assert self._room(inv_client, reader_token, project_id, "Bureau").status_code == 403

    def test_per_room_subtotals_add_up_to_the_poste_subtotal(
        self, inv_client, writer_token, reader_token, project_id, poste
    ):
        r1 = self._room(inv_client, writer_token, project_id, "Salon TV").get_json()
        r2 = self._room(inv_client, writer_token, project_id, "Cuisine B").get_json()
        for room, qty, price in ((r1, "2", "10.00"), (r2, "3", "20.00")):
            art = inv_client.post(
                f"{_base(project_id)}/postes/{poste['id']}/articles",
                json={"name": "Item", "quantity": qty, "unit": "u", "room_id": room["id"]},
                headers=_auth(writer_token),
            ).get_json()
            _add_quote(inv_client, writer_token, project_id, art["id"], "LM", price)

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        target = next(p for p in tree["postes"] if p["id"] == poste["id"])
        subs = {s["room_id"]: s for s in target["room_subtotals"]}
        assert subs[r1["id"]]["subtotal_ht"] == 20.0
        assert subs[r2["id"]]["subtotal_ht"] == 60.0
        # The invariant that matters: rooms partition the poste exactly.
        assert round(sum(s["subtotal_ht"] for s in target["room_subtotals"]), 2) == target["subtotal_ht"]


class TestValidationAndAuthorization:
    def test_quote_without_any_supplier_is_rejected(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"unit_price_ht": "9.99"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_negative_quantity_is_rejected(self, inv_client, writer_token, project_id, poste):
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Nope", "quantity": "-1"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_blank_poste_name_is_rejected(self, inv_client, writer_token, project_id):
        resp = inv_client.post(f"{_base(project_id)}/postes", json={"name": "   "}, headers=_auth(writer_token))
        assert resp.status_code == 400

    def test_read_only_member_cannot_create_a_poste(self, inv_client, reader_token, project_id):
        resp = inv_client.post(f"{_base(project_id)}/postes", json={"name": "Nope"}, headers=_auth(reader_token))
        assert resp.status_code == 403

    def test_read_only_member_can_read_the_tree(self, inv_client, reader_token, project_id):
        assert inv_client.get(_base(project_id), headers=_auth(reader_token)).status_code == 200

    def test_anonymous_request_is_rejected(self, inv_client, project_id):
        assert inv_client.get(_base(project_id)).status_code == 401

    def test_unknown_poste_is_404(self, inv_client, writer_token, project_id):
        resp = inv_client.patch(
            f"{_base(project_id)}/postes/{uuid.uuid4()}", json={"name": "x"}, headers=_auth(writer_token)
        )
        assert resp.status_code == 404


class TestCrossProjectIsolation:
    def test_store_of_another_project_is_not_reachable(
        self, inv_client, writer_token, chiffrage_world, project_id, poste
    ):
        """A valid store id under the wrong project must 404, never mutate."""
        store = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Isolation Test Shop", "address": "45 av de Verdun"},
            headers=_auth(writer_token),
        ).get_json()
        other_project = chiffrage_world["other_project_id"]

        resp = inv_client.patch(
            f"/api/v1/projects/{other_project}/chiffrage/stores/{store['id']}",
            json={"name": "hijacked"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

        resp = inv_client.delete(
            f"/api/v1/projects/{other_project}/chiffrage/stores/{store['id']}",
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

        tree = inv_client.get(_base(project_id), headers=_auth(writer_token)).get_json()
        assert "hijacked" not in [s["name"] for s in tree["stores"]]
        assert store["name"] in [s["name"] for s in tree["stores"]]

    def test_article_of_another_project_is_not_reachable(
        self, inv_client, writer_token, chiffrage_world, project_id, article
    ):
        """A valid id under the wrong project must 404, never mutate."""
        other_project = chiffrage_world["other_project_id"]
        resp = inv_client.patch(
            f"/api/v1/projects/{other_project}/chiffrage/articles/{article['id']}",
            json={"name": "hijacked"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

        tree = inv_client.get(_base(project_id), headers=_auth(writer_token)).get_json()
        assert _article_in_tree(tree, article["id"])["name"] == "Spot encastré"


class TestPosteLifecycle:
    def test_poste_can_be_renamed_and_its_note_cleared(self, inv_client, writer_token, project_id, poste):
        renamed = inv_client.patch(
            f"{_base(project_id)}/postes/{poste['id']}",
            json={"name": "Éclairage", "note": "RDC uniquement"},
            headers=_auth(writer_token),
        )
        assert renamed.status_code == 200
        assert renamed.get_json()["name"] == "Éclairage"
        assert renamed.get_json()["note"] == "RDC uniquement"

        cleared = inv_client.patch(
            f"{_base(project_id)}/postes/{poste['id']}",
            json={"note": None},
            headers=_auth(writer_token),
        )
        assert cleared.status_code == 200
        assert cleared.get_json()["note"] is None
        assert cleared.get_json()["name"] == "Éclairage", "clearing the note must not drop the name"

    def test_deleting_a_poste_removes_its_articles_and_quotes(
        self, inv_client, writer_token, reader_token, project_id, poste, article
    ):
        _add_quote(inv_client, writer_token, project_id, article["id"], "Leroy Merlin", "10.75")

        resp = inv_client.delete(f"{_base(project_id)}/postes/{poste['id']}", headers=_auth(writer_token))
        assert resp.status_code == 204

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert all(p["id"] != poste["id"] for p in tree["postes"])
        with pytest.raises(AssertionError):
            _article_in_tree(tree, article["id"])

    def test_postes_are_created_in_order_and_can_be_reordered(self, inv_client, writer_token, reader_token, project_id):
        made = []
        for name in ("Lot 1", "Lot 2", "Lot 3"):
            made.append(
                inv_client.post(
                    f"{_base(project_id)}/postes", json={"name": name}, headers=_auth(writer_token)
                ).get_json()
            )
        first, second, third = made
        assert first["position"] < second["position"] < third["position"]

        resp = inv_client.post(
            f"{_base(project_id)}/postes/{third['id']}/reorder",
            json={"before_id": first["id"], "after_id": second["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert first["position"] < resp.get_json()["position"] < second["position"]

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        names = [p["name"] for p in tree["postes"] if p["name"].startswith("Lot ")]
        assert names == ["Lot 1", "Lot 3", "Lot 2"]

    def test_reordering_a_poste_of_another_project_is_404(
        self, inv_client, writer_token, chiffrage_world, project_id, poste
    ):
        resp = inv_client.post(
            f"/api/v1/projects/{chiffrage_world['other_project_id']}/chiffrage/postes/{poste['id']}/reorder",
            json={},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

    def test_over_long_poste_name_is_rejected(self, inv_client, writer_token, project_id):
        resp = inv_client.post(f"{_base(project_id)}/postes", json={"name": "x" * 121}, headers=_auth(writer_token))
        assert resp.status_code == 422


class TestQuoteValidationEdges:
    def test_vat_rate_above_100_is_rejected(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"supplier_name": "S", "unit_price_ht": "10", "tva_rate": "120"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_negative_price_is_rejected(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"supplier_name": "S", "unit_price_ht": "-1"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_clearing_the_supplier_name_of_a_free_text_quote_is_rejected(
        self, inv_client, writer_token, project_id, article
    ):
        """A quote must always identify its fournisseur somehow."""
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "Point P", "12.40")
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"supplier_name": None},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400

    def test_deleting_an_article_removes_its_quotes(self, inv_client, writer_token, reader_token, project_id, article):
        _add_quote(inv_client, writer_token, project_id, article["id"], "S", "10.00")
        resp = inv_client.delete(f"{_base(project_id)}/articles/{article['id']}", headers=_auth(writer_token))
        assert resp.status_code == 204
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        with pytest.raises(AssertionError):
            _article_in_tree(tree, article["id"])

    def test_unknown_quote_is_404(self, inv_client, writer_token, project_id):
        resp = inv_client.post(f"{_base(project_id)}/quotes/{uuid.uuid4()}/select", headers=_auth(writer_token))
        assert resp.status_code == 404

    def test_unknown_custom_unit_delete_is_404(self, inv_client, writer_token, project_id):
        resp = inv_client.delete(f"{_base(project_id)}/units/{uuid.uuid4()}", headers=_auth(writer_token))
        assert resp.status_code == 404


class TestPosteReorderEdges:
    """The three degenerate drop targets: head, tail, and empty payload."""

    @pytest.fixture
    def three_postes(self, inv_client, writer_token, project_id):
        made = []
        for name in ("P1", "P2", "P3"):
            made.append(
                inv_client.post(
                    f"{_base(project_id)}/postes", json={"name": name}, headers=_auth(writer_token)
                ).get_json()
            )
        return made

    def test_only_after_id_moves_above_that_neighbour(self, inv_client, writer_token, project_id, three_postes):
        first, _, third = three_postes
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{third['id']}/reorder",
            json={"after_id": first["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert resp.get_json()["position"] < first["position"]

    def test_only_before_id_moves_below_that_neighbour(self, inv_client, writer_token, project_id, three_postes):
        first, _, third = three_postes
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{first['id']}/reorder",
            json={"before_id": third["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert resp.get_json()["position"] > third["position"]

    def test_no_neighbours_appends_to_the_end(self, inv_client, writer_token, project_id, three_postes):
        first, _, third = three_postes
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{first['id']}/reorder", json={}, headers=_auth(writer_token)
        )
        assert resp.status_code == 200
        assert resp.get_json()["position"] > third["position"]

    def test_article_reorder_with_no_neighbours_appends_within_its_poste(
        self, inv_client, writer_token, project_id, poste
    ):
        made = []
        for name in ("A", "B"):
            made.append(
                inv_client.post(
                    f"{_base(project_id)}/postes/{poste['id']}/articles",
                    json={"name": name, "quantity": "1", "unit": "u"},
                    headers=_auth(writer_token),
                ).get_json()
            )
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{made[0]['id']}/reorder", json={}, headers=_auth(writer_token)
        )
        assert resp.status_code == 200
        assert resp.get_json()["position"] > made[1]["position"]


class TestPricesByShop:
    """A price points at one of the project's shops, and shops get compared."""

    def _shop(self, inv_client, writer_token, project_id, name):
        return inv_client.post(
            f"{_base(project_id)}/stores", json={"name": name}, headers=_auth(writer_token)
        ).get_json()

    def test_a_price_records_the_shop_it_came_from(self, inv_client, writer_token, project_id, article):
        shop = self._shop(inv_client, writer_token, project_id, "Shop For Price Link")
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"store_id": shop["id"], "unit_price_ht": "10.00", "tva_rate": "20"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        assert resp.get_json()["store_id"] == shop["id"]

    def test_a_shop_from_another_project_is_refused(
        self, inv_client, writer_token, chiffrage_world, project_id, article
    ):
        """A foreign shop would silently pollute this project's comparison."""
        other = chiffrage_world["other_project_id"]
        foreign = inv_client.post(
            f"{_base(other)}/stores", json={"name": "Foreign Shop"}, headers=_auth(writer_token)
        ).get_json()
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"store_id": foreign["id"], "unit_price_ht": "10.00"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

    def test_a_price_still_needs_to_say_where_it_came_from(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"unit_price_ht": "10.00"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422

    def test_deleting_a_shop_keeps_the_prices_recorded_there(
        self, inv_client, writer_token, reader_token, project_id, poste
    ):
        """ON DELETE SET NULL: losing a shop must never lose the costing work."""
        shop = self._shop(inv_client, writer_token, project_id, "Shop To Delete")
        art = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Survivor", "quantity": "1"},
            headers=_auth(writer_token),
        ).get_json()
        inv_client.post(
            f"{_base(project_id)}/articles/{art['id']}/quotes",
            json={"store_id": shop["id"], "supplier_name": "Shop To Delete", "unit_price_ht": "10.00"},
            headers=_auth(writer_token),
        )
        assert (
            inv_client.delete(f"{_base(project_id)}/stores/{shop['id']}", headers=_auth(writer_token)).status_code
            == 204
        )

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        target = next(a for p in tree["postes"] for a in p["articles"] if a["id"] == art["id"])
        assert len(target["quotes"]) == 1
        assert target["quotes"][0]["store_id"] is None
        assert target["quotes"][0]["supplier_name"] == "Shop To Delete"

    def test_the_tree_compares_shops_and_flags_incomplete_coverage(
        self, inv_client, writer_token, reader_token, project_id
    ):
        cheap = self._shop(inv_client, writer_token, project_id, "Cheap Partial Shop")
        full = self._shop(inv_client, writer_token, project_id, "Complete Shop")
        section = inv_client.post(
            f"{_base(project_id)}/postes", json={"name": "Comparison Section"}, headers=_auth(writer_token)
        ).get_json()
        made = []
        for name in ("A", "B"):
            made.append(
                inv_client.post(
                    f"{_base(project_id)}/postes/{section['id']}/articles",
                    json={"name": name, "quantity": "1"},
                    headers=_auth(writer_token),
                ).get_json()
            )
        # Cheap prices only the first item; Complete prices both, dearer.
        inv_client.post(
            f"{_base(project_id)}/articles/{made[0]['id']}/quotes",
            json={"store_id": cheap["id"], "unit_price_ht": "1.00"},
            headers=_auth(writer_token),
        )
        for art in made:
            inv_client.post(
                f"{_base(project_id)}/articles/{art['id']}/quotes",
                json={"store_id": full["id"], "unit_price_ht": "50.00"},
                headers=_auth(writer_token),
            )

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        section_tree = next(p for p in tree["postes"] if p["id"] == section["id"])
        baskets = {b["store_id"]: b for b in section_tree["store_baskets"]}

        assert baskets[cheap["id"]]["covers_all"] is False
        assert baskets[cheap["id"]]["priced_article_count"] == 1
        assert baskets[cheap["id"]]["missing_article_ids"] == [made[1]["id"]]
        assert baskets[full["id"]]["covers_all"] is True
        assert baskets[full["id"]]["basket_ht"] == 100.0
        # The cheaper but incomplete shop must not head the list.
        assert section_tree["store_baskets"][0]["store_id"] == full["id"]


class TestMalformedIds:
    @pytest.mark.parametrize(
        "method,path",
        [
            ("post", "quotes/not-a-uuid/select"),
            ("patch", "quotes/not-a-uuid"),
            ("delete", "quotes/not-a-uuid"),
            ("patch", "articles/xyz"),
            ("delete", "articles/xyz"),
            ("patch", "postes/xyz"),
            ("delete", "postes/xyz"),
            ("patch", "rooms/xyz"),
            ("delete", "units/xyz"),
        ],
    )
    def test_malformed_id_is_a_json_404(self, inv_client, writer_token, project_id, method, path):
        resp = getattr(inv_client, method)(f"{_base(project_id)}/{path}", json={}, headers=_auth(writer_token))
        assert resp.status_code == 404
        assert resp.is_json

    def test_quote_without_supplier_says_why(self, inv_client, writer_token, project_id, article):
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"unit_price_ht": "10"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422
        assert "supplier" in resp.get_json()["message"]


class TestQuantityPrecision:
    @pytest.mark.parametrize("quantity", [1.23456, "0.0001"])
    def test_more_than_three_decimals_is_refused(self, inv_client, writer_token, project_id, poste, article, quantity):
        created = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Câble", "quantity": quantity, "unit": "m"},
            headers=_auth(writer_token),
        )
        patched = inv_client.patch(
            f"{_base(project_id)}/articles/{article['id']}", json={"quantity": quantity}, headers=_auth(writer_token)
        )
        assert created.status_code == 422
        assert patched.status_code == 422

    def test_three_decimals_round_trip(self, inv_client, writer_token, project_id, poste):
        created = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "Câble", "quantity": "1.235", "unit": "m"},
            headers=_auth(writer_token),
        )
        assert created.status_code == 201
        assert float(created.get_json()["quantity"]) == 1.235


class TestQuotePrecision:
    """Price and VAT keep the column's decimals, and the saved quote says so."""

    def _tree_quote(self, client, token, project_id, article_id, quote_id):
        tree = client.get(_base(project_id), headers=_auth(token)).get_json()
        return next(q for q in _article_in_tree(tree, article_id)["quotes"] if q["id"] == quote_id)

    def test_create_returns_the_rounded_values_it_stores(self, inv_client, writer_token, project_id, article):
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "S", 1.23456, 5.555)
        assert (quote["unit_price_ht"], quote["tva_rate"]) == (1.2346, 5.56)
        stored = self._tree_quote(inv_client, writer_token, project_id, article["id"], quote["id"])
        assert (stored["unit_price_ht"], stored["tva_rate"]) == (1.2346, 5.56)

    def test_update_returns_the_rounded_values_it_stores(self, inv_client, writer_token, project_id, article):
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "S", "10")
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"unit_price_ht": 2.98765, "tva_rate": 7.777},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)
        assert (resp.get_json()["unit_price_ht"], resp.get_json()["tva_rate"]) == (2.9877, 7.78)
        stored = self._tree_quote(inv_client, writer_token, project_id, article["id"], quote["id"])
        assert (stored["unit_price_ht"], stored["tva_rate"]) == (2.9877, 7.78)


class TestShopOnlyPrices:
    """A price recorded only at a shop (the mobile app leaves the name blank) keeps the shop's name.

    Without that snapshot the price has neither a shop nor a name once the shop is
    detached, which breaks ck_chiffrage_quotes_supplier_present: deleting the shop
    (or, on Postgres, the whole project through ON DELETE SET NULL) failed with 500.
    """

    def _shop(self, client, token, project_id, name):
        resp = client.post(f"{_base(project_id)}/stores", json={"name": name}, headers=_auth(token))
        assert resp.status_code == 201, resp.get_data(as_text=True)
        return resp.get_json()

    def _shop_price(self, client, token, project_id, article_id, store_id):
        resp = client.post(
            f"{_base(project_id)}/articles/{article_id}/quotes",
            json={"unit_price_ht": "10", "tva_rate": "20", "store_id": store_id},
            headers=_auth(token),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        return resp.get_json()

    def _quote_in_tree(self, client, token, project_id, article_id, quote_id):
        tree = client.get(_base(project_id), headers=_auth(token)).get_json()
        return next(q for q in _article_in_tree(tree, article_id)["quotes"] if q["id"] == quote_id)

    def test_a_shop_only_price_takes_the_shop_name(self, inv_client, writer_token, project_id, article):
        shop = self._shop(inv_client, writer_token, project_id, "Brico Snapshot")
        quote = self._shop_price(inv_client, writer_token, project_id, article["id"], shop["id"])
        assert quote["store_id"] == shop["id"]
        assert quote["supplier_name"] == "Brico Snapshot"

    def test_deleting_the_shop_keeps_its_shop_only_prices(
        self, inv_client, writer_token, reader_token, project_id, article
    ):
        shop = self._shop(inv_client, writer_token, project_id, "Brico Temp")
        quote = self._shop_price(inv_client, writer_token, project_id, article["id"], shop["id"])

        resp = inv_client.delete(f"{_base(project_id)}/stores/{shop['id']}", headers=_auth(writer_token))
        assert resp.status_code == 204

        kept = self._quote_in_tree(inv_client, reader_token, project_id, article["id"], quote["id"])
        assert kept["store_id"] is None
        assert kept["supplier_name"] == "Brico Temp"
        assert kept["unit_price_ht"] == 10.0

    def test_deleting_a_shop_names_an_older_nameless_price(
        self, inv_client, invitation_app, writer_token, reader_token, project_id, article
    ):
        """Prices saved before the snapshot carry the shop and no name; the delete names them."""
        from sqlalchemy import update

        from app import db
        from app.infrastructure.database.models.chiffrage_quote import ChiffrageQuoteModel

        shop = self._shop(inv_client, writer_token, project_id, "Brico Legacy")
        quote = self._shop_price(inv_client, writer_token, project_id, article["id"], shop["id"])
        with invitation_app.app_context():
            db.session.execute(
                update(ChiffrageQuoteModel)
                .where(ChiffrageQuoteModel.id == uuid.UUID(quote["id"]))
                .values(supplier_name=None)
            )
            db.session.commit()

        resp = inv_client.delete(f"{_base(project_id)}/stores/{shop['id']}", headers=_auth(writer_token))
        assert resp.status_code == 204
        kept = self._quote_in_tree(inv_client, reader_token, project_id, article["id"], quote["id"])
        assert kept["supplier_name"] == "Brico Legacy"

    def test_clearing_the_name_of_a_shop_price_keeps_the_shop_name(self, inv_client, writer_token, project_id, article):
        shop = self._shop(inv_client, writer_token, project_id, "Brico Clear")
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "typed name", "10")
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"store_id": shop["id"], "supplier_name": None},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert resp.get_json()["supplier_name"] == "Brico Clear"

    def test_moving_a_price_to_another_shop_moves_the_snapshot(self, inv_client, writer_token, project_id, article):
        """The mobile edit sheet sends the old shop's snapshot back; it follows the shop, a typed name stays."""
        first = self._shop(inv_client, writer_token, project_id, "Brico First")
        second = self._shop(inv_client, writer_token, project_id, "Brico Second")
        quote = self._shop_price(inv_client, writer_token, project_id, article["id"], first["id"])
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"store_id": second["id"], "supplier_name": "Brico First"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200
        assert resp.get_json()["supplier_name"] == "Brico Second"

        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"store_id": first["id"], "supplier_name": "Typed by hand"},
            headers=_auth(writer_token),
        )
        assert resp.get_json()["supplier_name"] == "Typed by hand"

    def test_a_long_shop_name_is_cut_to_the_supplier_name_width(self, inv_client, writer_token, project_id, article):
        name = "Grande Surface " + "x" * 140
        shop = self._shop(inv_client, writer_token, project_id, name)
        quote = self._shop_price(inv_client, writer_token, project_id, article["id"], shop["id"])
        assert quote["supplier_name"] == name[:120]


class TestLibraryReferencesStayInTheCompany:
    """A price may only point at the project's own company library."""

    @pytest.fixture(scope="class")
    def library(self, invitation_app, chiffrage_world):
        from datetime import datetime, timezone

        from app import db
        from app.infrastructure.database.models import ProjectModel
        from app.infrastructure.database.models.bibliotheque_product import BibliothequeProductModel
        from app.infrastructure.database.models.bibliotheque_supplier import BibliothequeSupplierModel
        from app.infrastructure.database.models.company import CompanyModel

        with invitation_app.app_context():
            own_company = db.session.get(ProjectModel, uuid.UUID(chiffrage_world["project_id"])).company_id
            now = datetime.now(timezone.utc)
            other_company = CompanyModel(
                id=uuid.uuid4(),
                legal_name="Other Library Co",
                address="2 rue Ailleurs",
                created_by=db.session.get(ProjectModel, uuid.UUID(chiffrage_world["project_id"])).owner_id,
                created_at=now,
                updated_at=now,
            )
            db.session.add(other_company)
            db.session.flush()
            made = {}
            for key, company_id in (("own", own_company), ("other", other_company.id)):
                supplier = BibliothequeSupplierModel(company_id=company_id, name=f"Supplier {key}", slug=f"lib-{key}")
                db.session.add(supplier)
                db.session.flush()
                product = BibliothequeProductModel(
                    company_id=company_id,
                    supplier_id=supplier.id,
                    supplier_reference=f"REF-{key}",
                    name=f"Product {key}",
                    image_storage_key=f"bibliotheque/products/{key}.png",
                )
                db.session.add(product)
                db.session.flush()
                made[key] = {"supplier_id": str(supplier.id), "product_id": str(product.id)}
            db.session.commit()
            return made

    def _post_quote(self, client, token, project_id, article_id, **refs):
        return client.post(
            f"{_base(project_id)}/articles/{article_id}/quotes",
            json={"unit_price_ht": "5", "tva_rate": "20", "supplier_name": "x", **refs},
            headers=_auth(token),
        )

    def test_another_company_product_or_supplier_is_refused(
        self, inv_client, writer_token, reader_token, project_id, article, library
    ):
        foreign = library["other"]
        assert (
            self._post_quote(
                inv_client, writer_token, project_id, article["id"], library_product_id=foreign["product_id"]
            ).status_code
            == 404
        )
        assert (
            self._post_quote(
                inv_client, writer_token, project_id, article["id"], supplier_id=foreign["supplier_id"]
            ).status_code
            == 404
        )
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, article["id"])["quotes"] == []

    def test_an_unknown_library_id_is_404_not_500(self, inv_client, writer_token, project_id, article):
        for refs in ({"library_product_id": str(uuid.uuid4())}, {"supplier_id": str(uuid.uuid4())}):
            resp = self._post_quote(inv_client, writer_token, project_id, article["id"], **refs)
            assert resp.status_code == 404, refs

    def test_the_own_company_library_is_accepted_and_lends_its_image(
        self, inv_client, writer_token, reader_token, project_id, article, library
    ):
        own = library["own"]
        resp = self._post_quote(
            inv_client,
            writer_token,
            project_id,
            article["id"],
            library_product_id=own["product_id"],
            supplier_id=own["supplier_id"],
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, article["id"])["image_ref"] == {"kind": "library", "id": own["product_id"]}

    def test_patch_to_another_company_product_is_refused(self, inv_client, writer_token, project_id, article, library):
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "S", "10")
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"library_product_id": library["other"]["product_id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404
        resp = inv_client.patch(
            f"{_base(project_id)}/quotes/{quote['id']}",
            json={"library_product_id": str(uuid.uuid4())},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

    def test_the_tree_never_reveals_another_company_product(
        self, inv_client, invitation_app, writer_token, reader_token, project_id, article, library
    ):
        """A foreign link already stored (before this check existed) lends no image."""
        from sqlalchemy import update

        from app import db
        from app.infrastructure.database.models.chiffrage_quote import ChiffrageQuoteModel

        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "S", "10")
        with invitation_app.app_context():
            db.session.execute(
                update(ChiffrageQuoteModel)
                .where(ChiffrageQuoteModel.id == uuid.UUID(quote["id"]))
                .values(library_product_id=uuid.UUID(library["other"]["product_id"]))
            )
            db.session.commit()
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, article["id"])["image_ref"] is None


class TestMoveToTheTop:
    """Moving one row to the top, then another, puts the second one first.

    The head slot used to be clamped at 0, so the second move tied with the first
    and the tie (broken by creation date) left it second.
    """

    def _names(self, client, token, project_id, poste_id):
        tree = client.get(_base(project_id), headers=_auth(token)).get_json()
        return [a["name"] for a in next(p for p in tree["postes"] if p["id"] == poste_id)["articles"]]

    def _article(self, client, token, project_id, poste_id, name):
        return client.post(
            f"{_base(project_id)}/postes/{poste_id}/articles",
            json={"name": name, "quantity": "1", "unit": "u"},
            headers=_auth(token),
        ).get_json()

    def _reorder(self, client, token, url, before_id, after_id):
        resp = client.post(url, json={"before_id": before_id, "after_id": after_id}, headers=_auth(token))
        assert resp.status_code == 200, resp.get_data(as_text=True)
        return resp.get_json()

    def test_two_articles_moved_to_the_top_in_turn(self, inv_client, writer_token, reader_token, project_id, poste):
        a, b, c = (self._article(inv_client, writer_token, project_id, poste["id"], n) for n in ("A", "B", "C"))
        self._reorder(inv_client, writer_token, f"{_base(project_id)}/articles/{b['id']}/reorder", None, a["id"])
        self._reorder(inv_client, writer_token, f"{_base(project_id)}/articles/{c['id']}/reorder", None, b["id"])
        assert self._names(inv_client, reader_token, project_id, poste["id"]) == ["C", "B", "A"]

    def test_repeated_drops_into_one_gap_never_tie(self, inv_client, writer_token, reader_token, project_id, poste):
        """Halving the same gap runs out of integers; the poste is then renumbered."""
        top = self._article(inv_client, writer_token, project_id, poste["id"], "Top")
        bottom = self._article(inv_client, writer_token, project_id, poste["id"], "Bottom")
        below_top = bottom
        for i in range(12):
            moved = self._article(inv_client, writer_token, project_id, poste["id"], f"M{i}")
            self._reorder(
                inv_client,
                writer_token,
                f"{_base(project_id)}/articles/{moved['id']}/reorder",
                top["id"],
                below_top["id"],
            )
            below_top = moved
        names = self._names(inv_client, reader_token, project_id, poste["id"])
        assert names == ["Top"] + [f"M{i}" for i in reversed(range(12))] + ["Bottom"]
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        positions = [a["position"] for a in next(p for p in tree["postes"] if p["id"] == poste["id"])["articles"]]
        assert len(set(positions)) == len(positions)

    def test_two_postes_moved_to_the_top_in_turn(self, inv_client, writer_token, reader_token, project_id):
        def first_postes():
            tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
            return [p["id"] for p in tree["postes"]]

        x = inv_client.post(f"{_base(project_id)}/postes", json={"name": "X"}, headers=_auth(writer_token)).get_json()
        y = inv_client.post(f"{_base(project_id)}/postes", json={"name": "Y"}, headers=_auth(writer_token)).get_json()
        self._reorder(
            inv_client, writer_token, f"{_base(project_id)}/postes/{x['id']}/reorder", None, first_postes()[0]
        )
        self._reorder(
            inv_client, writer_token, f"{_base(project_id)}/postes/{y['id']}/reorder", None, first_postes()[0]
        )
        assert first_postes()[:2] == [y["id"], x["id"]]

    def test_two_rooms_moved_to_the_top_in_turn(self, inv_client, writer_token, reader_token, project_id):
        def rooms():
            return [
                r["id"] for r in inv_client.get(f"{_base(project_id)}/rooms", headers=_auth(reader_token)).get_json()
            ]

        made = [
            inv_client.post(f"{_base(project_id)}/rooms", json={"name": n}, headers=_auth(writer_token)).get_json()
            for n in ("Top Room X", "Top Room Y")
        ]
        x, y = made
        self._reorder(inv_client, writer_token, f"{_base(project_id)}/rooms/{x['id']}/reorder", None, rooms()[0])
        self._reorder(inv_client, writer_token, f"{_base(project_id)}/rooms/{y['id']}/reorder", None, rooms()[0])
        assert rooms()[:2] == [y["id"], x["id"]]

    def test_a_drop_between_tied_rooms_lands_between_them(self, inv_client, writer_token, reader_token, project_id):
        """Rows already tied by the old clamp are separated by the renumbering."""
        made = [
            inv_client.post(f"{_base(project_id)}/rooms", json={"name": n}, headers=_auth(writer_token)).get_json()
            for n in ("Tie R1", "Tie R2", "Tie R3")
        ]
        r1, r2, r3 = made
        # Move r2 to the top, then r3 to the top using r2's position (both land below the head).
        for room in (r2, r3):
            head = inv_client.get(f"{_base(project_id)}/rooms", headers=_auth(reader_token)).get_json()[0]["id"]
            self._reorder(inv_client, writer_token, f"{_base(project_id)}/rooms/{room['id']}/reorder", None, head)
        self._reorder(inv_client, writer_token, f"{_base(project_id)}/rooms/{r1['id']}/reorder", r3["id"], r2["id"])
        ids = [r["id"] for r in inv_client.get(f"{_base(project_id)}/rooms", headers=_auth(reader_token)).get_json()]
        assert ids[:3] == [r3["id"], r1["id"], r2["id"]]


class TestExplicitNullIsRefused:
    """null passes an Optional field; it used to be saved as the text "None" or crash with 500."""

    def test_null_names_are_422(self, inv_client, writer_token, reader_token, project_id, poste, article):
        store = inv_client.post(
            f"{_base(project_id)}/stores", json={"name": "Null Name Shop"}, headers=_auth(writer_token)
        ).get_json()
        for url in (
            f"{_base(project_id)}/postes/{poste['id']}",
            f"{_base(project_id)}/articles/{article['id']}",
            f"{_base(project_id)}/stores/{store['id']}",
        ):
            resp = inv_client.patch(url, json={"name": None}, headers=_auth(writer_token))
            assert resp.status_code == 422, url
            assert "name" in resp.get_json()["message"]
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, article["id"])["name"] == "Spot encastré"
        assert "None" not in [p["name"] for p in tree["postes"]] + [s["name"] for s in tree["stores"]]

    def test_null_numbers_are_422(self, inv_client, writer_token, project_id, article):
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "S", "10")
        cases = [
            (f"{_base(project_id)}/articles/{article['id']}", {"quantity": None}),
            (f"{_base(project_id)}/quotes/{quote['id']}", {"unit_price_ht": None}),
            (f"{_base(project_id)}/quotes/{quote['id']}", {"tva_rate": None}),
        ]
        for url, body in cases:
            resp = inv_client.patch(url, json=body, headers=_auth(writer_token))
            assert resp.status_code == 422, body

    def test_clearable_fields_still_accept_null(self, inv_client, writer_token, project_id, article):
        resp = inv_client.patch(
            f"{_base(project_id)}/articles/{article['id']}",
            json={"note": None, "unit": None},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200


class TestStoredUrlsAreHttpOnly:
    """A javascript:/data: link stored on a store or quote is opened by viewers' clients.

    A value that is not an http(s) address is stored as no link (never a 422: the edit forms re-send
    the stored value, which may be old free text such as "Leroy Merlin").
    """

    BAD = ["javascript:alert(1)", "data:text/html,x", "java\tscript:alert(1)", "file:///etc/passwd", "Leroy Merlin"]

    @pytest.mark.parametrize("url", BAD)
    def test_store_and_quote_store_no_link_for_other_schemes(self, inv_client, writer_token, project_id, article, url):
        resp = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": f"Leroy {len(url)}", "website_url": url},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        assert resp.get_json()["website_url"] is None
        resp = inv_client.post(
            f"{_base(project_id)}/articles/{article['id']}/quotes",
            json={"supplier_name": "S", "unit_price_ht": "1", "product_url": url},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        assert resp.get_json()["product_url"] is None
        store = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": f"Castorama {len(url)}", "website_url": "https://castorama.fr"},
            headers=_auth(writer_token),
        ).get_json()
        quote = _add_quote(inv_client, writer_token, project_id, article["id"], "S2", "5")
        for target, body, field in (
            (f"{_base(project_id)}/stores/{store['id']}", {"website_url": url}, "website_url"),
            (f"{_base(project_id)}/quotes/{quote['id']}", {"product_url": url}, "product_url"),
        ):
            patched = inv_client.patch(target, json=body, headers=_auth(writer_token))
            assert patched.status_code == 200, patched.get_data(as_text=True)
            assert patched.get_json()[field] is None

    def test_a_form_that_re_sends_old_free_text_can_still_save(self, inv_client, writer_token, project_id):
        created = inv_client.post(
            f"{_base(project_id)}/stores", json={"name": "Brico du coin"}, headers=_auth(writer_token)
        ).get_json()
        url = f"{_base(project_id)}/stores/{created['id']}"
        saved = inv_client.patch(
            url, json={"name": "Brico du coin 2", "website_url": "Leroy Merlin"}, headers=_auth(writer_token)
        )
        assert saved.status_code == 200, saved.get_data(as_text=True)
        assert saved.get_json()["name"] == "Brico du coin 2" and saved.get_json()["website_url"] is None

    def test_https_bare_domain_and_clearing_still_work(self, inv_client, writer_token, project_id):
        created = inv_client.post(
            f"{_base(project_id)}/stores",
            json={"name": "Weldom", "website_url": "weldom.fr"},
            headers=_auth(writer_token),
        )
        assert created.status_code == 201, created.get_data(as_text=True)
        store = created.get_json()
        url = f"{_base(project_id)}/stores/{store['id']}"
        ok = inv_client.patch(url, json={"website_url": "https://weldom.fr/x"}, headers=_auth(writer_token))
        assert ok.status_code == 200
        cleared = inv_client.patch(url, json={"website_url": None}, headers=_auth(writer_token))
        assert cleared.status_code == 200


class TestPurchaseTracking:
    def test_tick_starts_at_planned_quantity_and_spend_follows_net_quantity(
        self, inv_client, writer_token, reader_token, project_id, poste, article
    ):
        # 12 spots planned; the cheapest price is 10.75 HT (20 % VAT) → 12.90 TTC each.
        _add_quote(inv_client, writer_token, project_id, article["id"], "Leroy Merlin", "10.75")
        url = f"{_base(project_id)}/articles/{article['id']}"

        resp = inv_client.patch(url, json={"purchased": True}, headers=_auth(writer_token))
        assert resp.status_code == 200, resp.get_data(as_text=True)
        assert resp.get_json()["purchased"] is True
        assert resp.get_json()["purchased_quantity"] == 12.0

        # 3 more had to be bought, 2 unused went back: net 13 x 12.90 = 167.70 TTC.
        resp = inv_client.patch(
            url, json={"purchased_quantity": "15", "returned_quantity": "2"}, headers=_auth(writer_token)
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        found = _article_in_tree(tree, article["id"])
        assert found["purchased_quantity"] == 15.0
        assert found["returned_quantity"] == 2.0
        assert found["actual_ttc"] == 167.7
        the_poste = next(p for p in tree["postes"] if p["id"] == poste["id"])
        assert the_poste["actual_ttc"] == 167.7
        assert the_poste["purchased_count"] == 1

        resp = inv_client.patch(url, json={"purchased": False}, headers=_auth(writer_token))
        body = resp.get_json()
        assert body["purchased"] is False
        assert body["purchased_quantity"] is None and body["returned_quantity"] is None
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert next(p for p in tree["postes"] if p["id"] == poste["id"])["actual_ttc"] == 0.0

    def test_cannot_return_more_than_was_bought(self, inv_client, writer_token, project_id, article):
        url = f"{_base(project_id)}/articles/{article['id']}"
        inv_client.patch(url, json={"purchased": True}, headers=_auth(writer_token))
        resp = inv_client.patch(url, json={"returned_quantity": "99"}, headers=_auth(writer_token))
        assert resp.status_code == 400

    def test_reader_cannot_tick(self, inv_client, reader_token, project_id, article):
        resp = inv_client.patch(
            f"{_base(project_id)}/articles/{article['id']}", json={"purchased": True}, headers=_auth(reader_token)
        )
        assert resp.status_code == 403

    def test_negative_quantity_is_rejected(self, inv_client, writer_token, project_id, article):
        resp = inv_client.patch(
            f"{_base(project_id)}/articles/{article['id']}",
            json={"purchased_quantity": "-1"},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 422


class TestPhases:
    """Stages of works (giai đoạn): each poste orders its own."""

    def _phase(self, inv_client, token, project_id, poste_id, name):
        return inv_client.post(
            f"{_base(project_id)}/postes/{poste_id}/phases", json={"name": name}, headers=_auth(token)
        )

    def _poste(self, inv_client, token, project_id, name):
        resp = inv_client.post(f"{_base(project_id)}/postes", json={"name": name}, headers=_auth(token))
        assert resp.status_code == 201, resp.get_data(as_text=True)
        return resp.get_json()

    def _article(self, inv_client, token, project_id, poste_id, name, **extra):
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste_id}/articles",
            json={"name": name, "quantity": "2", "unit": "u", **extra},
            headers=_auth(token),
        )
        assert resp.status_code == 201, resp.get_data(as_text=True)
        return resp.get_json()

    def test_phases_are_listed_in_declared_order(self, inv_client, writer_token, reader_token, project_id, poste):
        for n in ("Gaines et boîtes", "Tableau", "Appareillage"):
            assert self._phase(inv_client, writer_token, project_id, poste["id"], n).status_code == 201
        phases = inv_client.get(
            f"{_base(project_id)}/postes/{poste['id']}/phases", headers=_auth(reader_token)
        ).get_json()
        assert [p["name"] for p in phases] == ["Gaines et boîtes", "Tableau", "Appareillage"]

    def test_each_poste_has_its_own_phases(self, inv_client, writer_token, reader_token, project_id, poste):
        other = self._poste(inv_client, writer_token, project_id, "Toiture")
        # The same name is fine in two postes, a duplicate inside one poste is not.
        assert self._phase(inv_client, writer_token, project_id, poste["id"], "Giai đoạn 1").status_code == 201
        assert self._phase(inv_client, writer_token, project_id, other["id"], "Giai đoạn 1").status_code == 201
        assert self._phase(inv_client, writer_token, project_id, other["id"], "giai đoạn 1").status_code == 409

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        by_id = {p["id"]: p for p in tree["postes"]}
        assert [p["name"] for p in by_id[poste["id"]]["phases"]] == ["Giai đoạn 1"]
        assert [p["name"] for p in by_id[other["id"]]["phases"]] == ["Giai đoạn 1"]

    def test_blank_phase_name_is_rejected(self, inv_client, writer_token, project_id, poste):
        assert self._phase(inv_client, writer_token, project_id, poste["id"], "   ").status_code == 422

    def test_read_only_member_cannot_declare_a_phase(self, inv_client, reader_token, project_id, poste):
        assert self._phase(inv_client, reader_token, project_id, poste["id"], "Lecture").status_code == 403

    def test_article_takes_a_phase_and_moves_between_phases(self, inv_client, writer_token, project_id, poste):
        a = self._phase(inv_client, writer_token, project_id, poste["id"], "Premier passage").get_json()
        b = self._phase(inv_client, writer_token, project_id, poste["id"], "Second passage").get_json()
        art = self._article(inv_client, writer_token, project_id, poste["id"], "Boîte", phase_id=a["id"])
        assert art["phase_id"] == a["id"]

        url = f"{_base(project_id)}/articles/{art['id']}"
        resp = inv_client.patch(url, json={"phase_id": b["id"]}, headers=_auth(writer_token))
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["phase_id"] == b["id"]
        # The field-drop landmine: the rest of the line survives the move.
        assert body["name"] == "Boîte" and body["quantity"] == 2.0
        # An unrelated edit leaves the phase alone; an explicit null clears it.
        assert inv_client.patch(url, json={"note": "x"}, headers=_auth(writer_token)).get_json()["phase_id"] == b["id"]
        assert (
            inv_client.patch(url, json={"phase_id": None}, headers=_auth(writer_token)).get_json()["phase_id"] is None
        )

    def test_article_cannot_take_a_phase_of_another_poste(self, inv_client, writer_token, project_id, poste):
        other = self._poste(inv_client, writer_token, project_id, "Plomberie")
        foreign = self._phase(inv_client, writer_token, project_id, other["id"], "Réseau").get_json()
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "X", "quantity": "1", "unit": "u", "phase_id": foreign["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400
        art = self._article(inv_client, writer_token, project_id, poste["id"], "Y")
        resp = inv_client.patch(
            f"{_base(project_id)}/articles/{art['id']}", json={"phase_id": foreign["id"]}, headers=_auth(writer_token)
        )
        assert resp.status_code == 400

    def test_article_is_created_without_a_phase_by_default(self, inv_client, writer_token, project_id, poste):
        assert self._article(inv_client, writer_token, project_id, poste["id"], "Divers")["phase_id"] is None

    def test_deleting_a_phase_keeps_its_articles(self, inv_client, writer_token, reader_token, project_id, poste):
        phase = self._phase(inv_client, writer_token, project_id, poste["id"], "Provisoire").get_json()
        art = self._article(inv_client, writer_token, project_id, poste["id"], "Gaine", phase_id=phase["id"])
        assert (
            inv_client.delete(f"{_base(project_id)}/phases/{phase['id']}", headers=_auth(writer_token)).status_code
            == 204
        )
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, art["id"])["phase_id"] is None

    def test_renaming_a_phase_keeps_its_articles(self, inv_client, writer_token, reader_token, project_id, poste):
        phase = self._phase(inv_client, writer_token, project_id, poste["id"], "GD1").get_json()
        art = self._article(inv_client, writer_token, project_id, poste["id"], "Câble", phase_id=phase["id"])
        resp = inv_client.patch(
            f"{_base(project_id)}/phases/{phase['id']}", json={"name": "Ống và cáp"}, headers=_auth(writer_token)
        )
        assert resp.status_code == 200 and resp.get_json()["name"] == "Ống và cáp"
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        assert _article_in_tree(tree, art["id"])["phase_id"] == phase["id"]

    def test_phase_of_another_project_cannot_be_attached(
        self, inv_client, writer_token, chiffrage_world, project_id, poste
    ):
        other = chiffrage_world["other_project_id"]
        foreign_poste = inv_client.post(
            f"/api/v1/projects/{other}/chiffrage/postes", json={"name": "Ailleurs"}, headers=_auth(writer_token)
        )
        if foreign_poste.status_code != 201:
            pytest.skip("writer has no access to the sibling project")
        foreign = self._phase(inv_client, writer_token, other, foreign_poste.get_json()["id"], "Ailleurs").get_json()
        resp = inv_client.post(
            f"{_base(project_id)}/postes/{poste['id']}/articles",
            json={"name": "X", "quantity": "1", "unit": "u", "phase_id": foreign["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 404

    def test_reorder_moves_a_phase_within_its_poste(self, inv_client, writer_token, reader_token, project_id, poste):
        first = self._phase(inv_client, writer_token, project_id, poste["id"], "Ordre 1").get_json()
        second = self._phase(inv_client, writer_token, project_id, poste["id"], "Ordre 2").get_json()
        resp = inv_client.post(
            f"{_base(project_id)}/phases/{second['id']}/reorder",
            json={"before_id": None, "after_id": first["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)
        names = [
            p["name"]
            for p in inv_client.get(
                f"{_base(project_id)}/postes/{poste['id']}/phases", headers=_auth(reader_token)
            ).get_json()
        ]
        assert names == ["Ordre 2", "Ordre 1"]

        other = self._poste(inv_client, writer_token, project_id, "Chauffage")
        stranger = self._phase(inv_client, writer_token, project_id, other["id"], "Ordre X").get_json()
        resp = inv_client.post(
            f"{_base(project_id)}/phases/{second['id']}/reorder",
            json={"before_id": stranger["id"]},
            headers=_auth(writer_token),
        )
        assert resp.status_code == 400

    def test_phase_subtotals_split_the_poste(self, inv_client, writer_token, reader_token, project_id, poste):
        gd1 = self._phase(inv_client, writer_token, project_id, poste["id"], "GĐ1").get_json()
        gd2 = self._phase(inv_client, writer_token, project_id, poste["id"], "GĐ2").get_json()
        gd3 = self._phase(inv_client, writer_token, project_id, poste["id"], "GĐ3").get_json()
        a = self._article(inv_client, writer_token, project_id, poste["id"], "Câble", phase_id=gd1["id"])
        b = self._article(inv_client, writer_token, project_id, poste["id"], "Gaine", phase_id=gd1["id"])
        c = self._article(inv_client, writer_token, project_id, poste["id"], "Disjoncteur", phase_id=gd2["id"])
        d = self._article(inv_client, writer_token, project_id, poste["id"], "Sans étape")
        for art, price in ((a, "10"), (b, "5"), (c, "40"), (d, "1")):
            _add_quote(inv_client, writer_token, project_id, art["id"], "LM", price)
        inv_client.patch(
            f"{_base(project_id)}/articles/{a['id']}", json={"purchased": True}, headers=_auth(writer_token)
        )

        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        p = next(x for x in tree["postes"] if x["id"] == poste["id"])
        subs = {s["phase_id"]: s for s in p["phase_subtotals"]}
        # Display order: the stages as declared (empty ones included), then no stage.
        assert [s["phase_id"] for s in p["phase_subtotals"]] == [gd1["id"], gd2["id"], gd3["id"], None]
        # 2 × 10 HT + 2 × 5 HT at 20 % VAT; only the cable is bought.
        assert subs[gd1["id"]]["subtotal_ht"] == 30.0
        assert subs[gd1["id"]]["subtotal_ttc"] == 36.0
        assert subs[gd1["id"]]["article_count"] == 2
        assert subs[gd1["id"]]["purchased_count"] == 1
        assert subs[gd1["id"]]["actual_ttc"] == 24.0
        assert subs[gd2["id"]]["subtotal_ttc"] == 96.0
        assert subs[gd3["id"]]["article_count"] == 0 and subs[gd3["id"]]["subtotal_ttc"] == 0.0
        assert subs[None]["article_count"] == 1
        assert sum(s["subtotal_ttc"] for s in p["phase_subtotals"]) == pytest.approx(p["subtotal_ttc"])

    def test_poste_without_phases_has_no_phase_subtotals(self, inv_client, writer_token, reader_token, project_id):
        bare = self._poste(inv_client, writer_token, project_id, "Sans étapes")
        self._article(inv_client, writer_token, project_id, bare["id"], "Item")
        tree = inv_client.get(_base(project_id), headers=_auth(reader_token)).get_json()
        p = next(x for x in tree["postes"] if x["id"] == bare["id"])
        assert p["phases"] == [] and p["phase_subtotals"] == []

    def test_deleting_a_poste_removes_its_phases(self, inv_client, writer_token, reader_token, project_id):
        gone = self._poste(inv_client, writer_token, project_id, "Éphémère")
        phase = self._phase(inv_client, writer_token, project_id, gone["id"], "Unique").get_json()
        assert (
            inv_client.delete(f"{_base(project_id)}/postes/{gone['id']}", headers=_auth(writer_token)).status_code
            == 204
        )
        resp = inv_client.patch(
            f"{_base(project_id)}/phases/{phase['id']}", json={"name": "Encore"}, headers=_auth(writer_token)
        )
        assert resp.status_code == 404
