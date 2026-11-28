from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import Molecule
from olfactory_map.services.audit import audit
from olfactory_map.services.vocabulary import seed_vocabulary


def _read(data_dir: Path, name: str) -> str:
    return (data_dir / name).read_text(encoding="utf-8")


def test_audit_reports_unmatched_conflicts_and_vocabulary_gaps(
    session: Session, data_dir: Path
) -> None:
    seed_vocabulary(session)
    ingestor = Ingestor(session)
    ingestor.ingest(get_adapter("flavornet").parse(_read(data_dir, "flavornet_sample.tsv")))
    ingestor.ingest(get_adapter("tgsc").parse(_read(data_dir, "tgsc_sample.csv")))

    # Two molecules claiming the same name, and a descriptor outside the vocabulary.
    session.add(Molecule(cas="100-52-7", preferred_name="Vanillin", formula="C7H6O"))
    ingestor.ingest(
        get_adapter("zh_supplement").parse("cas,名称,气味\n138-86-3,柠檬烯,柑橘，轮胎味\n")
    )
    session.flush()

    report = audit(session, limit=10)

    assert [record.external_id for record in report.unmatched] == ["Unobtainium#3"]
    assert report.unmatched[0].source == "tgsc"

    names = {conflict.name: conflict.cas_numbers for conflict in report.name_conflicts}
    assert names == {"vanillin": ("100-52-7", "121-33-5")}

    gaps = {(gap.lang, gap.text) for gap in report.descriptor_gaps}
    assert ("zh", "轮胎味") in gaps
    assert ("zh", "柑橘") not in gaps  # known vocabulary term

    assert report.coverage.total == 4
    assert report.coverage.formula == 1
    assert report.coverage.complete == 0
    assert report.coverage.complete_ratio == 0


def test_audit_marks_complete_molecules(session: Session) -> None:
    session.add(
        Molecule(
            cas="121-33-5",
            preferred_name="vanillin",
            formula="C8H8O3",
            smiles="COC1=C(C=CC(=C1)C=O)O",
            inchi_key="MWOOGOJBHIARFG-UHFFFAOYSA-N",
        )
    )
    session.flush()

    coverage = audit(session).coverage

    assert (coverage.total, coverage.complete, coverage.complete_ratio) == (1, 1, 1.0)


def test_audit_on_empty_index(session: Session) -> None:
    report = audit(session)

    assert report.unmatched == []
    assert report.name_conflicts == []
    assert report.descriptor_gaps == []
    assert report.coverage.total == 0
    assert report.coverage.complete_ratio == 0.0
