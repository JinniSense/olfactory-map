from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from olfactory_map.models import Molecule, MoleculeName


def _names(session, molecule_id: int) -> list[tuple[str, bool]]:
    rows = session.scalars(
        select(MoleculeName)
        .where(MoleculeName.molecule_id == molecule_id)
        .order_by(MoleculeName.is_preferred.desc(), MoleculeName.text)
    ).all()
    return [(row.text, row.is_preferred) for row in rows]


def test_a_molecule_can_carry_several_names_in_one_language(session) -> None:
    molecule = Molecule(cas="106-28-5", preferred_name="(E)-farnesol")
    session.add(molecule)
    session.flush()
    session.add_all(
        [
            MoleculeName(
                molecule_id=molecule.id,
                lang="zh",
                text="金合欢醇",
                source="review",
                is_preferred=True,
            ),
            MoleculeName(
                molecule_id=molecule.id,
                lang="zh",
                text="法尼醇",
                source="review",
                is_preferred=False,
            ),
        ]
    )
    session.flush()

    assert _names(session, molecule.id) == [("金合欢醇", True), ("法尼醇", False)]


def test_only_one_name_per_language_can_be_preferred(session) -> None:
    """Two preferred names would make 'the' name ambiguous, so the database refuses."""
    molecule = Molecule(cas="106-28-5", preferred_name="(E)-farnesol")
    session.add(molecule)
    session.flush()
    session.add(
        MoleculeName(
            molecule_id=molecule.id, lang="zh", text="金合欢醇", source="r", is_preferred=True
        )
    )
    session.flush()

    session.add(
        MoleculeName(
            molecule_id=molecule.id, lang="zh", text="法尼醇", source="r", is_preferred=True
        )
    )

    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_the_same_text_twice_is_refused(session) -> None:
    molecule = Molecule(cas="106-28-5", preferred_name="(E)-farnesol")
    session.add(molecule)
    session.flush()
    session.add(MoleculeName(molecule_id=molecule.id, lang="zh", text="金合欢醇", source="r"))
    session.flush()

    session.add(MoleculeName(molecule_id=molecule.id, lang="zh", text="金合欢醇", source="other"))

    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_a_different_language_is_a_different_preferred_name(session) -> None:
    molecule = Molecule(cas="106-28-5", preferred_name="(E)-farnesol")
    session.add(molecule)
    session.flush()
    session.add_all(
        [
            MoleculeName(
                molecule_id=molecule.id, lang="zh", text="金合欢醇", source="r", is_preferred=True
            ),
            MoleculeName(
                molecule_id=molecule.id, lang="en", text="farnesol", source="r", is_preferred=True
            ),
        ]
    )

    session.flush()

    assert _names(session, molecule.id) == [("farnesol", True), ("金合欢醇", True)]
