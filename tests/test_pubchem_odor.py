from __future__ import annotations

import csv
from pathlib import Path

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pubchem_odor import (
    HarvestStats,
    Odorant,
    descriptor_terms,
    harvest,
    is_odorless,
    parse_annotations,
    select_elements,
    write_csv,
)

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


def test_a_description_that_names_no_percept_yields_no_words() -> None:
    assert descriptor_terms("MILD ODOR") == ()
    assert descriptor_terms("SLIGHT AROMATIC ODOR") == ()


def test_an_odorless_entry_is_dropped_rather_than_imported() -> None:
    assert is_odorless("ODORLESS")
    assert is_odorless("Practically odorless")
    assert is_odorless("none")
    assert not is_odorless("Pungent odor")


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
