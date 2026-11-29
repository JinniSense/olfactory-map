from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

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
