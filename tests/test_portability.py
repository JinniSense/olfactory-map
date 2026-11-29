from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from olfactory_map.db import create_db_engine, create_session_factory, init_db, session_scope
from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.olfactionbase_pairs import RawReceptorPair
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.ingest.resolutions import seed_resolutions
from olfactory_map.models import (
    Descriptor,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    ReceptorActivity,
    SensorResponseCurve,
    SensorResponsePoint,
    SourceRecord,
)
from olfactory_map.services.portability import (
    FORMAT_NAME,
    FORMAT_VERSION,
    export_index,
    import_index,
    load_export,
    write_export,
)
from olfactory_map.services.vocabulary import seed_vocabulary


def _read(data_dir: Path, name: str) -> str:
    return (data_dir / name).read_text(encoding="utf-8")


def _populate(session: Session, data_dir: Path) -> None:
    """Build a small index that exercises every table in the dump."""
    seed_vocabulary(session)
    seed_resolutions(session)
    ingestor = Ingestor(session)
    ingestor.ingest(get_adapter("flavornet").parse(_read(data_dir, "flavornet_sample.tsv")))
    ingestor.ingest(get_adapter("tgsc").parse(_read(data_dir, "tgsc_sample.csv")))
    ingestor.ingest_sensor_points(
        get_adapter("sensor_csv").parse_sensor_points(_read(data_dir, "sensor_sample.csv"))
    )
    ingestor.ingest_receptor_pairs(
        [RawReceptorPair(cas="121-33-5", receptor="OR1G1", organism="Human")]
    )
    # A merged alias, so the alias table is covered too.
    vanillin = session.scalar(select(Molecule).where(Molecule.cas == "121-33-5"))
    assert vanillin is not None
    session.add(MoleculeCas(molecule_id=vanillin.id, cas="1754-62-7", note="test alias"))
    session.flush()


def _snapshot(session: Session) -> dict[str, int]:
    models = {
        "molecules": Molecule,
        "source_records": SourceRecord,
        "descriptors": Descriptor,
        "descriptor_links": MoleculeDescriptor,
        "receptor_activities": ReceptorActivity,
        "sensor_points": SensorResponsePoint,
        "sensor_curves": SensorResponseCurve,
        "cas_aliases": MoleculeCas,
    }
    return {
        name: int(session.scalar(select(func.count()).select_from(model)) or 0)
        for name, model in models.items()
    }


def test_export_document_shape(session: Session, data_dir: Path) -> None:
    _populate(session, data_dir)

    payload = export_index(session)

    assert payload["format"] == FORMAT_NAME
    assert payload["version"] == FORMAT_VERSION
    assert payload["exported_at"]
    assert {source["slug"] for source in payload["sources"]} >= {"flavornet", "tgsc"}
    assert len(payload["concepts"]) > 0
    assert len(payload["resolutions"]) >= 2

    vanillin = next(row for row in payload["molecules"] if row["cas"] == "121-33-5")
    assert vanillin["preferred_name"] == "Vanillin"
    assert "1754-62-7" in vanillin["cas_aliases"]
    assert {record["source"] for record in vanillin["source_records"]} == {"flavornet", "tgsc"}
    assert any(item["receptor"] == "OR1G1" for item in vanillin["receptor_activities"])
    assert vanillin["sensor_curves"][0]["model"] == "power_law"

    # The tgsc fixture has a record that cannot be aligned; it must survive export.
    assert [item["external_id"] for item in payload["unmatched_records"]] == ["Unobtainium#3"]


def test_export_then_import_reproduces_the_index(
    session: Session, data_dir: Path, tmp_path: Path
) -> None:
    _populate(session, data_dir)
    before = _snapshot(session)
    dump = tmp_path / "index.json"

    written = write_export(session, dump)
    assert written == before["molecules"]

    other_engine = create_db_engine(f"sqlite+pysqlite:///{(tmp_path / 'copy.db').as_posix()}")
    init_db(other_engine)
    with session_scope(create_session_factory(other_engine)) as other:
        stats = import_index(other, load_export(dump))

    assert stats.molecules == before["molecules"]
    assert stats.source_records == before["source_records"]
    assert stats.receptor_activities == before["receptor_activities"]
    assert stats.sensor_curves == before["sensor_curves"]
    assert stats.cas_aliases == before["cas_aliases"]
    assert stats.skipped == 0

    with session_scope(create_session_factory(other_engine)) as other:
        after = _snapshot(other)
    assert after == before
    other_engine.dispose()


def test_import_is_idempotent(session: Session, data_dir: Path, tmp_path: Path) -> None:
    _populate(session, data_dir)
    payload = export_index(session)

    stats = import_index(session, payload)

    assert stats.molecules == 0
    assert stats.skipped > 0
    assert _snapshot(session)["molecules"] == len(payload["molecules"])


def test_import_restores_descriptor_concepts(
    session: Session, data_dir: Path, tmp_path: Path
) -> None:
    _populate(session, data_dir)
    payload = export_index(session)
    dump = tmp_path / "with-concepts.json"
    dump.write_text(json.dumps(payload), encoding="utf-8")

    other_engine = create_db_engine(f"sqlite+pysqlite:///{(tmp_path / 'c.db').as_posix()}")
    init_db(other_engine)
    with session_scope(create_session_factory(other_engine)) as other:
        import_index(other, load_export(dump))
        floral = other.scalar(select(Descriptor).where(Descriptor.normalized == "floral"))
        assert floral is not None
        assert floral.concept is not None
        assert floral.concept.slug == "floral"
    other_engine.dispose()


def test_load_export_rejects_foreign_files(tmp_path: Path) -> None:
    wrong_format = tmp_path / "wrong.json"
    wrong_format.write_text(json.dumps({"format": "something-else", "version": 1}), "utf-8")
    with pytest.raises(ValueError, match="not an olfactory-map export"):
        load_export(wrong_format)

    wrong_version = tmp_path / "old.json"
    wrong_version.write_text(json.dumps({"format": FORMAT_NAME, "version": 999}), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported export version"):
        load_export(wrong_version)


def test_write_export_creates_parent_directories(session: Session, tmp_path: Path) -> None:
    path = tmp_path / "nested" / "deeper" / "index.json"

    write_export(session, path)

    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == FORMAT_NAME
