from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import (
    Descriptor,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    MoleculeName,
    SourceRecord,
)
from olfactory_map.services.merge import (
    cas_sort_key,
    choose_primary,
    duplicate_groups,
    merge_all_duplicates,
    merge_molecules,
    resolve_cas,
    split_alias,
)

KEY = "CCRCUPLGCSFEDV-BQYQJAHWSA-N"


def _molecule(
    session: Session, cas: str, name: str, inchi_key: str | None = KEY, **extra
) -> Molecule:
    molecule = Molecule(cas=cas, preferred_name=name, inchi_key=inchi_key, **extra)
    session.add(molecule)
    session.flush()
    return molecule


def _record(session: Session, source_id: int, external_id: str, molecule_id: int) -> SourceRecord:
    record = SourceRecord(
        source_id=source_id,
        external_id=external_id,
        raw_name=external_id,
        molecule_id=molecule_id,
    )
    session.add(record)
    session.flush()
    return record


def test_cas_sort_key_orders_numerically() -> None:
    assert sorted(["1754-62-7", "103-26-4", "3913-81-3"], key=cas_sort_key) == [
        "103-26-4",
        "1754-62-7",
        "3913-81-3",
    ]


def test_merge_moves_records_and_registers_an_alias(session: Session) -> None:
    source = Ingestor(session).ensure_source("flavornet")
    primary = _molecule(session, "103-26-4", "methyl cinnamate", formula="C10H10O2")
    duplicate = _molecule(session, "1754-62-7", "methyl cinnamate", formula="C10H10O2")
    _record(session, source.id, "103-26-4", primary.id)
    _record(session, source.id, "1754-62-7", duplicate.id)

    result = merge_molecules(session, primary, [duplicate])

    assert result.merged_cas == ["1754-62-7"]
    assert result.records_moved == 1
    assert session.scalar(select(Molecule).where(Molecule.cas == "1754-62-7")) is None
    alias = session.scalar(select(MoleculeCas).where(MoleculeCas.cas == "1754-62-7"))
    assert alias is not None
    assert alias.molecule_id == primary.id
    assert {record.molecule_id for record in session.scalars(select(SourceRecord))} == {primary.id}


def test_merge_dedupes_colliding_descriptor_links(session: Session) -> None:
    source = Ingestor(session).ensure_source("flavornet")
    primary = _molecule(session, "103-26-4", "methyl cinnamate")
    duplicate = _molecule(session, "1754-62-7", "methyl cinnamate")
    descriptor = Descriptor(lang="en", text="balsamic", normalized="balsamic")
    session.add(descriptor)
    session.flush()
    for molecule in (primary, duplicate):
        session.add(
            MoleculeDescriptor(
                molecule_id=molecule.id,
                descriptor_id=descriptor.id,
                source_id=source.id,
                rank=0,
            )
        )
    session.flush()

    result = merge_molecules(session, primary, [duplicate])

    assert result.descriptors_moved == 0
    assert result.descriptors_dropped == 1
    links = session.scalars(
        select(MoleculeDescriptor).where(MoleculeDescriptor.molecule_id == primary.id)
    ).all()
    assert len(links) == 1


def test_merge_keeps_the_names_of_the_duplicate(session: Session) -> None:
    """A curated Chinese name is work; deleting the duplicate must not eat it."""
    primary = _molecule(session, "104-55-2", "Cinnamaldehyde")
    duplicate = _molecule(session, "14371-10-9", "(E)-cinnamaldehyde")
    session.add_all(
        [
            MoleculeName(
                molecule_id=primary.id, lang="zh", text="肉桂醛", is_preferred=True, source="review"
            ),
            MoleculeName(
                molecule_id=duplicate.id,
                lang="zh",
                text="反式肉桂醛",
                is_preferred=True,
                source="review",
            ),
            MoleculeName(
                molecule_id=duplicate.id,
                lang="zh",
                text="肉桂醛",
                is_preferred=False,
                source="review",
            ),
        ]
    )
    session.flush()

    result = merge_molecules(session, primary, [duplicate])

    # The duplicate's preferred name comes across, demoted: one language has one preferred.
    assert result.names_moved == 1
    assert result.names_dropped == 1
    names = session.scalars(
        select(MoleculeName).where(MoleculeName.molecule_id == primary.id)
    ).all()
    assert {(name.text, name.is_preferred) for name in names} == {
        ("肉桂醛", True),
        ("反式肉桂醛", False),
    }


def test_merge_gives_a_name_less_survivor_its_names(session: Session) -> None:
    primary = _molecule(session, "104-55-2", "Cinnamaldehyde")
    duplicate = _molecule(session, "14371-10-9", "(E)-cinnamaldehyde")
    session.add(
        MoleculeName(
            molecule_id=duplicate.id,
            lang="zh",
            text="肉桂醛",
            is_preferred=True,
            source="review",
        )
    )
    session.flush()

    merge_molecules(session, primary, [duplicate])

    name = session.scalar(select(MoleculeName).where(MoleculeName.molecule_id == primary.id))
    assert name is not None
    assert (name.text, name.is_preferred) == ("肉桂醛", True)


def test_merge_refuses_molecules_with_other_structures(session: Session) -> None:
    primary = _molecule(session, "103-26-4", "methyl cinnamate", inchi_key="KEY-A")
    other = _molecule(session, "1754-62-7", "methyl cinnamate", inchi_key="KEY-B")

    with pytest.raises(ValueError, match="InChIKeys differ"):
        merge_molecules(session, primary, [other])


def test_merge_refuses_molecules_without_structure(session: Session) -> None:
    primary = _molecule(session, "103-26-4", "methyl cinnamate", inchi_key=KEY)
    unknown = _molecule(session, "1754-62-7", "methyl cinnamate", inchi_key=None)

    with pytest.raises(ValueError):
        merge_molecules(session, primary, [unknown])


def test_choose_primary_prefers_evidence_then_age(session: Session) -> None:
    source = Ingestor(session).ensure_source("flavornet")
    old = _molecule(session, "3913-71-1", "(E)-2-decenal")
    new = _molecule(session, "3913-81-3", "(E)-2-decenal")
    _record(session, source.id, "x1", old.id)
    _record(session, source.id, "x2", new.id)

    # Equal evidence: the numerically lowest CAS wins.
    assert choose_primary(session, [old, new]).cas == "3913-71-1"

    # More records wins regardless of age.
    _record(session, source.id, "x3", new.id)
    session.flush()
    assert choose_primary(session, [old, new]).cas == "3913-81-3"


def test_duplicate_groups_ignore_molecules_without_inchi_key(session: Session) -> None:
    _molecule(session, "103-26-4", "methyl cinnamate")
    _molecule(session, "1754-62-7", "methyl cinnamate")
    _molecule(session, "64-17-5", "ethanol", inchi_key=None)

    groups = duplicate_groups(session)

    assert len(groups) == 1
    assert groups[0].cas_numbers == ("103-26-4", "1754-62-7")


def test_merge_all_is_idempotent(session: Session) -> None:
    source = Ingestor(session).ensure_source("flavornet")
    primary = _molecule(session, "103-26-4", "methyl cinnamate")
    duplicate = _molecule(session, "1754-62-7", "methyl cinnamate")
    _record(session, source.id, "103-26-4", primary.id)
    _record(session, source.id, "1754-62-7", duplicate.id)

    first = merge_all_duplicates(session)
    second = merge_all_duplicates(session)

    assert len(first) == 1 and first[0].merged_cas == ["1754-62-7"]
    assert second == []


def test_merge_dry_run_changes_nothing(session: Session) -> None:
    _molecule(session, "103-26-4", "methyl cinnamate")
    _molecule(session, "1754-62-7", "methyl cinnamate")

    results = merge_all_duplicates(session, dry_run=True)

    assert results[0].primary_cas == "103-26-4"
    assert results[0].merged_cas == ["1754-62-7"]
    assert len(session.scalars(select(Molecule)).all()) == 2


def test_resolve_cas_follows_an_alias(session: Session) -> None:
    primary = _molecule(session, "103-26-4", "methyl cinnamate")
    duplicate = _molecule(session, "1754-62-7", "methyl cinnamate")
    merge_molecules(session, primary, [duplicate])

    resolved = resolve_cas(session, "1754-62-7")

    assert resolved is not None and resolved.cas == "103-26-4"
    assert resolve_cas(session, "9999-99-8") is None


def test_reingest_after_merge_reuses_the_primary(session: Session) -> None:
    primary = _molecule(session, "103-26-4", "methyl cinnamate")
    duplicate = _molecule(session, "1754-62-7", "methyl cinnamate")
    merge_molecules(session, primary, [duplicate])

    stats = Ingestor(session).ingest(
        get_adapter("flavornet").parse("cas\tname\n1754-62-7\tmethyl cinnamate\n")
    )

    assert stats.molecules_created == 0
    assert len(session.scalars(select(Molecule)).all()) == 1
    record = session.scalar(select(SourceRecord).where(SourceRecord.raw_cas == "1754-62-7"))
    assert record is not None
    assert record.molecule_id == primary.id
    assert record.match_method == "cas_alias"


def test_split_alias_undoes_a_merge(session: Session) -> None:
    """A merge is only as good as its InChIKey, so there must be a way back."""
    source = Ingestor(session).ensure_source("flavornet")
    primary = _molecule(session, "103-26-4", "methyl cinnamate", formula="C10H10O2")
    duplicate = _molecule(session, "1754-62-7", "methyl cinnamate", formula="C10H10O2")
    _record(session, source.id, "103-26-4", primary.id)
    _record(session, source.id, "1754-62-7", duplicate.id)
    merge_molecules(session, primary, [duplicate])

    restored = split_alias(session, "1754-62-7")

    assert restored.cas == "1754-62-7"
    assert restored.id != primary.id
    assert restored.preferred_name == "1754-62-7"
    # The structure was the reason for the merge; it must not be inherited blindly.
    assert restored.inchi_key is None and restored.formula is None
    assert session.scalar(select(MoleculeCas).where(MoleculeCas.cas == "1754-62-7")) is None
    record = session.scalar(select(SourceRecord).where(SourceRecord.external_id == "1754-62-7"))
    assert record is not None and record.molecule_id == restored.id


def test_split_alias_keeps_the_structure_only_on_request(session: Session) -> None:
    primary = _molecule(session, "103-26-4", "methyl cinnamate", formula="C10H10O2")
    duplicate = _molecule(session, "1754-62-7", "methyl cinnamate")
    merge_molecules(session, primary, [duplicate])

    restored = split_alias(session, "1754-62-7", keep_structure=True)

    assert restored.inchi_key == KEY
    assert restored.formula == "C10H10O2"


def test_split_alias_copies_descriptor_evidence(session: Session) -> None:
    ingestor = Ingestor(session)
    ingestor.ingest(
        get_adapter("flavornet").parse("cas\tname\tdescriptors\n103-26-4\tx\tflower, wax\n")
    )
    session.add(Molecule(cas="1754-62-7", preferred_name="y"))
    session.flush()
    primary = session.scalar(select(Molecule).where(Molecule.cas == "103-26-4"))
    duplicate = session.scalar(select(Molecule).where(Molecule.cas == "1754-62-7"))
    assert primary is not None and duplicate is not None
    primary.inchi_key = KEY
    duplicate.inchi_key = KEY
    session.flush()
    merge_molecules(session, primary, [duplicate])
    assert len(primary.descriptor_links) == 2

    restored = split_alias(session, "1754-62-7")

    assert sorted(link.descriptor.text for link in restored.descriptor_links) == ["flower", "wax"]


def test_split_alias_refuses_a_cas_that_is_not_an_alias(session: Session) -> None:
    _molecule(session, "103-26-4", "methyl cinnamate")

    with pytest.raises(ValueError):
        split_alias(session, "103-26-4")
    with pytest.raises(ValueError):
        split_alias(session, "9999-99-8")
