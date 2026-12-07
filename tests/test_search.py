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


def test_a_chinese_smell_word_finds_the_concept_it_names(seeded_client: TestClient) -> None:
    """「柑橘」 is not written on any English descriptor row; the vocabulary knows it does."""
    hits = _search(seeded_client, "柑橘")

    assert "138-86-3" in hits, "limonene is described as citrus in the Chinese supplement"
    as_concept = seeded_client.get("/api/v1/molecules", params={"concept": "citrus"}).json()
    assert hits == sorted(item["cas"] for item in as_concept["items"])


def test_the_page_says_when_a_query_was_answered_as_a_concept(seeded_client: TestClient) -> None:
    page = seeded_client.get("/", params={"q": "柑橘"}).text

    assert "同时按概念" in page
    assert "citrus" in page


def test_a_name_is_still_a_name(seeded_client: TestClient) -> None:
    """Expansion must not turn every query into a concept lookup."""
    hits = _search(seeded_client, "Vanillin")

    assert hits == ["121-33-5"], "an exact name still pins exactly one molecule"


def test_the_concept_picker_is_labelled_in_chinese(seeded_client: TestClient) -> None:
    """The value stays the slug (it is a URL parameter); the label is what people read."""
    page = seeded_client.get("/").text

    assert '<option value="fruity"' in page
    assert "果香 · fruity" in page


def test_a_word_mined_from_our_own_prose_finds_its_concept(seeded_client: TestClient) -> None:
    """溶剂味 is written in the hazard notes; the vocabulary learned it, so search knows it."""
    hits = _search(seeded_client, "溶剂味")
    as_concept = seeded_client.get("/api/v1/molecules", params={"concept": "ethereal"}).json()

    assert hits == sorted(item["cas"] for item in as_concept["items"])
    assert hits == ["64-17-5"], "ethanol is the only ethereal sample"


def test_free_text_search_covers_formula_and_smiles(client: TestClient) -> None:
    _seed_identifiers(client)

    assert _search(client, "C8H8O3") == [VANILLIN_CAS]
    # Formulas are stored as written upstream, so a lower-case paste still matches.
    assert _search(client, "c8h8o3") == [VANILLIN_CAS]
    assert _search(client, "ccc1O") == [VANILLIN_CAS]


def test_free_text_search_reaches_the_iupac_name(client: TestClient) -> None:
    """A systematic name from a paper should find the molecule."""
    _seed_identifiers(client)

    assert _search(client, "4-hydroxy-3-methoxybenzaldehyde") == [VANILLIN_CAS]
    assert _search(client, "4-HYDROXY-3-METHOXYBENZALDEHYDE") == [VANILLIN_CAS]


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


def _names(client: TestClient, **params: str) -> list[str]:
    response = client.get("/api/v1/molecules", params=params)
    assert response.status_code == 200
    return [item["preferred_name"] for item in response.json()["items"]]


def test_search_ranks_exact_then_prefix_then_substring(client: TestClient) -> None:
    """Searching "vanil" must not answer with "Acetovanillone" first."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        session.add_all(
            [
                Molecule(cas="498-02-2", preferred_name="Acetovanillone"),
                Molecule(cas="121-33-5", preferred_name="Vanillin"),
                Molecule(cas="498-00-0", preferred_name="Vanillyl alcohol"),
            ]
        )

    assert _names(client, q="vanillin") == ["Vanillin"]
    # Alphabetically "Acetovanillone" comes first; it only contains the query.
    assert _names(client, q="vanil") == ["Vanillin", "Vanillyl alcohol", "Acetovanillone"]


def test_search_ranks_name_matches_above_descriptor_only(client: TestClient) -> None:
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        Ingestor(session).ingest(
            get_adapter("flavornet").parse(
                "CAS\tname\tdescriptors\n106-22-9\tcitronellol\tgeraniol, rose\n"
            )
        )
        session.add(Molecule(cas="106-24-1", preferred_name="Geraniol"))

    # "citronellol" merely smells of geraniol; the molecule called geraniol wins.
    assert _names(client, q="geraniol") == ["Geraniol", "citronellol"]


def test_search_prefers_the_molecule_covered_by_more_sources(client: TestClient) -> None:
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        ingestor = Ingestor(session)
        ingestor.ingest(
            get_adapter("flavornet").parse(
                "CAS\tname\tdescriptors\n121-34-6\tVanillic acid\tsweet\n"
                "121-33-5\tVanillin\tvanilla\n"
            )
        )
        ingestor.ingest(
            get_adapter("tgsc").parse("cas,name,odor_descriptors\n121-33-5,Vanillin,vanilla\n")
        )

    # Same prefix tier, so cross-source coverage decides: two sources beat one,
    # even though "Vanillic acid" sorts first.
    assert _names(client, q="vanil") == ["Vanillin", "Vanillic acid"]


def test_browsing_without_a_query_stays_alphabetical(client: TestClient) -> None:
    """Filters keep a stable order; only a search re-ranks."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        session.add_all(
            [
                Molecule(cas="111-11-1", preferred_name="rose"),
                Molecule(cas="222-22-2", preferred_name="alpha rose"),
                Molecule(cas="333-33-3", preferred_name="beta"),
            ]
        )

    assert _names(client) == ["alpha rose", "beta", "rose"]
    # The same rows, searched: the exact name wins over the alphabetical order.
    assert _names(client, q="rose") == ["rose", "alpha rose"]
