from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from olfactory_map.models import Descriptor, DescriptorConcept, Molecule, MoleculeDescriptor
from olfactory_map.services import odour_similarity
from olfactory_map.services.vocabulary import seed_vocabulary

# Two molecules carry the same two (rare) words; a third has a word nobody else uses.
_MOLECULES = (
    ("87-40-1", "2,4,6-Trichloroanisole", ("earthy", "moldy")),
    ("10395-54-7", "bornyl methyl ether", ("earthy", "moldy")),
    ("121-33-5", "Vanillin", ("vanilla",)),
)


def _seed(session: Session) -> None:
    seed_vocabulary(session)
    for cas, name, slugs in _MOLECULES:
        molecule = Molecule(cas=cas, preferred_name=name)
        session.add(molecule)
        session.flush()
        for slug in slugs:
            descriptor = (
                session.query(Descriptor)
                .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
                .filter(
                    DescriptorConcept.slug == slug,
                    Descriptor.lang == "en",
                    Descriptor.text == slug,
                )
                .one()
            )
            session.add(MoleculeDescriptor(molecule_id=molecule.id, descriptor_id=descriptor.id))
    session.flush()
    odour_similarity._cached_index.cache_clear()


def test_molecules_that_share_the_same_words_are_neighbours(session: Session) -> None:
    _seed(session)

    matches = odour_similarity.neighbours(session, "87-40-1")

    assert [match.cas for match in matches] == ["10395-54-7"]
    assert [concept.slug for concept in matches[0].shared] == ["earthy", "moldy"]
    assert matches[0].score == 1.0  # the two carry exactly the same concepts


def test_a_molecule_whose_words_nobody_shares_has_no_neighbours(session: Session) -> None:
    _seed(session)

    assert odour_similarity.neighbours(session, "121-33-5") == []


def test_a_molecule_without_words_has_no_odour_neighbours(session: Session) -> None:
    _seed(session)
    session.add(Molecule(cas="64-17-5", preferred_name="Ethanol"))
    session.flush()
    odour_similarity._cached_index.cache_clear()

    assert odour_similarity.neighbours(session, "64-17-5") == []
    assert odour_similarity.neighbours(session, "999-99-9") == []


def test_molecules_that_only_share_the_word_odorless_are_not_neighbours(session: Session) -> None:
    """「无味」is the absence of a smell, so it cannot make two gases smell alike."""
    _seed(session)
    for cas, name in (("630-08-0", "Carbon Monoxide"), ("7727-37-9", "Nitrogen")):
        molecule = Molecule(cas=cas, preferred_name=name)
        session.add(molecule)
        session.flush()
        descriptor = (
            session.query(Descriptor)
            .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
            .filter(
                DescriptorConcept.slug == "odorless",
                Descriptor.lang == "en",
                Descriptor.text == "odorless",
            )
            .one()
        )
        session.add(MoleculeDescriptor(molecule_id=molecule.id, descriptor_id=descriptor.id))
    session.flush()
    odour_similarity._cached_index.cache_clear()

    assert odour_similarity.neighbours(session, "630-08-0") == []


def test_the_api_returns_the_structure_number_beside_the_odour_score(
    client: TestClient, session: Session
) -> None:
    """ "Same smell, unrelated shape" is the point, so both numbers go out."""
    _seed(session)
    session.commit()

    response = client.get("/api/v1/molecules/87-40-1/odour-neighbours")

    assert response.status_code == 200
    rows = response.json()
    assert [row["cas"] for row in rows] == ["10395-54-7"]
    assert rows[0]["score"] == 1.0
    # No structure in this database, so there is nothing to score -- but the field is
    # present and zero rather than missing.
    assert rows[0]["structure_similarity"] == 0.0
    assert rows[0]["shared_concepts"] == ["earthy", "moldy"]


def test_an_unknown_cas_is_a_404(client: TestClient) -> None:
    assert client.get("/api/v1/molecules/999-99-9/odour-neighbours").status_code == 404
