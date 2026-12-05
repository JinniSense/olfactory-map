from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.db import session_scope
from olfactory_map.models import Molecule
from olfactory_map.services.similarity import neighbours


@pytest.fixture()
def seeded(seeded_client: TestClient) -> Iterator[Session]:
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        vanillin = session.scalars(select(Molecule).where(Molecule.cas == "121-33-5")).one()
        # The sample index carries no structures; the neighbours need one.
        vanillin.smiles = "COC1=CC=C(C=O)C=C1O"
        session.add_all(
            [
                # Ethyl vanillin against vanillin: same skeleton, one extra carbon.
                Molecule(
                    cas="121-32-4",
                    preferred_name="ethyl vanillin",
                    formula="C9H10O3",
                    smiles="CCOC1=C(O)C=CC(C=O)=C1",
                    inchi_key="JVQBPWGDQDBTPF-UHFFFAOYSA-N",
                ),
                # Nothing like the two above.
                Molecule(
                    cas="112-40-3",
                    preferred_name="dodecane",
                    formula="C12H26",
                    smiles="CCCCCCCCCCCC",
                    inchi_key="SNRUBQQJIBEYMU-UHFFFAOYSA-N",
                ),
            ]
        )
        yield session


def test_the_close_relative_comes_first(seeded: Session) -> None:
    near = neighbours(seeded, "121-33-5")

    assert near, "vanillin must have neighbours in the sample index"
    assert near[0].cas == "121-32-4"
    assert near[0].score > 0.5
    assert all(item.score <= 1.0 for item in near)


def test_a_molecule_is_not_its_own_neighbour(seeded: Session) -> None:
    for cas in ("121-33-5", "121-32-4", "112-40-3"):
        assert cas not in {item.cas for item in neighbours(seeded, cas)}


def test_neighbours_are_ranked_and_bounded(seeded: Session) -> None:
    near = neighbours(seeded, "121-33-5", limit=2)

    assert len(near) <= 2
    scores = [item.score for item in near]
    assert scores == sorted(scores, reverse=True)


def test_a_molecule_without_a_structure_has_no_neighbours(seeded: Session) -> None:
    # Ethanol comes from the sample index with no SMILES at all.
    assert neighbours(seeded, "64-17-5") == []
