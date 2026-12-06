from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeDescriptor,
    MoleculeIndustry,
    Source,
    SourceRecord,
)
from olfactory_map.services.industries import (
    IndustryRow,
    detail,
    load,
    overview,
    read_csv,
)


def _row(slug: str, role: str, cas: str, note: str = "") -> IndustryRow:
    return IndustryRow(
        industry_slug=slug,
        industry_zh={"pcb": "PCB 与电子", "textile": "纺织与印染"}.get(slug, slug),
        role=role,
        cas=cas,
        name="",
        note=note,
        industry_en="",
        summary=f"{slug} 的气味来源",
        reference="NIOSH Pocket Guide",
    )


def _molecule(session: Session, cas: str, name: str) -> Molecule:
    molecule = Molecule(cas=cas, preferred_name=name)
    session.add(molecule)
    session.commit()
    return molecule


def _smell(session: Session, molecule: Molecule, smell: str) -> None:
    source = Source(slug="pubchem_odor", name="PubChem Odor")
    session.add(source)
    session.flush()
    session.add(
        SourceRecord(
            source_id=source.id,
            external_id=molecule.cas,
            molecule_id=molecule.id,
            match_method="cas",
            payload={"smell": smell},
        )
    )
    session.commit()


def test_the_map_keeps_the_process_step_it_came_from(session: Session) -> None:
    _molecule(session, "67-63-0", "Isopropanol")
    _molecule(session, "7664-39-3", "Hydrogen fluoride")

    stats = load(
        session,
        [
            _row("pcb", "光刻与显影", "67-63-0", "异丙醇清洗板面"),
            _row("pcb", "蚀刻与清洗", "7664-39-3", "氢氟酸蚀刻玻璃"),
        ],
    )
    session.commit()

    assert (stats.industries, stats.links_created) == (1, 2)
    industry, steps = detail(session, "pcb") or (None, ())
    assert industry is not None
    assert [step.role for step in steps] == ["光刻与显影", "蚀刻与清洗"]
    assert [molecule.name for molecule in steps[1].molecules] == ["Hydrogen fluoride"]
    assert steps[0].molecules[0].note == "异丙醇清洗板面"


def test_a_missing_molecule_is_reported_not_invented(session: Session) -> None:
    """The map may only point at chemistry the index already holds."""
    stats = load(session, [_row("pcb", "蚀刻与清洗", "1330-20-7")])
    session.commit()

    assert stats.links_created == 0
    assert stats.missing_molecules == ["1330-20-7"]
    assert session.query(MoleculeIndustry).count() == 0


def test_loading_twice_updates_instead_of_duplicating(session: Session) -> None:
    _molecule(session, "67-63-0", "Isopropanol")
    load(session, [_row("pcb", "光刻与显影", "67-63-0", "旧注释")])
    session.commit()

    stats = load(session, [_row("pcb", "光刻与显影", "67-63-0", "新注释")])
    session.commit()

    assert stats.links_created == 0
    assert stats.links_updated == 1
    assert session.query(MoleculeIndustry).count() == 1
    _industry, steps = detail(session, "pcb") or (None, ())
    assert steps[0].molecules[0].note == "新注释"


def test_overview_counts_molecules_and_steps(session: Session) -> None:
    _molecule(session, "67-63-0", "Isopropanol")
    _molecule(session, "108-88-3", "Toluene")
    load(
        session,
        [
            _row("pcb", "光刻与显影", "67-63-0"),
            _row("pcb", "光刻与显影", "108-88-3"),
            _row("textile", "印花与清洗", "108-88-3"),
        ],
    )
    session.commit()

    rows = {row.slug: row for row in overview(session)}

    assert rows["pcb"].molecules == 2
    assert rows["pcb"].steps == 1
    assert rows["textile"].molecules == 1


def test_detail_quotes_the_upstream_smell_sentence(session: Session) -> None:
    molecule = _molecule(session, "7664-39-3", "Hydrogen fluoride")
    _smell(session, molecule, "Strong, irritating odor")
    load(session, [_row("pcb", "蚀刻与清洗", "7664-39-3")])
    session.commit()

    _industry, steps = detail(session, "pcb") or (None, ())

    assert steps[0].molecules[0].smell == "Strong, irritating odor"


def test_the_csv_reader_skips_rows_without_a_key(tmp_path: Path) -> None:
    path = tmp_path / "industries.csv"
    path.write_text(
        "industry_slug,industry_zh,role,cas,name,note,industry_en,summary,reference\n"
        'pcb,PCB 与电子,蚀刻与清洗,7664-39-3,Hydrogen fluoride,"HF 蚀刻",,,\n'
        "pcb,PCB 与电子,蚀刻与清洗,,,没有 CAS 的行,,,\n",
        encoding="utf-8",
    )

    rows = read_csv(path)

    assert len(rows) == 1
    assert rows[0].cas == "7664-39-3"
    assert rows[0].role == "蚀刻与清洗"


def test_the_industry_pages_explain_a_process(client: TestClient, session: Session) -> None:
    _molecule(session, "67-63-0", "Isopropanol")
    load(session, [_row("pcb", "光刻与显影", "67-63-0", "异丙醇清洗板面")])
    session.commit()

    index = client.get("/industries")
    assert index.status_code == 200
    assert "PCB 与电子" in index.text

    page = client.get("/industries/pcb")
    assert page.status_code == 200
    assert "光刻与显影" in page.text
    assert "异丙醇清洗板面" in page.text
    assert "Isopropanol" in page.text

    assert client.get("/industries/nope").status_code == 404


def test_the_industry_page_translates_the_word_not_the_concept(
    client: TestClient, session: Session
) -> None:
    """``paint`` is 油漆味; 化学 is only the concept it is filed under, not a translation."""
    molecule = _molecule(session, "108-88-3", "Toluene")
    concept = session.scalars(
        select(DescriptorConcept).where(DescriptorConcept.slug == "chemical")
    ).first()
    if concept is None:
        concept = DescriptorConcept(slug="chemical", category="化学")
        session.add(concept)
        session.flush()
    descriptor = session.scalars(select(Descriptor).where(Descriptor.text == "paint")).first()
    if descriptor is None:
        descriptor = Descriptor(lang="en", text="paint", normalized="paint", concept_id=concept.id)
        session.add(descriptor)
        session.flush()
    session.add(
        MoleculeDescriptor(molecule_id=molecule.id, descriptor_id=descriptor.id, source_id=None)
    )
    load(session, [_row("pcb", "光刻与显影", "108-88-3")])
    session.commit()

    page = client.get("/industries/pcb").text

    assert "油漆味" in page
    assert "paint" in page
    # The concept name must never stand where the word's translation belongs.
    assert "化学 paint" not in page


def test_a_molecule_page_links_back_to_its_industries(client: TestClient, session: Session) -> None:
    _molecule(session, "67-63-0", "Isopropanol")
    load(session, [_row("pcb", "光刻与显影", "67-63-0")])
    session.commit()

    page = client.get("/molecules/67-63-0").text

    assert "行业" in page
    assert "/industries/pcb" in page
