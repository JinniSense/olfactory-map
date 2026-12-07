from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.db import session_scope
from olfactory_map.models import Molecule, MoleculeName
from olfactory_map.services.dataset import (
    CITATION_NAME,
    CONCEPT_DOI,
    MANIFEST_NAME,
    MOLECULES,
    NAMES_ZH,
    VERSION_DOI,
    build_dataset,
)
from olfactory_map.services.search import find_molecule_by_cas

_STAMP = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


@pytest.fixture()
def seeded(seeded_client: TestClient) -> Iterator[Session]:
    """The cross-source sample index, open in a session of its own."""
    factory = seeded_client.app.state.session_factory  # type: ignore[attr-defined]
    with session_scope(factory) as session:
        yield session


def _build(session: Session, out: Path):
    return build_dataset(
        session,
        out,
        version="9.9.9",
        author="A. Tester",
        generated_at=_STAMP,
    )


def _rows(path: Path) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))


def test_the_package_holds_the_tables_a_citation_needs(seeded: Session, tmp_path: Path) -> None:
    manifest = _build(seeded, tmp_path / "pkg")

    names = {item.name for item in manifest.files}
    assert {MOLECULES, NAMES_ZH, "odor_descriptors.csv", "concepts.csv"} <= names
    assert (tmp_path / "pkg" / MANIFEST_NAME).is_file()
    assert (tmp_path / "pkg" / CITATION_NAME).is_file()
    assert (tmp_path / "pkg" / "README.md").is_file()

    molecules = _rows(tmp_path / "pkg" / MOLECULES)
    assert len(molecules) == len(seeded.scalars(select(Molecule)).all())
    assert {"121-33-5", "138-86-3"} <= {item["cas"] for item in molecules}
    assert _rows(tmp_path / "pkg" / "odor_descriptors.csv")


def test_every_file_matches_the_digest_in_the_manifest(seeded: Session, tmp_path: Path) -> None:
    """A download can be checked: this is what the manifest is for."""
    manifest = _build(seeded, tmp_path / "pkg")
    payload = json.loads((tmp_path / "pkg" / MANIFEST_NAME).read_text(encoding="utf-8"))

    for item in manifest.files:
        data = (tmp_path / "pkg" / item.name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == item.sha256
        assert len(data) == item.bytes_
    assert {entry["name"] for entry in payload["files"]} == {item.name for item in manifest.files}
    assert payload["git_commit"] is None or len(payload["git_commit"]) == 40


def test_the_chinese_name_travels_with_the_row_it_belongs_to(
    seeded: Session, tmp_path: Path
) -> None:
    molecule = find_molecule_by_cas(seeded, "121-33-5")
    assert molecule is not None
    seeded.add(
        MoleculeName(
            molecule_id=molecule.id,
            lang="zh",
            text="香兰素",
            source="review",
            is_preferred=True,
            note="行业通用名",
        )
    )
    seeded.flush()

    _build(seeded, tmp_path / "pkg")

    names = _rows(tmp_path / "pkg" / NAMES_ZH)
    row = next(item for item in names if item["cas"] == "121-33-5")
    assert (row["name"], row["kind"], row["note"]) == ("香兰素", "preferred", "行业通用名")
    molecules = {item["cas"]: item for item in _rows(tmp_path / "pkg" / MOLECULES)}
    assert molecules["121-33-5"]["zh_name"] == "香兰素"


def test_the_english_name_we_found_travels_too(seeded: Session, tmp_path: Path) -> None:
    """A molecule upstream left as a bare CAS keeps its PubChem name across a rebuild."""
    molecule = find_molecule_by_cas(seeded, "64-17-5")
    assert molecule is not None
    molecule.preferred_name = molecule.cas
    seeded.add(
        MoleculeName(
            molecule_id=molecule.id,
            lang="en",
            text="Ethanol",
            source="pubchem",
            is_preferred=True,
        )
    )
    seeded.flush()

    _build(seeded, tmp_path / "pkg")

    molecules = {item["cas"]: item for item in _rows(tmp_path / "pkg" / MOLECULES)}
    assert molecules["64-17-5"]["en_name"] == "Ethanol"
    assert molecules["64-17-5"]["preferred_name"] == "64-17-5"  # upstream's word stands


def test_upstream_payloads_stay_out_of_the_package(seeded: Session, tmp_path: Path) -> None:
    """``export`` carries the raw upstream rows; this package must not."""
    _build(seeded, tmp_path / "pkg")

    assert [path.name for path in (tmp_path / "pkg").glob("*.json")] == [MANIFEST_NAME]


def test_rebuilding_the_same_index_writes_the_same_tables(seeded: Session, tmp_path: Path) -> None:
    first = _build(seeded, tmp_path / "first" / "pkg")
    second = _build(seeded, tmp_path / "second" / "pkg")

    for item in ("molecules.csv", "zh_names.csv", "odor_descriptors.csv", "concepts.csv"):
        assert (tmp_path / "first" / "pkg" / item).read_bytes() == (
            tmp_path / "second" / "pkg" / item
        ).read_bytes()

    assert first.archive is not None and second.archive is not None
    assert first.archive.sha256 == second.archive.sha256


def test_the_archive_holds_the_whole_folder(seeded: Session, tmp_path: Path) -> None:
    """The release upload is one file; unzipping it must give the folder back."""
    manifest = _build(seeded, tmp_path / "pkg")
    assert manifest.archive is not None

    bundle = tmp_path / manifest.archive.name
    with zipfile.ZipFile(bundle) as archive:
        members = sorted(name.split("/", 1)[1] for name in archive.namelist())

    assert members == sorted(path.name for path in (tmp_path / "pkg").iterdir())
    assert "MANIFEST.json" in members and "CITATION.cff" in members


def test_the_readme_and_the_citation_name_the_version(seeded: Session, tmp_path: Path) -> None:
    _build(seeded, tmp_path / "pkg")

    readme = (tmp_path / "pkg" / "README.md").read_text(encoding="utf-8")
    citation = (tmp_path / "pkg" / CITATION_NAME).read_text(encoding="utf-8")
    assert "v9.9.9" in readme
    assert "A. Tester" in readme
    assert 'version: "9.9.9"' in citation
    assert "date-released: 2026-01-02" in citation


def test_the_documents_lead_in_english_for_readers_outside_china(
    seeded: Session, tmp_path: Path
) -> None:
    """A downloader meets the CSVs before the site, so the package explains itself first."""
    _build(seeded, tmp_path / "pkg")

    readme = (tmp_path / "pkg" / "README.md").read_text(encoding="utf-8")
    citation = (tmp_path / "pkg" / CITATION_NAME).read_text(encoding="utf-8")
    english, _, chinese = readme.partition("\n---\n")

    assert english.startswith("# Olfactory Map — dataset")
    assert "## Language" in english
    assert "嗅图" not in english, "the English half must not fall back to Chinese prose"
    assert chinese.lstrip().startswith("# 嗅图 · Olfactory Map 数据集")
    assert 'title: "Olfactory Map:' in citation
    assert "type: dataset" in citation


def test_the_package_names_the_doi_it_was_archived_under(seeded: Session, tmp_path: Path) -> None:
    """A citable package that forgot its own DOI is a package nobody can cite."""
    _build(seeded, tmp_path / "pkg")

    readme = (tmp_path / "pkg" / "README.md").read_text(encoding="utf-8")
    citation = (tmp_path / "pkg" / CITATION_NAME).read_text(encoding="utf-8")

    assert f'doi: "{CONCEPT_DOI}"' in citation
    assert readme.count(f"https://doi.org/{CONCEPT_DOI}") >= 2, "both halves cite it"
    assert VERSION_DOI in readme, "the snapshot DOI is offered for reproduction"
