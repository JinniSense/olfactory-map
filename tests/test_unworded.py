from __future__ import annotations

from sqlalchemy.orm import Session

from olfactory_map.models import Molecule, Source, SourceRecord
from olfactory_map.services.unworded import collect


def _pubchem(session: Session) -> Source:
    source = Source(slug="pubchem_odor", name="PubChem「Odor」注释")
    session.add(source)
    session.flush()
    return source


def _add(session: Session, source: Source, cas: str, name: str, smell: str) -> None:
    molecule = Molecule(cas=cas, preferred_name=name)
    session.add(molecule)
    session.flush()
    session.add(
        SourceRecord(
            source_id=source.id,
            external_id=f"cid{cas}",
            raw_name=name,
            raw_cas=cas,
            molecule_id=molecule.id,
            payload={"smell": smell},
        )
    )
    session.flush()


def test_a_sentence_with_no_percept_is_grouped_by_what_it_says(session: Session) -> None:
    """Two "MILD ODOR" records are one wording, not two findings."""
    source = _pubchem(session)
    _add(session, source, "111-11-1", "Alpha", "MILD ODOR")
    _add(session, source, "222-22-2", "Beta", "Mild odor")
    _add(session, source, "333-33-3", "Gamma", "PLEASANT ODOR")
    _add(session, source, "444-44-4", "Delta", "Odor of ethyl acetate")

    report = collect(session)

    assert report.molecules == 4
    mild = next(group for group in report.groups if group.label.lower().startswith("mild"))
    assert mild.category == "intensity"
    assert mild.cas_numbers == ("111-11-1", "222-22-2")
    assert {group.category for group in report.groups} == {"intensity", "evaluation", "identity"}


def test_a_molecule_with_a_descriptor_is_not_listed(session: Session) -> None:
    """The page is about the gap; anything the vocabulary could name is not in it."""
    from olfactory_map.models import Descriptor, MoleculeDescriptor
    from olfactory_map.services.vocabulary import seed_vocabulary

    seed_vocabulary(session)
    source = _pubchem(session)
    _add(session, source, "555-55-5", "Epsilon", "Pungent odor")
    pungent = session.query(Descriptor).filter(Descriptor.normalized == "pungent").one()
    molecule = session.query(Molecule).filter(Molecule.cas == "555-55-5").one()
    session.add(
        MoleculeDescriptor(molecule_id=molecule.id, descriptor_id=pungent.id, source_id=source.id)
    )
    session.flush()

    assert collect(session).molecules == 0


def test_nothing_is_invented_for_a_record_that_says_only_how_strong_it_is(
    session: Session,
) -> None:
    """Every group keeps the sentence it came from, so a reader can check the claim."""
    source = _pubchem(session)
    _add(session, source, "666-66-6", "Zeta", "Very mild odor")

    report = collect(session)

    assert report.groups[0].category == "intensity"
    assert report.groups[0].molecules[0].smell == "Very mild odor"
