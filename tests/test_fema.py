from __future__ import annotations

from pathlib import Path

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.fema_profile import (
    FemaProfile,
    build_rows,
    parse_annotations,
    resolve_cids,
    write_csv,
)


def _annotation(name: str, profile: str, cids: list[int]) -> dict[str, object]:
    return {
        "SourceName": "Flavor and Extract Manufacturers Association (FEMA)",
        "Name": name,
        "URL": f"https://www.femaflavor.org/flavor-library/{name.lower().replace(',', '')}",
        "Data": [
            {
                "TOCHeading": {"type": "Compound", "#TOCHeading": "FEMA Flavor Profile"},
                "Name": "FEMA Flavor Profile",
                "Value": {"StringWithMarkup": [{"String": profile}]},
            }
        ],
        "LinkedRecords": {"CID": cids},
    }


_PAGE = {
    "Annotations": {
        "Annotation": [
            _annotation(
                "2,3,5,6-TETRAMETHYLPYRAZINE", "Cocoa, Coffee, Green, Mocha, Roast", [14296]
            ),
            _annotation("VANILLIN", "Vanilla", [1183]),
        ],
        "TotalPages": 1,
    }
}


def test_a_profile_becomes_one_row_per_linked_compound() -> None:
    page = {
        "Annotations": {
            "Annotation": [_annotation("SOMETHING", "Fruity, Green", [11, 22])],
            "TotalPages": 1,
        }
    }

    rows = parse_annotations(page)

    assert [(row.cid, row.profile) for row in rows] == [
        (11, "Fruity, Green"),
        (22, "Fruity, Green"),
    ]
    assert rows[0].source_url.endswith("/something")


def test_the_whole_index_is_walked_page_by_page() -> None:
    from olfactory_map.ingest import fema_profile

    pages: list[int] = []

    def fake_fetch(url: str, data=None, **_kwargs):
        pages.append(int((data or {}).get("page", 1)))
        payload = dict(_PAGE)
        payload["Annotations"] = dict(_PAGE["Annotations"], TotalPages=2)
        return payload

    rows = fema_profile.harvest(fetch=fake_fetch, delay=0)

    assert pages == [1, 2]
    assert len(rows) == 4


def test_only_molecules_the_index_holds_are_kept() -> None:
    profiles = [
        FemaProfile(cid=1, name="VANILLIN", profile="Vanilla", source_url=""),
        FemaProfile(cid=2, name="UNINDEXED", profile="Fruity", source_url=""),
        FemaProfile(cid=3, name="NO CAS", profile="Green", source_url=""),
    ]

    rows, counts = build_rows(
        profiles, known={"121-33-5"}, cid_to_cas={1: "121-33-5", 2: "99-99-9"}
    )

    assert [row.cas for row in rows] == ["121-33-5"]
    assert rows[0].descriptors == ("vanilla",)
    assert counts == {"profiles": 3, "not_in_index": 2, "no_words": 0, "rows": 1}


def test_a_profile_naming_no_known_percept_is_dropped() -> None:
    """The vocabulary filter is what keeps unclassified strings out of the index."""
    profiles = [FemaProfile(cid=1, name="X", profile="Zzzy", source_url="")]

    rows, counts = build_rows(profiles, known={"100-00-5"}, cid_to_cas={1: "100-00-5"})

    assert rows == []
    assert counts["no_words"] == 1


def test_the_csv_is_what_the_ingest_adapter_reads(tmp_path: Path) -> None:
    profiles = [
        FemaProfile(
            cid=14296,
            name="2,3,5,6-TETRAMETHYLPYRAZINE",
            profile="Cocoa, Coffee, Green, Mocha, Roast",
            source_url="https://www.femaflavor.org/flavor-library/tetramethylpyrazine",
        )
    ]
    rows, _counts = build_rows(profiles, known={"1124-11-4"}, cid_to_cas={14296: "1124-11-4"})
    path = tmp_path / "fema-profiles.csv"
    write_csv(path, rows)

    records = get_adapter("fema").parse(path.read_text(encoding="utf-8-sig"))

    assert [record.cas for record in records] == ["1124-11-4"]
    assert records[0].source_slug == "fema"
    # Read back from the verbatim profile, not from the pre-computed column.
    assert records[0].descriptors == ("cocoa", "coffee", "green", "roast")
    assert records[0].external_id == "cid14296"


def test_a_cid_the_local_cache_cannot_name_asks_pubchem_once(tmp_path: Path) -> None:
    asked: list[list[int]] = []

    def fake_fetch(url: str, data=None, **_kwargs):
        asked.append([int(value) for value in str((data or {}).get("cid", "")).split(",")])
        return {
            "InformationList": {
                "Information": [
                    {"CID": 1183, "Synonym": ["Vanillin", "121-33-5"]},
                    {"CID": 14296, "Synonym": ["2,3,5,6-Tetramethylpyrazine", "1124-11-4"]},
                ]
            }
        }

    cache = tmp_path / "cid-cas.json"
    first = resolve_cids([1183, 14296], cid_cache=cache, fetch=fake_fetch, delay=0)
    second = resolve_cids([1183], cid_cache=cache, fetch=fake_fetch, delay=0)

    assert first == {1183: "121-33-5", 14296: "1124-11-4"}
    assert second == {1183: "121-33-5"}
    assert len(asked) == 1, "the second run should read the cache, not call PubChem again"
