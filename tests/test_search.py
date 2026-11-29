from __future__ import annotations

from fastapi.testclient import TestClient

from olfactory_map.db import session_scope
from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import Molecule

VANILLIN_CAS = "121-33-5"


def _seed_identifiers(client: TestClient) -> None:
    """Molecules carrying the identifiers people actually paste into a search box."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        session.add_all(
            [
                Molecule(
                    cas=VANILLIN_CAS,
                    preferred_name="Vanillin",
                    iupac_name="4-hydroxy-3-methoxybenzaldehyde",
                    inchi_key="MWOOGOJBHIARFG-UHFFFAOYSA-N",
                    formula="C8H8O3",
                    smiles="COc1cc(C=O)ccc1O",
                ),
                Molecule(
                    cas="103-26-4",
                    preferred_name="methyl cinnamate",
                    inchi_key="CCRCUPLGCSFEDV-BQYQJAHWSA-N",
                    formula="C10H10O2",
                    smiles="COC(=O)/C=C/c1ccccc1",
                ),
                # The underscore in this name must stay literal inside a LIKE pattern.
                Molecule(cas="100-52-7", preferred_name="benzaldehyde a_b grade"),
                Molecule(cas="106-24-1", preferred_name="geraniol axb grade"),
            ]
        )


def _search(client: TestClient, text: str) -> list[str]:
    response = client.get("/api/v1/molecules", params={"q": text})
    assert response.status_code == 200
    return sorted(item["cas"] for item in response.json()["items"])


def test_free_text_search_covers_formula_and_smiles(client: TestClient) -> None:
    _seed_identifiers(client)

    assert _search(client, "C8H8O3") == [VANILLIN_CAS]
    # Formulas are stored as written upstream, so a lower-case paste still matches.
    assert _search(client, "c8h8o3") == [VANILLIN_CAS]
    assert _search(client, "ccc1O") == [VANILLIN_CAS]


def test_free_text_search_covers_inchikey_with_prefix(client: TestClient) -> None:
    _seed_identifiers(client)

    assert _search(client, "MWOOGOJBHIARFG-UHFFFAOYSA-N") == [VANILLIN_CAS]
    # The 14-character skeleton is what people copy out of a paper.
    assert _search(client, "MWOOGOJBHIARFG") == [VANILLIN_CAS]
    assert _search(client, "CCRCUPLGCSFEDV") == ["103-26-4"]


def test_formula_and_inchikey_only_match_by_prefix(client: TestClient) -> None:
    """Both identify a molecule completely, so a suffix must not match."""
    _seed_identifiers(client)

    assert _search(client, "H8O3") == []
    assert _search(client, "UHFFFAOYSA") == []


def test_free_text_search_matches_descriptor_text(client: TestClient) -> None:
    """Smelling like rose should be findable without knowing the name."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        Ingestor(session).ingest(
            get_adapter("flavornet").parse(
                "CAS\tname\tdescriptors\n106-22-9\tcitronellol\trose, floral\n"
            )
        )

    assert _search(client, "rose") == ["106-22-9"]
    # Case is folded before the descriptor lookup.
    assert _search(client, "Rose") == ["106-22-9"]


def test_free_text_search_treats_like_wildcards_literally(client: TestClient) -> None:
    _seed_identifiers(client)

    assert _search(client, "a_b") == ["100-52-7"]
    assert _search(client, "a%b") == []


def test_blank_query_returns_everything(client: TestClient) -> None:
    _seed_identifiers(client)

    assert client.get("/api/v1/molecules").json()["total"] == 4
    assert client.get("/api/v1/molecules", params={"q": "   "}).json()["total"] == 4
