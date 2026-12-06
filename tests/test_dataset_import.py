from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from olfactory_map.db import create_db_engine, ensure_schema, session_scope
from olfactory_map.models import (
    Descriptor,
    DescriptorConcept,
    Industry,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    MoleculeIndustry,
    MoleculeName,
    Receptor,
    ReceptorActivity,
    SourceRecord,
)
from olfactory_map.services.dataset import build_dataset
from olfactory_map.services.dataset_import import import_dataset


@pytest.fixture()
def seeded(seeded_client: TestClient) -> Iterator[Session]:
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        yield session


@pytest.fixture()
def package(seeded: Session, tmp_path: Path) -> Path:
    """A data package built from the sample index, with one Chinese name added."""
    vanillin = seeded.scalars(select(Molecule).where(Molecule.cas == "121-33-5")).one()
    seeded.add(
        MoleculeName(
            molecule_id=vanillin.id,
            lang="zh",
            text="香兰素",
            source="review",
            is_preferred=True,
        )
    )
    industry = Industry(slug="food", name_zh="食品加工", summary="发酵与热加工")
    seeded.add(industry)
    seeded.flush()
    # The hazard sentence is the one payload field the package carries, so the
    # rebuilt site keeps its badges; give this molecule one to prove it survives.
    record = seeded.scalars(
        select(SourceRecord).where(SourceRecord.molecule_id == vanillin.id)
    ).first()
    assert record is not None
    record.payload = {**(record.payload or {}), "hazard": "有毒", "note": "IDLH 1200 ppm"}
    seeded.add(
        MoleculeIndustry(
            molecule_id=vanillin.id,
            industry_id=industry.id,
            role="热加工与美拉德",
            note="香兰素，烘焙香草",
            position=0,
        )
    )
    seeded.flush()
    out = tmp_path / "pkg"
    build_dataset(seeded, out, version="t")
    return out


def _counts(session: Session) -> dict[str, int]:
    def count(model: type) -> int:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)

    return {
        "molecules": count(Molecule),
        "cas_aliases": count(MoleculeCas),
        "names": count(MoleculeName),
        "concepts": count(DescriptorConcept),
        "descriptors": count(Descriptor),
        "links": count(MoleculeDescriptor),
        "receptors": count(Receptor),
        "activities": count(ReceptorActivity),
        "records": count(SourceRecord),
        "industries": count(Industry),
        "industry_links": count(MoleculeIndustry),
    }


def test_the_package_rebuilds_the_index_it_came_from(
    seeded: Session, package: Path, tmp_path: Path
) -> None:
    """This is what the deployment job does; if it drifts, the site would too."""
    before = _counts(seeded)

    engine = create_db_engine(f"sqlite+pysqlite:///{(tmp_path / 'fresh.db').as_posix()}")
    ensure_schema(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        with factory() as fresh:
            stats = import_dataset(fresh, package)
            fresh.commit()

            assert _counts(fresh) == before
            assert stats.molecules == before["molecules"]

            # Spot-check what the pages lean on, not just the row counts.
            vanillin = fresh.scalars(select(Molecule).where(Molecule.cas == "121-33-5")).one()
            assert vanillin.preferred_name == "Vanillin"
            assert {name.text for name in vanillin.names} == {"香兰素"}
            assert vanillin.descriptor_links, "descriptors must survive the round trip"
            assert any(link.descriptor.concept for link in vanillin.descriptor_links), (
                "terms must come back filed under their concept"
            )
            # The odourless-gas layer leans on this: no hazard in the package, no
            # badge on the site the deployment job rebuilds from it.
            hazards = [
                (record.payload or {}).get("hazard")
                for record in vanillin.source_records
                if record.payload
            ]
            assert "有毒" in hazards
    finally:
        engine.dispose()


def test_importing_twice_does_not_double_anything(seeded: Session, package: Path) -> None:
    before = _counts(seeded)
    second = import_dataset(seeded, package)

    assert _counts(seeded) == before
    assert (second.molecules, second.descriptors, second.records) == (0, 0, 0)


def test_a_missing_file_says_which_one(seeded: Session, package: Path, tmp_path: Path) -> None:
    lonely = tmp_path / "lonely"
    shutil.copytree(package, lonely)
    (lonely / "molecules.csv").unlink()

    with pytest.raises(FileNotFoundError, match=r"molecules\.csv"):
        import_dataset(seeded, lonely)
