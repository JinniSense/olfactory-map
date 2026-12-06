from __future__ import annotations

import csv
from importlib import import_module
from pathlib import Path
from urllib.error import HTTPError

import pytest

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pubchem_odor import (
    HarvestStats,
    OdorAnnotation,
    Odorant,
    build_odorants,
    descriptor_terms,
    fetch_cas,
    harvest,
    is_odorless,
    parse_annotations,
    select_elements,
    write_csv,
)


class _Body:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> _Body:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


_ANNOTATION_PAGE = {
    "Annotations": {
        "Annotation": [
            {
                "SourceName": "Hazardous Substances Data Bank (HSDB)",
                "Name": "METHYL IODIDE",
                "URL": "https://pubchem.ncbi.nlm.nih.gov/source/hsdb/1",
                "LicenseURL": "https://www.nlm.nih.gov/web_policies.html",
                "Data": [
                    {
                        "Value": {
                            "StringWithMarkup": [
                                {"String": "Pungent, ether-like odor."},
                            ]
                        }
                    }
                ],
                "LinkedRecords": {"CID": [6328]},
            },
            {
                "SourceName": "Hazardous Substances Data Bank (HSDB)",
                "Name": "SODIUM IODIDE",
                "Data": [{"Value": {"StringWithMarkup": [{"String": "ODORLESS"}]}}],
                "LinkedRecords": {"CID": [5238]},
            },
            {
                "SourceName": "Hazardous Substances Data Bank (HSDB)",
                "Name": "SODIUM CHLORIDE",
                "Data": [{"Value": {"StringWithMarkup": [{"String": "Salty taste"}]}}],
                "LinkedRecords": {"CID": [5234]},
            },
        ],
        "TotalPages": 1,
    }
}


def _fake_fetch(url: str, data=None, **_kwargs):
    if "pug_view" in url:
        return _ANNOTATION_PAGE
    if "property" in url:
        return {
            "PropertyTable": {
                "Properties": [
                    {
                        "CID": 6328,
                        "MolecularFormula": "CH3I",
                        "SMILES": "CI",
                        "InChIKey": "INQOMBQAUSQDDS-UHFFFAOYSA-N",
                        "Title": "Methyl iodide",
                    },
                    {
                        "CID": 5238,
                        "MolecularFormula": "INa",
                        "SMILES": "[Na+].[I-]",
                        "InChIKey": "FVAUCKIRQBBSSJ-UHFFFAOYSA-M",
                        "Title": "Sodium iodide",
                    },
                    {
                        # A salt: two fragments, so it is not a single odour molecule.
                        "CID": 5234,
                        "MolecularFormula": "ClH.Na",
                        "SMILES": "[Na+].[Cl-]",
                        "InChIKey": "FAPWRFPIFSIZLT-UHFFFAOYSA-M",
                        "Title": "Sodium chloride",
                    },
                ]
            }
        }
    return {
        "InformationList": {
            "Information": [
                {"CID": 6328, "Synonym": ["Methyl iodide", "74-88-4"]},
                {"CID": 5234, "Synonym": ["7647-14-5", "Sodium chloride"]},
            ]
        }
    }


def test_one_annotation_becomes_one_row_per_linked_compound() -> None:
    rows = parse_annotations(_ANNOTATION_PAGE)

    assert [(row.cid, row.smell) for row in rows] == [
        (6328, "Pungent, ether-like odor."),
        (5238, "ODORLESS"),
        (5234, "Salty taste"),
    ]
    assert rows[0].source.startswith("Hazardous Substances Data Bank")


def test_prose_becomes_the_words_our_vocabulary_knows() -> None:
    # HSDB writes sentences; only words already in the concept vocabulary may come out.
    assert descriptor_terms("Pungent, ether-like odor.") == ("pungent", "ether")
    assert descriptor_terms("Odor resembling decayed horseradish") == ("decayed", "horseradish")
    # "Aromatic odor" is the benzene-like note HSDB uses for 88 records.
    assert descriptor_terms("SLIGHT AROMATIC ODOR") == ("aromatic",)


def test_a_plural_finds_its_singular() -> None:
    """HSDB writes "amines", "esters", "mercaptans"; the vocabulary writes the singular."""
    assert descriptor_terms("Fishy, amine-like") == ("fishy", "amine")
    assert descriptor_terms("Odor of amines and esters") == ("amine", "ester")


def test_a_description_that_names_no_percept_yields_no_words() -> None:
    assert descriptor_terms("MILD ODOR") == ()
    assert descriptor_terms("PLEASANT CHARACTERISTIC ODOR") == ()


def test_an_odorless_entry_is_dropped_rather_than_imported() -> None:
    assert is_odorless("ODORLESS")
    assert is_odorless("Practically odorless")
    assert is_odorless("none")
    assert is_odorless("NO APPRECIABLE ODOR")
    assert is_odorless("No characteristic odor")
    assert not is_odorless("Pungent odor")
    # Having no *objectionable* odour still means it smells.
    assert not is_odorless("No objectionable odor")


def test_harvest_keeps_the_smelly_single_molecule_and_counts_the_rest() -> None:
    stats = HarvestStats()
    rows = harvest(fetch=_fake_fetch, stats=stats)

    assert [row.name for row in rows] == ["Methyl iodide"]
    assert rows[0].cas == "74-88-4"
    assert rows[0].descriptors == ("pungent", "ether")
    # Sodium iodide says "ODORLESS"; sodium chloride is two fragments (a salt).
    assert stats.odorless == 1
    assert stats.multi_component == 1


def test_select_elements_answers_the_question_with_data() -> None:
    rows = [
        Odorant(
            1,
            "Methyl iodide",
            "74-88-4",
            "CH3I",
            "CI",
            "K",
            "Pungent",
            ("C", "H", "I"),
            ("pungent",),
        ),
        Odorant(
            2, "Iodoform", "75-47-8", "CHI3", "CI(I)I", "K", "Disagreeable", ("C", "H", "I"), ()
        ),
        Odorant(
            3,
            "Hydrogen selenide",
            "7783-07-5",
            "H2Se",
            "[SeH2]",
            "K",
            "Horseradish",
            ("H", "Se"),
            ("horseradish",),
        ),
        Odorant(4, "Ethanol", "64-17-5", "C2H6O", "CCO", "K", "Sweet", ("C", "H", "O"), ("sweet",)),
    ]

    assert [row.cid for row in select_elements(rows, ["I", "Se"])] == [1, 3]


def test_a_transient_gateway_error_is_retried(monkeypatch) -> None:
    """One 502 from PubChem must not throw away a thousand-request harvest."""
    module = import_module("olfactory_map.ingest.pubchem_odor")
    responses: list[object] = [
        HTTPError("https://example.invalid", 502, "Bad Gateway", None, None),  # type: ignore[arg-type]
        _Body(b'{"ok": "yes"}'),
    ]
    delays: list[float] = []

    def fake_urlopen(request, **_kwargs):
        answer = responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(module, "urlopen", fake_urlopen)

    assert module.fetch_json("https://example.invalid", sleep=delays.append) == {"ok": "yes"}
    assert len(delays) == 1


def test_a_missing_record_is_not_retried(monkeypatch) -> None:
    module = import_module("olfactory_map.ingest.pubchem_odor")
    delays: list[float] = []

    def fake_urlopen(request, **_kwargs):
        raise HTTPError("https://example.invalid", 404, "Not Found", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(module, "urlopen", fake_urlopen)

    with pytest.raises(HTTPError):
        module.fetch_json("https://example.invalid", sleep=delays.append)
    assert delays == []


def test_records_of_one_substance_agree_on_its_name() -> None:
    """Siblings sharing a registry number must not be named after a supplier code."""
    systematic = (
        "(1S,3R,4R,7R,9R,11R,15S,16S,17R,18S,33R,36R,37S)-33-[(2S,3R,4R,5R,6S)"
        "-4-amino-3,5-dihydroxy-6-methyloxan-2-yl]oxy-1,3,4,7,9,11,17,37-octahydroxy"
    )
    annotations = [
        OdorAnnotation(
            cid=1,
            name="NYSTATIN",
            smell="Odorless when pure",
            source="s",
            source_url="",
            license_url="",
        ),
        OdorAnnotation(
            cid=2, name="NYSTATIN", smell="Musty odor", source="s", source_url="", license_url=""
        ),
        OdorAnnotation(
            cid=3,
            name="SCHEMBL27414419",
            smell="Musty odor",
            source="s",
            source_url="",
            license_url="",
        ),
    ]
    properties = {
        cid: {
            "CID": cid,
            "MolecularFormula": "C47H75NO17",
            "SMILES": "CC",
            "InChIKey": f"K{cid}",
            "Title": title,
        }
        for cid, title in (
            (1, "Nystatin"),
            (2, systematic),
            (3, "Schembl27414419"),
        )
    }

    rows = build_odorants(
        annotations,
        properties=properties,
        cas_by_cid={1: "1400-61-9", 2: "1400-61-9", 3: "1400-61-9"},
        synonyms_by_cid={2: ("Nystatin",), 3: ()},
    )

    assert [row.name for row in rows] == ["Nystatin", "Nystatin"]


def test_a_record_without_a_number_takes_the_one_its_namesakes_agree_on() -> None:
    """Six CAS-less nystatin records would otherwise be six pages of one drug."""
    annotations = [
        OdorAnnotation(
            cid=1, name="NYSTATIN", smell="Musty odor", source="s", source_url="", license_url=""
        ),
        OdorAnnotation(
            cid=2, name="NYSTATIN", smell="Musty odor", source="s", source_url="", license_url=""
        ),
        OdorAnnotation(
            cid=3, name="MYSTERY", smell="Musty odor", source="s", source_url="", license_url=""
        ),
    ]
    properties = {
        cid: {
            "CID": cid,
            "MolecularFormula": "C2H6",
            "SMILES": "CC",
            "InChIKey": f"K{cid}",
            "Title": title,
        }
        for cid, title in ((1, "Nystatin"), (2, "Nystatin"), (3, "Mystery"))
    }
    stats = HarvestStats()

    rows = build_odorants(
        annotations,
        properties=properties,
        cas_by_cid={1: "1400-61-9"},
        stats=stats,
    )

    assert [row.cas for row in rows] == [None, "1400-61-9", "1400-61-9"]
    assert stats.cas_by_name == 1


def test_a_name_with_two_numbers_answers_nothing() -> None:
    """Two registry numbers under one name is a question, not an answer."""
    annotations = [
        OdorAnnotation(
            cid=1, name="X", smell="Musty odor", source="s", source_url="", license_url=""
        ),
        OdorAnnotation(
            cid=2, name="X", smell="Musty odor", source="s", source_url="", license_url=""
        ),
        OdorAnnotation(
            cid=3, name="X", smell="Musty odor", source="s", source_url="", license_url=""
        ),
    ]
    properties = {
        cid: {
            "CID": cid,
            "MolecularFormula": "C2H6",
            "SMILES": "CC",
            "InChIKey": f"K{cid}",
            "Title": f"X{cid}",
        }
        for cid in (1, 2, 3)
    }

    rows = build_odorants(
        annotations,
        properties=properties,
        cas_by_cid={1: "100-00-1", 2: "100-00-2"},
    )

    assert [row.cas for row in rows] == ["100-00-1", "100-00-2", None]


def test_the_registry_number_survives_a_prefix() -> None:
    """DSSTox writes ``CAS-1400-61-9``; matching only bare numbers lost nystatin."""
    payload = {
        "InformationList": {
            "Information": [
                {"CID": 6708468, "Synonym": ["nystatin", "CAS-1400-61-9"]},
                {"CID": 6328, "Synonym": ["Methyl iodide", "74-88-4"]},
            ]
        }
    }

    assert fetch_cas([6708468, 6328], fetch=lambda *_a, **_k: payload) == {
        6708468: "1400-61-9",
        6328: "74-88-4",
    }


def test_the_pool_keeps_one_row_per_pubchem_record(tmp_path: Path) -> None:
    """Seven CIDs of the same substance must stay seven rows, keyed by CID."""
    rows = harvest(fetch=_fake_fetch)
    path = tmp_path / "pool.csv"

    write_csv(path, rows)

    records = get_adapter("pubchem_odor").parse(path.read_text(encoding="utf-8"))
    assert [record.external_id for record in records] == ["cid6328"]
    assert records[0].cas == "74-88-4"


def test_the_candidate_csv_is_what_the_ingest_adapter_reads(tmp_path: Path) -> None:
    rows = harvest(fetch=_fake_fetch)
    path = tmp_path / "odor-element-gaps.csv"

    write_csv(path, rows)

    with path.open(encoding="utf-8", newline="") as handle:
        header = next(csv.reader(handle))
    assert header[0] == "cas" and "descriptors" in header
    records = get_adapter("pubchem_odor").parse(path.read_text(encoding="utf-8"))
    assert [(record.cas, record.name, record.descriptors) for record in records] == [
        ("74-88-4", "Methyl iodide", ("pungent", "ether"))
    ]
