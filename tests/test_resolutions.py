from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.ingest.resolutions import (
    NameResolver,
    ResolutionEntry,
    canonical_source_slug,
    load_resolutions,
    parse_resolutions,
    resolution_rows,
    seed_resolutions,
)
from olfactory_map.models import Molecule, NameResolution, SourceRecord

ADJUDICATED = """raw_name,source_db,cas_number,preferred_name
butanol,flavornet,71-36-3,1-butanol
butanol,flavornet,78-92-2,2-butanol
"""


def test_packaged_table_is_valid() -> None:
    entries = load_resolutions()

    assert {entry.cas for entry in entries} >= {"71-36-3", "78-92-2", "2497-25-8"}
    assert all(entry.preferred_name.strip() for entry in entries)
    assert all(entry.source_slug == "flavornet" for entry in entries)

    # One CAS may appear under several raw names, but not twice for the same pair.
    keys = [(entry.raw_name, entry.source_slug, entry.cas) for entry in entries]
    assert len(keys) == len(set(keys))


def test_parse_accepts_display_names_and_drops_invalid_rows() -> None:
    entries = parse_resolutions(
        "raw_name,source_db,cas_number,preferred_name\n"
        "butanol,Flavornet,71-36-3,1-butanol\n"
        "bad,Flavornet,not-a-cas,x\n"
        "nope,Flavornet,64-17-5,\n"
        ",flavornet,64-17-5,ethanol\n"
    )

    assert len(entries) == 1
    assert entries[0].source_slug == "flavornet"
    assert canonical_source_slug("TGSC (The Good Scents Company)") == "tgsc"


def test_duplicate_rows_keep_the_more_complete_name() -> None:
    entries = parse_resolutions(
        "raw_name,source_db,cas_number,preferred_name\n"
        "butanol,flavornet,71-36-3,butanol\n"
        "butanol,flavornet,71-36-3,1-butanol\n"
    )

    assert [(entry.cas, entry.preferred_name) for entry in entries] == [("71-36-3", "1-butanol")]


def test_seed_is_idempotent_and_updates_changed_names(session: Session) -> None:
    first = seed_resolutions(session)
    second = seed_resolutions(session)

    assert first.created == len(load_resolutions())
    assert second.created == 0 and second.updated == 0

    changed = seed_resolutions(
        session,
        [ResolutionEntry("butanol", "flavornet", "71-36-3", "n-butanol")],
    )
    assert changed.updated == 1
    row = session.scalar(select(NameResolution).where(NameResolution.cas == "71-36-3"))
    assert row is not None and row.preferred_name == "n-butanol"


def test_resolver_treats_multiple_cas_as_ambiguous(session: Session) -> None:
    seed_resolutions(session)
    resolver = NameResolver.from_session(session)

    assert resolver.cas_for("BUTANOL", "flavornet") is None
    assert resolver.cas_for("butanol", None) is None  # no global entry
    assert resolver.preferred_name_for("butanol", "flavornet", "78-92-2") == "2-butanol"
    assert resolver.preferred_name_for("butanol", "flavornet", "71-36-3") == "1-butanol"
    assert resolver.preferred_name_for("butanol", "tgsc", "71-36-3") is None


def test_unambiguous_name_gets_a_cas(session: Session) -> None:
    seed_resolutions(session, [ResolutionEntry("ethyl alcohol", "flavornet", "64-17-5", "ethanol")])
    ingestor = Ingestor(session)

    stats = ingestor.ingest(
        get_adapter("flavornet").parse("cas\tname\todor_descriptors\n\tethyl alcohol\twine\n")
    )

    assert stats.names_resolved == 1
    assert stats.unmatched == 0
    molecule = session.scalar(select(Molecule).where(Molecule.cas == "64-17-5"))
    assert molecule is not None
    assert molecule.preferred_name == "ethanol"
    record = session.scalar(select(SourceRecord).where(SourceRecord.molecule_id == molecule.id))
    assert record is not None and record.match_method == "resolution"


def test_ambiguous_name_without_cas_stays_unmatched(session: Session) -> None:
    seed_resolutions(session)
    ingestor = Ingestor(session)

    stats = ingestor.ingest(
        get_adapter("flavornet").parse("cas\tname\todor_descriptors\n\tbutanol\tsweet\n")
    )

    assert stats.unmatched == 1
    assert stats.names_resolved == 0
    assert session.scalar(select(Molecule)) is None


def test_ambiguous_name_is_renamed_to_the_adjudicated_one(session: Session) -> None:
    seed_resolutions(session)
    ingestor = Ingestor(session)

    ingestor.ingest(
        get_adapter("flavornet").parse(
            "cas\tname\todor_descriptors\n"
            "71-36-3\tbutanol\tmedicine, fruit\n"
            "78-92-2\tbutanol\twine\n"
        )
    )

    names = {
        molecule.cas: molecule.preferred_name for molecule in session.scalars(select(Molecule))
    }
    assert names == {"71-36-3": "1-butanol", "78-92-2": "2-butanol"}


def test_no_resolve_keeps_raw_names(session: Session) -> None:
    seed_resolutions(session)
    ingestor = Ingestor(session, resolve_names=False)

    ingestor.ingest(
        get_adapter("flavornet").parse("cas\tname\todor_descriptors\n78-92-2\tbutanol\twine\n")
    )

    molecule = session.scalar(select(Molecule))
    assert molecule is not None and molecule.preferred_name == "butanol"


def test_resolution_does_not_overwrite_a_curated_name(session: Session) -> None:
    seed_resolutions(session)
    ingestor = Ingestor(session)
    ingestor.ingest(get_adapter("flavornet").parse("cas\tname\n78-92-2\tbutanol\n"))
    curated = session.scalar(select(Molecule).where(Molecule.cas == "78-92-2"))
    assert curated is not None
    curated.preferred_name = "sec-butanol"
    session.flush()

    ingestor.ingest(get_adapter("flavornet").parse("cas\tname\n78-92-2\tbutanol\n"), force=True)

    assert curated.preferred_name == "sec-butanol"


def test_resolution_rows_feed_the_api(session: Session) -> None:
    seed_resolutions(session)

    rows = resolution_rows(session)

    assert len(rows) == len(load_resolutions())
    assert {(row["raw_name"], row["source"], row["cas"]) for row in rows} >= {
        ("butanol", "flavornet", "71-36-3"),
        ("butanol", "flavornet", "78-92-2"),
    }


@pytest.mark.parametrize("name", ["butanol", "n-butanol", "1-butanol"])
def test_resolver_matches_normalized_names(session: Session, name: str) -> None:
    seed_resolutions(session, [ResolutionEntry(name, "flavornet", "71-36-3", "1-butanol")])
    resolver = NameResolver.from_session(session)

    assert resolver.cas_for(f"  {name.upper()} ", "flavornet") == "71-36-3"


def test_resolution_rows_are_empty_before_seeding(session: Session) -> None:
    assert resolution_rows(session) == []
    assert NameResolver.from_session(session).is_empty
