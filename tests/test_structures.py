from __future__ import annotations

import csv
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from olfactory_map.models import Molecule
from olfactory_map.services.structures import (
    _ATOM_COLORS,
    _aligned_view,
    _all_chem,
    _chem,
    _layout,
    conformer_mol_block,
    element_legend,
    element_style,
    heteroatoms,
    render_3d_svg,
    render_svg,
)


def test_smiles_becomes_an_inline_svg() -> None:
    svg = render_svg("COc1ccc(C=O)cc1")

    assert svg is not None
    # No XML declaration: the element is inlined into a UTF-8 page as it is.
    assert svg.startswith("<svg")
    assert svg.rstrip().endswith("</svg>")


def test_a_single_heavy_atom_is_drawn_with_its_hydrogens() -> None:
    """Ammonia has one heavy atom and no bond to lay out, so RDKit prints "NH3"."""
    svg = render_svg("N") or ""

    assert svg.count("class='bond-") >= 3
    assert svg.count("class='atom-") == 4  # the nitrogen and three explicit hydrogens


def test_hydrogens_stay_implicit_when_there_is_a_skeleton() -> None:
    """Drawing every H would bury the skeleton the reader is looking for."""
    svg = render_svg("C(I)(I)I") or ""  # iodoform: carbon is a vertex, three I labels

    assert svg.count("class='atom-") == 3


def test_stereo_is_annotated_so_isomers_do_not_look_alike() -> None:
    """The drawing is a claim about the structure, so (E) must be visible."""
    svg = render_svg("CC(C)=CCC/C(C)=C/CO")

    assert svg is not None
    assert "E" in svg or "stereo" in svg.lower()


@pytest.mark.parametrize("smiles", [None, "", "   ", "not-a-smiles"])
def test_anything_unparsable_renders_nothing(smiles: str | None) -> None:
    assert render_svg(smiles) is None


def test_a_3d_drawing_is_a_projected_ball_and_stick_model() -> None:
    svg = render_3d_svg("COc1ccc(C=O)cc1")

    assert svg is not None
    assert svg.startswith("<svg")
    # One ball per heavy atom, one gradient per element present, sticks between them.
    assert svg.count("<circle") == 10  # anisaldehyde: 8 C + 2 O
    assert "atom-o" in svg and "atom-c" in svg
    assert svg.count("<line") == 22


def test_the_same_smiles_always_gives_the_same_3d_picture() -> None:
    """Embedding uses a fixed seed and a fixed view, or the page would flicker."""
    assert render_3d_svg("CC1=CCC(CC1)C(=C)C") == render_3d_svg("CC1=CCC(CC1)C(=C)C")


def test_the_3d_view_follows_the_2d_drawing() -> None:
    """Vanillin's 2D puts the aldehyde left; the 3D projection must agree.

    The view is fitted onto the depiction RDKit draws, so a reader comparing the
    two pictures does not have to mentally rotate one of them.
    """
    plain = _chem.MolFromSmiles("COC1=C(C=CC(=C1)C=O)O")
    flat = _layout(plain)
    working = _chem.AddHs(plain)
    params = _all_chem.ETKDGv3()
    params.randomSeed = 0x5EED
    assert _all_chem.EmbedMolecule(working, params) == 0
    conformer = working.GetConformer()
    heavy = [atom for atom in working.GetAtoms() if atom.GetAtomicNum() > 1]
    coords = [tuple(conformer.GetAtomPosition(atom.GetIdx()))[:3] for atom in heavy]
    target = [flat[atom.GetIdx()] for atom in heavy]

    aligned = _aligned_view(coords, target)

    # The aldehyde oxygen is the leftmost atom in the 2D drawing; the projection
    # has to put it there too, or the two pictures disagree about the molecule.
    assert min(range(len(target)), key=lambda slot: target[slot][0]) == min(
        range(len(aligned)), key=lambda slot: aligned[slot][0]
    )


@pytest.mark.parametrize("smiles", [None, "", "   ", "not-a-smiles"])
def test_no_3d_conformer_for_something_unparsable(smiles: str | None) -> None:
    assert render_3d_svg(smiles) is None


def test_the_api_serves_a_3d_structure(client: TestClient, session) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin", smiles="COc1ccc(C=O)cc1"))
    session.commit()

    response = client.get("/api/v1/molecules/121-33-5/structure-3d.svg")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert "radialGradient" in response.text


def test_the_conformer_endpoint_returns_a_mol_block_with_hydrogens() -> None:
    block = conformer_mol_block("COc1ccc(C=O)cc1")

    assert block is not None
    lines = block.splitlines()
    assert "3D" in lines[1]  # the header line RDKit writes for a conformer
    atoms = int(lines[3].split()[0])
    assert atoms == 18  # anisaldehyde C8H8O2 with explicit hydrogens


def test_a_molecule_without_a_heavy_atom_still_gets_a_selectable_conformer() -> None:
    """H2 is all hydrogens, so there is no heavy atom to aim the view by."""
    block = conformer_mol_block("[HH]")

    assert block is not None
    assert int(block.splitlines()[3].split()[0]) == 2


def test_the_api_serves_the_conformer(client: TestClient, session) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin", smiles="COc1ccc(C=O)cc1"))
    session.commit()

    response = client.get("/api/v1/molecules/121-33-5/structure.sdf")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("chemical/x-mdl-molfile")
    assert "V2000" in response.text


def test_the_detail_page_offers_the_interactive_viewer(client: TestClient, session) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin", smiles="COc1ccc(C=O)cc1"))
    session.commit()

    page = client.get("/molecules/121-33-5").text

    assert 'class="viewer-3d"' in page
    assert 'data-model="/api/v1/molecules/121-33-5/structure.sdf' in page
    # The static drawing stays as the fallback when the viewer cannot start.
    assert 'id="structure-3d-fallback"' in page
    assert "3Dmol-min.js" in page


def test_the_legend_lists_the_elements_it_draws() -> None:
    """The legend is built from the molecule, so it cannot name an element that is absent."""
    legend = element_legend("COc1ccc(C=O)cc1")

    assert [entry[0] for entry in legend] == ["C", "H", "O"]
    assert [entry[1] for entry in legend] == ["碳", "氢", "氧"]
    assert [entry[2] for entry in legend] == [
        _ATOM_COLORS["C"],
        _ATOM_COLORS["H"],
        _ATOM_COLORS["O"],
    ]


def test_the_legend_spells_symbols_the_way_the_model_does() -> None:
    """The viewer selects atoms by the SDF symbol, so the legend must say Cl, not CL."""
    legend = element_legend("CC(C)(C)c1ccc(Cl)cc1")

    assert ("Cl", "氯", _ATOM_COLORS["CL"]) in legend


@pytest.mark.parametrize("smiles", [None, "", "   ", "not-a-smiles"])
def test_no_legend_for_something_unparsable(smiles: str | None) -> None:
    assert element_legend(smiles) == ()


def test_the_heteroatoms_are_what_is_left_after_the_skeleton() -> None:
    """Carbon and hydrogen decide the shape; everything else usually decides the smell."""
    assert [entry[0] for entry in heteroatoms("COc1ccc(C=O)cc1")] == ["O"]
    assert [entry[0] for entry in heteroatoms("CC1=CCC(CC1)C(=C)C")] == []


def test_the_heteroatoms_come_in_the_order_a_reader_looks_for_them() -> None:
    # Nitrogen and sulfur first, the halogens together, then whatever else.
    assert [entry[0] for entry in heteroatoms("FC(Cl)(Br)I.SCSPNCCO[Se]C")] == [
        "N",
        "S",
        "O",
        "P",
        "F",
        "Cl",
        "Br",
        "I",
        "Se",
    ]


def test_every_element_a_curated_list_adds_has_a_colour_and_a_name() -> None:
    """Selenium once fell through to the unknown-element grey and the Latin symbol."""
    repo = Path(__file__).resolve().parents[1]
    symbols: set[str] = set()
    for name in ("curated_odorants.csv", "hazardous_gases.csv"):
        with (repo / "data" / name).open(encoding="utf-8", newline="") as handle:
            symbols |= {row["element_class"].upper() for row in csv.DictReader(handle)}

    assert {"CL", "BR", "I", "SE", "P", "HE", "RN"} <= symbols
    for symbol in symbols:
        assert symbol in _ATOM_COLORS
        assert element_style(symbol)[0] != symbol


def test_the_detail_page_shows_the_element_legend(client: TestClient, session) -> None:
    """A reader should not have to know CPK by heart to read the balls."""
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin", smiles="COc1ccc(C=O)cc1"))
    session.commit()

    page = client.get("/molecules/121-33-5").text

    assert 'class="atom-legend"' in page
    assert page.count('class="atom-swatch"') == 3
    # The viewer paints from the same table, so the swatch and the ball agree.
    assert f'"C": "{_ATOM_COLORS["C"]}"' in page
    assert f'"O": "{_ATOM_COLORS["O"]}"' in page


def test_the_api_serves_a_structure_we_drew(client: TestClient, session) -> None:
    session.add(Molecule(cas="121-33-5", preferred_name="vanillin", smiles="COc1ccc(C=O)cc1"))
    # The API reads through its own connection, so the row has to be committed,
    # not just flushed (visible immediately on SQLite, invisible on Postgres).
    session.commit()

    response = client.get("/api/v1/molecules/121-33-5/structure.svg")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in response.text


def test_a_molecule_without_a_structure_answers_404(client: TestClient, session) -> None:
    session.add(Molecule(cas="100-42-5", preferred_name="styrene"))
    session.commit()

    response = client.get("/api/v1/molecules/100-42-5/structure.svg")

    assert response.status_code == 404


def test_an_unknown_cas_has_no_structure(client: TestClient) -> None:
    response = client.get("/api/v1/molecules/000-00-0/structure.svg")

    assert response.status_code == 404
