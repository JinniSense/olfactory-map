from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from olfactory_map.db import session_scope
from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.services.search import find_molecule_by_cas
from olfactory_map.services.vocabulary import seed_vocabulary


def _seed(session: Session, rows: str, smiles: dict[str, str]) -> None:
    seed_vocabulary(session)  # the concept a word belongs to is what the page groups by
    Ingestor(session).ingest(get_adapter("flavornet").parse(rows))
    for cas, value in smiles.items():
        molecule = find_molecule_by_cas(session, cas)
        assert molecule is not None
        molecule.smiles = value
    session.flush()


def test_the_pair_shares_the_word_and_nothing_else(session: Session) -> None:
    """Two alcohols and a benzene ring all "smell of rose"; the ring is the odd one."""
    _seed(
        session,
        "CAS\tname\tdescriptors\n64-17-5\ta\trose\n71-23-8\tb\trose\n71-43-2\tc\trose\n",
        {
            "64-17-5": "CCO",
            "71-23-8": "CCCO",
            "71-43-2": "c1ccccc1",
        },
    )

    from olfactory_map.services.contrast import contrasts

    found = contrasts(session)

    assert len(found) == 1
    pair = found[0]
    assert {pair.a, pair.b} == {"64-17-5", "71-43-2"}  # the ring, not the near-twin
    assert pair.score == 0.0
    assert pair.terms == ("rose",)
    assert pair.members == 3


def test_a_concept_with_two_members_is_not_a_choice(session: Session) -> None:
    _seed(
        session,
        "CAS\tname\tdescriptors\n64-17-5\ta\trose\n71-43-2\tc\trose\n",
        {"64-17-5": "CCO", "71-43-2": "c1ccccc1"},
    )

    from olfactory_map.services.contrast import contrasts

    assert contrasts(session) == []


def test_the_page_shows_both_structures_and_the_score(seeded_client: TestClient) -> None:
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        _seed(
            session,
            "CAS\tname\tdescriptors\n71-23-8\ta\trose\n71-43-2\tb\trose\n111-65-9\tc\trose\n",
            {"71-23-8": "CCCO", "71-43-2": "c1ccccc1", "111-65-9": "CCCCCCCC"},
        )
        for cas, smiles in (("71-23-8", "CCCO"), ("71-43-2", "c1ccccc1"), ("111-65-9", "CCCCCCCC")):
            molecule = find_molecule_by_cas(session, cas)
            assert molecule is not None
            molecule.smiles = smiles

    body = seeded_client.get("/contrasts").text

    assert "气味相投，结构不像" in body
    assert "相似度 0%" in body
    assert "rose" in body
    # Both halves are drawn, not just named.
    assert body.count('class="contrast-side"') >= 2
    assert "71-43-2" in body and "111-65-9" in body


def test_the_vocabulary_page_points_at_the_contrasts(seeded_client: TestClient) -> None:
    body = seeded_client.get("/vocabulary").text

    assert "气味相投" in body
    assert "/contrasts" in body
