from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from olfactory_map.db import session_scope
from olfactory_map.models import Industry, Molecule, MoleculeIndustry, Source, SourceRecord
from olfactory_map.services import hazard


def _seed(client: TestClient) -> None:
    """Two odourless hazards and one ordinary odorant, plus an industry link."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        source = Source(slug="hazard_gas", name="无味危险气体")
        industry = Industry(slug="mining", name_zh="矿业与冶金")
        session.add_all([source, industry])
        session.flush()
        for cas, name, label, role in (
            ("630-08-0", "Carbon Monoxide", "有毒", "爆破与柴油设备"),
            ("7727-37-9", "Nitrogen", "窒息", None),
        ):
            molecule = Molecule(cas=cas, preferred_name=name)
            session.add(molecule)
            session.flush()
            session.add(
                SourceRecord(
                    source_id=source.id,
                    external_id=cas,
                    raw_name=name,
                    molecule_id=molecule.id,
                    match_method="cas",
                    payload={
                        "hazard": label,
                        "note": f"{label}说明",
                        "source_url": "https://pubchem.ncbi.nlm.nih.gov/",
                    },
                )
            )
            if role:
                session.add(
                    MoleculeIndustry(molecule_id=molecule.id, industry_id=industry.id, role=role)
                )
        session.add(Molecule(cas="121-33-5", preferred_name="Vanillin"))


def test_the_page_puts_the_lethal_label_first(client: TestClient) -> None:
    _seed(client)

    page = client.get("/hazard").text

    assert "Carbon Monoxide" in page
    assert page.index("有毒") < page.index("窒息")
    assert "矿业与冶金" in page  # where a person meets it is part of the answer


def test_a_molecule_without_a_recorded_hazard_stays_off_the_page(client: TestClient) -> None:
    _seed(client)

    page = client.get("/hazard").text

    assert "Vanillin" not in page
    assert "121-33-5" not in page


def test_the_api_returns_the_same_layer_for_a_device(client: TestClient) -> None:
    _seed(client)

    groups = client.get("/api/v1/hazards").json()

    assert [group["label"] for group in groups] == ["有毒", "窒息"]
    carbon = groups[0]["entries"][0]
    assert carbon["cas"] == "630-08-0"
    assert carbon["note"] == "有毒说明"
    assert carbon["industries"] == ["爆破与柴油设备"]


def test_the_known_labels_keep_their_order(session: Session) -> None:
    """A new label must land at the end, not silently disappear from the page."""
    assert hazard.HAZARD_ORDER.index("剧毒") < hazard.HAZARD_ORDER.index("窒息")
    assert "挥发性" not in hazard.HAZARD_ORDER
