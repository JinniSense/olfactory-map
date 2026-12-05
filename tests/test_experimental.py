from __future__ import annotations

from pathlib import Path

import pytest

from olfactory_map.ingest import pdb
from olfactory_map.services import experimental

CIF = """data_1XLR
loop_
_atom_site.group_PDB
_atom_site.id
_atom_site.type_symbol
_atom_site.label_atom_id
_atom_site.label_alt_id
_atom_site.label_comp_id
_atom_site.label_asym_id
_atom_site.Cartn_x
_atom_site.Cartn_y
_atom_site.Cartn_z
HETATM 1 C C1 . VNL B 0.000 0.000 0.000
HETATM 2 C C2 . VNL B 1.500 0.000 0.000
HETATM 3 O O1 . VNL B 2.000 1.300 0.000
HETATM 4 C C1 . VNL C 9.000 9.000 9.000
#

"""


def test_one_instance_of_the_ligand_is_extracted_with_our_bonding() -> None:
    """The entry holds the ligand twice; the first copy is the one to draw."""
    extracted = pdb.ligand_mol_block(CIF, "VNL", "CCO")

    assert extracted is not None
    block, atoms = extracted
    assert "V2000" in block
    # Two carbons and the oxygen, plus the hydrogens AddHs puts on them.
    assert atoms == 9
    # The second copy sits at 9,9,9 and must not be in the picture.
    assert "9.000" not in block


def test_a_ligand_that_does_not_match_our_smiles_is_refused() -> None:
    """A different substance in the same slot would draw a pretty lie."""
    assert pdb.ligand_mol_block(CIF, "VNL", "c1ccccc1") is None


def test_a_missing_component_yields_nothing() -> None:
    assert pdb.ligand_mol_block(CIF, "NAG", "CCO") is None


def test_the_first_entry_answer_is_taken() -> None:
    def post(_body: str) -> str:
        return '{"result_set": [{"identifier": "1XLR"}, {"identifier": "2XYZ"}]}'

    assert pdb.first_entry("VNL", post=post) == "1XLR"


def test_no_entry_means_no_ligand() -> None:
    assert pdb.first_entry("VNL", post=lambda _body: '{"result_set": []}') is None


def test_the_index_survives_a_second_read(tmp_path: Path) -> None:
    (tmp_path / "INDEX.csv").write_text(
        "cas,pdb_id,comp_id,atoms\n121-33-5,1XLR,VNL,20\n", encoding="utf-8"
    )
    (tmp_path / "121-33-5.sdf").write_text("block", encoding="utf-8")

    entry = experimental.lookup(tmp_path, "121-33-5")

    assert entry is not None
    assert (entry.pdb_id, entry.comp_id, entry.atoms) == ("1XLR", "VNL", 20)
    assert experimental.mol_block(tmp_path, "121-33-5") == "block"
    assert experimental.lookup(tmp_path, "64-17-5") is None


def test_an_empty_folder_offers_nothing(tmp_path: Path) -> None:
    assert experimental.index(tmp_path) == {}
    assert experimental.lookup(tmp_path, "121-33-5") is None


@pytest.mark.parametrize("cas", ["121-33-5", "does-not-exist"])
def test_a_missing_block_is_not_an_error(tmp_path: Path, cas: str) -> None:
    (tmp_path / "INDEX.csv").write_text("cas,pdb_id,comp_id,atoms\n", encoding="utf-8")

    assert experimental.mol_block(tmp_path, cas) is None
