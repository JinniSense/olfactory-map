from __future__ import annotations

from pathlib import Path

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.fetch import fetch_flavornet
from olfactory_map.ingest.flavornet_html import (
    merge_index_and_info,
    parse_odorant_index,
    parse_odorant_info,
    render_tsv,
)


def _read(data_dir: Path, name: str) -> str:
    return (data_dir / name).read_text(encoding="utf-8")


def test_parse_index_table(data_dir: Path) -> None:
    rows = parse_odorant_index(_read(data_dir, "flavornet_index.html"))

    assert [row.cas for row in rows] == ["121-33-5", "64-17-5", "78-70-6"]
    assert rows[0].primary_name == "vanillin"
    assert rows[0].names == ("vanillin", "4-hydroxy-3-methoxybenzaldehyde")
    assert rows[0].molecular_weight == 152.0
    assert rows[1].names == ("ethanol",)


def test_parse_info_page_extracts_percepts_only(data_dir: Path) -> None:
    info = parse_odorant_info(_read(data_dir, "flavornet_info.html"))

    assert info is not None
    assert info.cas == "121-33-5"
    assert info.name == "vanillin"
    assert info.synonyms == "4-hydroxy-3-methoxybenzaldehyde"
    assert info.molecular_weight == 152.0
    assert info.percepts == ("vanilla",)


def test_render_tsv_roundtrips_through_the_adapter(data_dir: Path) -> None:
    rows = parse_odorant_index(_read(data_dir, "flavornet_index.html"))
    info = parse_odorant_info(_read(data_dir, "flavornet_info.html"))
    assert info is not None
    merged = merge_index_and_info(rows, {info.cas: info})

    tsv = render_tsv(merged)
    records = get_adapter("flavornet").parse(tsv)

    assert [record.cas for record in records] == ["121-33-5", "64-17-5", "78-70-6"]
    assert records[0].descriptors == ("vanilla",)
    assert records[1].descriptors == ()
    assert records[0].external_id == "121-33-5"


def test_adapter_accepts_raw_html_pages(data_dir: Path) -> None:
    adapter = get_adapter("flavornet")

    index_records = adapter.parse(_read(data_dir, "flavornet_index.html"))
    assert len(index_records) == 3
    assert index_records[0].name == "vanillin"

    info_records = adapter.parse(_read(data_dir, "flavornet_info.html"))
    assert len(info_records) == 1
    assert info_records[0].descriptors == ("vanilla",)


def test_merge_prefers_the_detail_page_title() -> None:
    """Index anchors are alias lists; splitting them on commas truncates names."""
    index = (
        "<table><tr><td class=cs>13360-65-1</td><td class=m>136</td>"
        '<td class=sp>&nbsp;</td><td class=o><a href="info/13360-65-1.html">'
        "2,5-dimethyl-3-ethylpyrazine, 3-ethyl-2,5-dimethylpyrazine</a></td></tr></table>"
    )
    info_page = (
        "<p class=title>2,5-dimethyl-3-ethylpyrazine<br>"
        "<span class=title2>3-ethyl-2,5-dimethylpyrazine</span></p>"
        "<p class=cas>CAS 13360-65-1 - MW 136.0</p><p>Percepts: potato</p>"
    )

    rows = parse_odorant_index(index)
    assert rows[0].primary_name == "2"  # what naive comma splitting produces

    info = parse_odorant_info(info_page)
    assert info is not None
    merged = merge_index_and_info(rows, {info.cas: info})

    assert merged[0].name == "2,5-dimethyl-3-ethylpyrazine"


def test_fetch_flavornet_is_offline_testable(data_dir: Path) -> None:
    index = _read(data_dir, "flavornet_index.html")
    requested: list[str] = []

    def fake_fetch(url: str) -> str:
        requested.append(url)
        if "/info/" in url:
            cas = url.rsplit("/", 1)[-1].removesuffix(".html")
            return (
                f"<p class=title>odorant {cas}<br><span class=title2>synonyms {cas}</span></p>"
                f"<p class=cas>CAS {cas} - MW 100.0</p><p>Percepts: vanilla</p>"
            )
        return index

    tsv, result = fetch_flavornet(limit=2, delay=0, fetch=fake_fetch)

    assert result.rows == 2
    assert result.detail_pages == 2
    assert result.failed == []
    assert len(requested) == 3  # index + two detail pages
    assert tsv.startswith("cas\tname\tsynonyms\tmolecular_weight\todor_descriptors")
    assert "vanilla" in tsv


def test_fetch_flavornet_records_failed_detail_pages(data_dir: Path) -> None:
    index = _read(data_dir, "flavornet_index.html")

    def fake_fetch(url: str) -> str:
        if "/info/" in url:
            raise OSError("network down")
        return index

    tsv, result = fetch_flavornet(limit=2, delay=0, fetch=fake_fetch)

    assert result.detail_pages == 0
    assert result.failed == ["121-33-5", "64-17-5"]
    # Index rows still make it into the TSV, just without percepts.
    assert "121-33-5\tvanillin" in tsv
