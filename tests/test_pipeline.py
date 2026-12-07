from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import (
    Descriptor,
    Molecule,
    MoleculeDescriptor,
    SensorResponseCurve,
    SourceRecord,
)
from olfactory_map.services.descriptors import normalize_term
from olfactory_map.services.stats import collect_stats
from olfactory_map.services.vocabulary import build_term_index, seed_vocabulary


def _read(data_dir: Path, name: str) -> str:
    return (data_dir / name).read_text(encoding="utf-8")


def test_cas_alignment_joins_sources_onto_one_molecule(session: Session, data_dir: Path) -> None:
    ingestor = Ingestor(session)
    first = ingestor.ingest(get_adapter("flavornet").parse(_read(data_dir, "flavornet_sample.tsv")))
    second = ingestor.ingest(get_adapter("tgsc").parse(_read(data_dir, "tgsc_sample.csv")))

    assert first.seen == 3
    assert first.molecules_created == 3
    assert first.unmatched == 0
    assert second.molecules_created == 0
    assert second.molecules_matched == 2
    assert second.unmatched == 1

    vanillin = session.scalar(select(Molecule).where(Molecule.cas == "121-33-5"))
    assert vanillin is not None
    assert vanillin.preferred_name == "Vanillin"
    assert {record.source.slug for record in vanillin.source_records} == {"flavornet", "tgsc"}
    texts = {link.descriptor.text for link in vanillin.descriptor_links}
    assert {"vanilla", "sweet", "creamy", "balsamic"} <= texts

    snapshot = collect_stats(session)
    assert snapshot.molecules == 3
    assert snapshot.multi_source_molecules == 2
    assert snapshot.unmatched_records == 1
    assert {source.slug: source.records for source in snapshot.sources} == {
        "flavornet": 3,
        "tgsc": 3,
    }


def test_ingest_is_idempotent(session: Session, data_dir: Path) -> None:
    adapter = get_adapter("flavornet")
    records = adapter.parse(_read(data_dir, "flavornet_sample.tsv"))

    Ingestor(session).ingest(records)
    repeat = Ingestor(session).ingest(records)

    assert repeat.created == 0
    assert repeat.skipped == 3
    assert repeat.descriptors_linked == 0
    assert len(session.scalars(select(SourceRecord)).all()) == 3
    assert len(session.scalars(select(Molecule)).all()) == 3


def test_zh_descriptors_link_to_concepts(session: Session, data_dir: Path) -> None:
    seed_vocabulary(session)
    Ingestor(session).ingest(get_adapter("zh_supplement").parse(_read(data_dir, "zh_sample.csv")))

    links = session.scalars(
        select(MoleculeDescriptor)
        .join(Descriptor, Descriptor.id == MoleculeDescriptor.descriptor_id)
        .where(Descriptor.lang == "zh")
    ).all()
    assert {link.descriptor.text for link in links} == {"香草", "甜香", "柑橘", "青草"}
    assert {link.descriptor.concept.slug for link in links} == {
        "vanilla",
        "sweet",
        "citrus",
        "green",
    }


def test_reingest_corrects_a_name_from_the_same_record(session: Session) -> None:
    """Re-parsing an upstream export must be able to fix its own old names."""
    adapter = get_adapter("flavornet")
    ingestor = Ingestor(session)
    ingestor.ingest(adapter.parse("cas\tname\n13360-65-1\t2\n"))

    ingestor.ingest(
        adapter.parse("cas\tname\n13360-65-1\t2,5-dimethyl-3-ethylpyrazine\n"), force=True
    )

    molecule = session.scalar(select(Molecule).where(Molecule.cas == "13360-65-1"))
    assert molecule is not None
    assert molecule.preferred_name == "2,5-dimethyl-3-ethylpyrazine"


def test_reingest_does_not_clobber_a_name_from_another_source(session: Session) -> None:
    adapter = get_adapter("flavornet")
    Ingestor(session).ingest(adapter.parse("cas\tname\n121-33-5\tvanillin\n"))
    curated = session.scalar(select(Molecule).where(Molecule.cas == "121-33-5"))
    assert curated is not None
    curated.preferred_name = "4-hydroxy-3-methoxybenzaldehyde"
    session.flush()

    Ingestor(session).ingest(adapter.parse("cas\tname\n121-33-5\tvanilin\n"), force=True)

    molecule = session.scalar(select(Molecule).where(Molecule.cas == "121-33-5"))
    assert molecule is not None
    assert molecule.preferred_name == "4-hydroxy-3-methoxybenzaldehyde"


def test_zh_adapter_maps_chinese_headers(session: Session, data_dir: Path) -> None:
    records = get_adapter("zh_supplement").parse(_read(data_dir, "zh_sample.csv"))
    assert records[0].name == "香兰素"
    assert records[0].cas == "121-33-5"
    assert records[0].descriptors == ("香草", "甜香")
    assert records[0].source_slug == "zh_supplement"


def _curated_csv() -> str:
    repo = Path(__file__).resolve().parents[1]
    return (repo / "data" / "curated_odorants.csv").read_text(encoding="utf-8")


def test_the_curated_source_carries_the_odorants_the_flavour_libraries_never_had() -> None:
    """Flavornet and OlfactionBase hold no halogen, selenium, phosphorus or pyrazine."""
    records = get_adapter("curated").parse(_curated_csv())

    assert len(records) == 29
    assert {record.source_slug for record in records} == {"curated"}
    # A row without a CAS would be keyed by its name and never line up with PubChem.
    assert all(record.cas for record in records)
    assert len({record.cas for record in records}) == len(records)
    assert all(record.descriptors for record in records)


def test_every_curated_descriptor_is_a_word_the_vocabulary_knows() -> None:
    """An unclassified term still reaches the page, but no concept ever collects it."""
    index = build_term_index()
    unknown = sorted(
        {
            term
            for record in get_adapter("curated").parse(_curated_csv())
            for term in record.descriptors
            if ("en", normalize_term(term)) not in index
        }
    )

    assert unknown == []


def test_sensor_points_fit_power_law_curve(session: Session, data_dir: Path) -> None:
    ingestor = Ingestor(session)
    ingestor.ingest(get_adapter("flavornet").parse(_read(data_dir, "flavornet_sample.tsv")))
    stats = ingestor.ingest_sensor_points(
        get_adapter("sensor_csv").parse_sensor_points(_read(data_dir, "sensor_sample.csv"))
    )

    assert stats.sensor_points == 3
    assert stats.curves_fitted == 1

    curve = session.scalar(select(SensorResponseCurve))
    assert curve is not None
    assert curve.sensor.device == "MOS-8"
    assert curve.sensor.channel == "1"
    assert curve.model == "power_law"
    assert curve.n_points == 3
    assert curve.r2 > 0.99
    assert curve.params["a"] == pytest.approx(0.4, rel=0.02)
    assert curve.params["b"] == pytest.approx(0.5, rel=0.02)


def test_sensor_points_create_a_cas_stub_molecule(session: Session, data_dir: Path) -> None:
    """A lab export with a valid CAS seeds a stub molecule that sources can enrich later."""
    stats = Ingestor(session).ingest_sensor_points(
        get_adapter("sensor_csv").parse_sensor_points(_read(data_dir, "sensor_sample.csv"))
    )
    assert stats.seen == 3
    assert stats.molecules_created == 1
    assert stats.sensor_points == 3
    assert stats.curves_fitted == 1

    molecule = session.scalar(select(Molecule).where(Molecule.cas == "121-33-5"))
    assert molecule is not None
    assert molecule.preferred_name == "121-33-5"
    assert molecule.descriptor_links == []
