from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.db import session_scope
from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.olfactionbase_pairs import (
    RawReceptorPair,
    fetch_pairs,
    parse_page_count,
    parse_pairs_csv,
    parse_pairs_page,
    render_pairs_csv,
)
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import Molecule, Receptor, ReceptorActivity
from olfactory_map.services.receptors import build_spectra


def _read(data_dir: Path, name: str) -> str:
    return (data_dir / name).read_text(encoding="utf-8")


def test_parse_pairs_page_keeps_the_facts(data_dir: Path) -> None:
    pairs = parse_pairs_page(_read(data_dir, "olfactionbase_pairs.html"))

    assert len(pairs) == 2  # the row without a valid CAS is dropped
    first = pairs[0]
    assert first.cas == "75-07-0"
    assert first.receptor == "MOR261-1"
    assert first.organism == "Mus musculus"
    assert first.cid == 177
    assert first.uniprot == "Q8VGP6"
    assert first.genbank == "NM_146988"
    assert first.evidence_ref == "olfactionbase:12:1189"


def test_parse_page_count_reads_the_pagination(data_dir: Path) -> None:
    assert parse_page_count(_read(data_dir, "olfactionbase_pairs.html")) == 3
    assert parse_page_count("<html><body>no pager</body></html>") == 1


def test_csv_roundtrip(data_dir: Path) -> None:
    pairs = parse_pairs_page(_read(data_dir, "olfactionbase_pairs.html"))

    restored = parse_pairs_csv(render_pairs_csv(pairs))

    assert restored == pairs


def test_fetch_pairs_walks_the_pages_offline(data_dir: Path) -> None:
    page = _read(data_dir, "olfactionbase_pairs.html")
    requested: list[str] = []

    def fake_fetch(url: str) -> str:
        requested.append(url)
        return page

    csv_text, result = fetch_pairs(max_pages=2, delay=0, fetch=fake_fetch)

    assert result.pages == 2
    assert result.rows == 4  # two per page
    assert len(requested) == 2
    assert csv_text.startswith("cas,receptor,organism,cid,uniprot,genbank,evidence_ref")


def test_fetch_pairs_records_a_broken_page(data_dir: Path) -> None:
    page = _read(data_dir, "olfactionbase_pairs.html")

    def fake_fetch(url: str) -> str:
        if "page=2" in url:
            raise OSError("boom")
        return page

    _, result = fetch_pairs(max_pages=2, delay=0, fetch=fake_fetch)

    assert result.failed_pages == [2]
    assert result.rows == 2


def test_pairs_ingest_creates_receptors_and_activities(session: Session) -> None:
    pairs = [
        RawReceptorPair(cas="121-33-5", receptor="OR1G1", organism="Human"),
        RawReceptorPair(cas="121-33-5", receptor="OR52D1", organism="Human"),
        RawReceptorPair(cas="64-17-5", receptor="OR1G1", organism="Human"),
    ]

    stats = Ingestor(session).ingest_receptor_pairs(pairs)

    assert stats.seen == 3
    assert stats.receptors_created == 2
    assert stats.receptor_activities == 3
    assert stats.unmatched == 0
    assert session.scalar(select(Molecule).where(Molecule.cas == "64-17-5")) is not None

    receptor = session.scalar(select(Receptor).where(Receptor.symbol == "OR1G1"))
    assert receptor is not None
    assert receptor.family == "OR"
    assert receptor.species == "Human"
    assert {
        activity.molecule.cas
        for activity in session.scalars(
            select(ReceptorActivity).where(ReceptorActivity.receptor_id == receptor.id)
        )
    } == {"121-33-5", "64-17-5"}


def test_repeated_pair_ingest_is_idempotent(session: Session) -> None:
    pairs = [RawReceptorPair(cas="121-33-5", receptor="OR1G1", organism="Human")]
    ingestor = Ingestor(session)

    ingestor.ingest_receptor_pairs(pairs)
    second = ingestor.ingest_receptor_pairs(pairs)

    assert second.receptor_activities == 0
    assert second.skipped == 1
    assert len(session.scalars(select(ReceptorActivity)).all()) == 1


def test_pairs_ingest_reports_unmatched_records(session: Session) -> None:
    stats = Ingestor(session).ingest_receptor_pairs(
        [RawReceptorPair(cas="9999-99-8", receptor="OR1G1")]
    )

    assert stats.unmatched == 1
    assert stats.receptor_activities == 0


def test_adapter_exposes_pairs_parsing(data_dir: Path) -> None:
    pairs = get_adapter("olfactionbase").parse_pairs(
        render_pairs_csv(parse_pairs_page(_read(data_dir, "olfactionbase_pairs.html")))
    )

    assert [pair.receptor for pair in pairs] == ["MOR261-1", "OR52D1"]


def test_a_lift_is_measured_against_the_catalogue_background() -> None:
    """0.6 of a receptor's ligands against 0.1 of the catalogue is a lift of 6."""
    spectra = build_spectra(
        [(1, "fruity", "果香", 3), (1, "sweet", "甜香", 2)],
        ligands={1: 5},
        described={1: 5},
        meta={1: ("OR1G1", "OR", "Human")},
        background={"fruity": 100, "sweet": 200},
        total=1000,
    )

    reading = spectra[0].readings[0]
    assert reading.concept == "fruity"
    assert reading.share == pytest.approx(0.6)
    assert reading.lift == pytest.approx(6.0)


def test_a_concept_on_a_single_ligand_is_not_a_reading() -> None:
    """One ligand out of fifty beats every background, so it would top every spectrum."""
    spectra = build_spectra(
        [(1, "perfumy", "香水", 1), (1, "peach", "果香", 2)],
        ligands={1: 5},
        described={1: 5},
        meta={1: ("OR1G1", "OR", "Human")},
        background={"perfumy": 5, "peach": 40},
        total=1000,
    )

    assert [reading.concept for reading in spectra[0].readings] == ["peach"]


def test_a_receptor_with_too_little_evidence_gets_no_spectrum() -> None:
    spectra = build_spectra(
        [(1, "fruity", "果香", 2)],
        ligands={1: 2},
        described={1: 2},
        meta={1: ("OR1G1", "OR", "Human")},
        background={"fruity": 100},
        total=1000,
    )

    assert spectra == []


def _or1g1_with_shared_citrus(seeded_client: TestClient) -> None:
    """Give OR1G1 three described ligands, two of which smell of citrus."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        ingestor = Ingestor(session)
        ingestor.ingest(
            get_adapter("flavornet").parse(
                "CAS\tname\tdescriptors\n106-24-1\tGeraniol\tcitrus, floral\n"
            )
        )
        ingestor.ingest_receptor_pairs(
            [
                RawReceptorPair(cas="106-24-1", receptor="OR1G1", organism="Human"),
                RawReceptorPair(cas="138-86-3", receptor="OR1G1", organism="Human"),
            ]
        )


def test_the_page_shows_what_a_receptors_ligands_smell_of(seeded_client: TestClient) -> None:
    _or1g1_with_shared_citrus(seeded_client)

    page = seeded_client.get("/spectrum").text

    assert "受体气味谱" in page
    assert "OR1G1" in page
    assert "富集倍数" in page
    # The block travels with the receptor too, so nobody has to find this page first.
    detail = seeded_client.get("/receptors/OR1G1").text
    assert "它的配体闻起来像什么" in detail


def test_the_api_returns_the_same_spectrum(seeded_client: TestClient) -> None:
    _or1g1_with_shared_citrus(seeded_client)

    items = seeded_client.get("/api/v1/receptor-spectra").json()

    or1g1 = next(item for item in items if item["symbol"] == "OR1G1")
    assert or1g1["described"] >= 2
    reading = or1g1["readings"][0]
    assert {"concept", "category", "ligands", "share", "lift"} <= set(reading)
    assert reading["lift"] > 1.0, "citrus is rarer among two-molecule receptors than here"
    assert (
        seeded_client.get("/api/v1/receptor-spectra?receptor=OR1G1").json()[0]["symbol"] == "OR1G1"
    )
