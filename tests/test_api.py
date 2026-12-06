from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from olfactory_map.db import session_scope
from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.olfactionbase_pairs import RawReceptorPair
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import Molecule, Source, SourceRecord
from olfactory_map.services.merge import merge_molecules


def test_health(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_the_app_keeps_fastapi_telemetry_off(client: TestClient) -> None:
    """0.165's middleware calls opentelemetry's get_logger, which 1.46 made keyword-only.

    The app exports no telemetry, so the middleware is switched off at construction;
    without that every request raises TypeError on opentelemetry-api >= 1.46.
    """
    native = client.app._native_telemetry  # type: ignore[attr-defined]
    assert native.enabled() is False


def test_search_by_name_and_cas(seeded_client: TestClient) -> None:
    by_name = seeded_client.get("/api/v1/molecules", params={"q": "vanil"})
    assert by_name.status_code == 200
    payload = by_name.json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["cas"] == "121-33-5"
    assert "vanilla" in item["descriptors_en"]
    assert item["sources"] == ["flavornet", "tgsc", "zh_supplement"]

    by_cas = seeded_client.get("/api/v1/molecules", params={"q": "138-86-3"})
    assert [entry["preferred_name"] for entry in by_cas.json()["items"]] == ["Limonene"]


def test_filter_by_descriptor_and_source(seeded_client: TestClient) -> None:
    zh_vanilla = seeded_client.get("/api/v1/molecules", params={"descriptor": "香草"})
    assert [entry["cas"] for entry in zh_vanilla.json()["items"]] == ["121-33-5"]

    tgsc_only = seeded_client.get("/api/v1/molecules", params={"source": "tgsc"})
    assert tgsc_only.json()["total"] == 2

    en_only = seeded_client.get("/api/v1/molecules", params={"descriptor": "香草", "lang": "en"})
    assert en_only.json()["total"] == 0


def test_molecule_detail_exposes_all_four_axes(seeded_client: TestClient) -> None:
    response = seeded_client.get("/api/v1/molecules/121-33-5")
    assert response.status_code == 200
    detail = response.json()

    assert detail["preferred_name"] == "Vanillin"
    assert {ref["source"] for ref in detail["external_refs"]} == {
        "flavornet",
        "tgsc",
        "zh_supplement",
    }
    assert all(ref["match_method"] == "cas" for ref in detail["external_refs"])

    concepts = {descriptor["concept_slug"] for descriptor in detail["descriptors"]}
    assert {"vanilla", "sweet", "creamy", "balsamic"} <= concepts
    assert {"香草", "甜香"} <= {descriptor["text"] for descriptor in detail["descriptors"]}

    # The same term asserted by two sources is one row with both attributions.
    keys = [(descriptor["lang"], descriptor["text"]) for descriptor in detail["descriptors"]]
    assert len(keys) == len(set(keys))
    vanilla = next(
        descriptor
        for descriptor in detail["descriptors"]
        if (descriptor["lang"], descriptor["text"]) == ("en", "vanilla")
    )
    assert vanilla["sources"] == ["flavornet", "tgsc"]

    curves = detail["sensor_curves"]
    assert len(curves) == 1
    curve = curves[0]
    assert curve["device"] == "MOS-8"
    assert curve["channel"] == "1"
    assert curve["sensor_type"] == "MOS"
    assert curve["cas"] == "121-33-5"
    assert curve["model"] == "power_law"
    assert curve["n_points"] == 3
    assert curve["r2"] > 0.99
    assert curve["params"]["a"] == pytest.approx(0.4, rel=0.02)
    assert curve["params"]["b"] == pytest.approx(0.5, rel=0.02)


def test_unknown_molecule_returns_404(seeded_client: TestClient) -> None:
    assert seeded_client.get("/api/v1/molecules/50-00-0").status_code == 404
    assert seeded_client.get("/api/v1/molecules/not-a-cas").status_code == 404


def test_a_recorded_hazard_travels_with_the_molecule(client: TestClient) -> None:
    """An e-nose consumer needs the danger next to the name, not only on the page."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        source = Source(slug="hazard_gas", name="无味危险气体")
        molecule = Molecule(cas="630-08-0", preferred_name="Carbon Monoxide")
        session.add_all([source, molecule])
        session.flush()
        session.add(
            SourceRecord(
                source_id=source.id,
                external_id="630-08-0",
                raw_name="Carbon Monoxide",
                molecule_id=molecule.id,
                match_method="cas",
                payload={"hazard": "有毒", "note": "IDLH 1200 ppm"},
            )
        )

    detail = client.get("/api/v1/molecules/630-08-0").json()

    assert detail["hazard"] == {"label": "有毒", "note": "IDLH 1200 ppm"}


def test_a_molecule_without_a_hazard_says_so_by_leaving_it_null(client: TestClient) -> None:
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        session.add(Molecule(cas="121-33-5", preferred_name="Vanillin"))

    assert client.get("/api/v1/molecules/121-33-5").json()["hazard"] is None


def test_descriptor_vocabulary_endpoints(seeded_client: TestClient) -> None:
    zh = seeded_client.get("/api/v1/descriptors", params={"lang": "zh", "q": "花香"})
    texts = {entry["text"] for entry in zh.json()}
    assert texts == {"花香", "花香味", "花香调"}
    assert {entry["concept_slug"] for entry in zh.json()} == {"floral"}

    concepts = seeded_client.get("/api/v1/descriptors/concepts")
    floral = next(entry for entry in concepts.json() if entry["slug"] == "floral")
    assert floral["category"] == "花香"
    langs = {descriptor["lang"] for descriptor in floral["descriptors"]}
    assert langs == {"zh", "en"}


def test_concept_filter_matches_every_term_in_the_concept(seeded_client: TestClient) -> None:
    # Every vanilla-ish molecule is reachable from either language.
    by_slug = seeded_client.get("/api/v1/molecules", params={"concept": "vanilla"})
    by_zh = seeded_client.get("/api/v1/molecules", params={"concept": "香草"})
    assert [item["cas"] for item in by_zh.json()["items"]] == [
        item["cas"] for item in by_slug.json()["items"]
    ]
    assert by_zh.json()["total"] >= 1

    # "floral" has no direct term in the fixture, only the concept.
    floral = seeded_client.get("/api/v1/molecules", params={"concept": "floral"})
    assert floral.status_code == 200
    assert floral.json()["total"] == 0

    assert (
        seeded_client.get("/api/v1/molecules", params={"concept": "不存在的概念"}).json()["total"]
        == 0
    )


def test_concept_filter_respects_language(seeded_client: TestClient) -> None:
    zh = seeded_client.get("/api/v1/molecules", params={"concept": "vanilla", "lang": "zh"})
    en = seeded_client.get("/api/v1/molecules", params={"concept": "vanilla", "lang": "en"})

    assert [item["cas"] for item in zh.json()["items"]] == ["121-33-5"]
    assert en.json()["total"] == 1


def test_category_filter_covers_a_whole_scent_family(client: TestClient) -> None:
    """A scent is rarely one concept: 花香 must reach 紫罗兰 as well as 玫瑰."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        Ingestor(session).ingest(
            get_adapter("flavornet").parse(
                "CAS\tname\tdescriptors\n106-24-1\tgeraniol\trose\n108-95-2\tionone\tviolet\n"
            )
        )

    narrow = client.get("/api/v1/molecules", params={"concept": "floral"}).json()
    assert [item["cas"] for item in narrow["items"]] == ["106-24-1"]

    # The family label and any concept inside it both resolve to the group.
    for value in ("花香", "floral", "violet"):
        family = client.get("/api/v1/molecules", params={"category": value}).json()
        assert sorted(item["cas"] for item in family["items"]) == ["106-24-1", "108-95-2"], value

    assert client.get("/api/v1/molecules", params={"category": "不存在的分类"}).json()["total"] == 0


def test_sensor_endpoints(seeded_client: TestClient) -> None:
    sensors = seeded_client.get("/api/v1/sensors")
    assert sensors.json() == [
        {"device": "MOS-8", "channel": "1", "sensor_type": "MOS", "points": 3, "curves": 1}
    ]

    curves = seeded_client.get("/api/v1/sensor-curves", params={"cas": "121-33-5"})
    assert len(curves.json()) == 1
    assert curves.json()[0]["n_points"] == 3

    assert seeded_client.get("/api/v1/sensor-curves", params={"cas": "138-86-3"}).json() == []


def test_receptor_endpoints_expose_pairs(client: TestClient) -> None:
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        Ingestor(session).ingest_receptor_pairs(
            [
                RawReceptorPair(cas="121-33-5", receptor="OR1G1", organism="Human"),
                RawReceptorPair(cas="121-33-5", receptor="OR52D1", organism="Human"),
            ]
        )

    receptors = client.get("/api/v1/receptors").json()
    assert [entry["symbol"] for entry in receptors] == ["OR1G1", "OR52D1"]
    assert {entry["family"] for entry in receptors} == {"OR"}
    assert all(entry["activities"] == 1 for entry in receptors)

    filtered = client.get("/api/v1/receptors", params={"q": "52"}).json()
    assert [entry["symbol"] for entry in filtered] == ["OR52D1"]

    activities = client.get("/api/v1/receptor-activities", params={"receptor": "OR1G1"}).json()
    assert activities == [
        {
            "receptor": "OR1G1",
            "cas": "121-33-5",
            "molecule": "121-33-5",
            "assay": "OR-odorant pair",
            "ec50_um": None,
            "source": "olfactionbase",
        }
    ]

    assert client.get("/api/v1/receptor-activities", params={"cas": "64-17-5"}).json() == []

    detail = client.get("/api/v1/molecules/121-33-5").json()
    assert {entry["receptor"] for entry in detail["receptor_activities"]} == {
        "OR1G1",
        "OR52D1",
    }


def test_merged_cas_alias_resolves_in_the_api(client: TestClient) -> None:
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        primary = Molecule(
            cas="103-26-4",
            preferred_name="methyl cinnamate",
            inchi_key="CCRCUPLGCSFEDV-BQYQJAHWSA-N",
            formula="C10H10O2",
        )
        duplicate = Molecule(
            cas="1754-62-7",
            preferred_name="methyl cinnamate",
            inchi_key="CCRCUPLGCSFEDV-BQYQJAHWSA-N",
        )
        session.add_all([primary, duplicate])
        session.flush()
        merge_molecules(session, primary, [duplicate])

    detail = client.get("/api/v1/molecules/1754-62-7")
    assert detail.status_code == 200
    body = detail.json()
    assert body["cas"] == "103-26-4"
    assert body["cas_aliases"] == ["1754-62-7"]
    assert body["formula"] == "C10H10O2"

    search = client.get("/api/v1/molecules", params={"q": "1754-62-7"})
    assert [item["cas"] for item in search.json()["items"]] == ["103-26-4"]


def test_name_resolutions_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/name-resolutions")

    assert response.status_code == 200
    payload = response.json()
    assert {(row["raw_name"], row["source"], row["cas"]) for row in payload} >= {
        ("butanol", "flavornet", "71-36-3"),
        ("butanol", "flavornet", "78-92-2"),
    }
    assert {"1-butanol", "2-butanol"} <= {row["preferred_name"] for row in payload}


def test_stats_and_sources(seeded_client: TestClient) -> None:
    stats = seeded_client.get("/api/v1/stats").json()
    assert stats["molecules"] == 3
    assert stats["multi_source_molecules"] == 2
    assert stats["unmatched_records"] == 1
    assert stats["concepts"] > 0

    alignment = seeded_client.get("/api/v1/stats/alignment").json()
    assert {entry["slug"]: (entry["matched"], entry["records"]) for entry in alignment} == {
        "flavornet": (3, 3),
        "olfactionbase": (1, 1),
        "sensor_csv": (3, 3),
        "tgsc": (2, 3),
        "zh_supplement": (2, 2),
    }

    sources = seeded_client.get("/api/v1/sources").json()
    assert {entry["slug"] for entry in sources} == {
        "flavornet",
        "tgsc",
        "zh_supplement",
        "sensor_csv",
        "olfactionbase",
    }

    available = seeded_client.get("/api/v1/sources/available").json()
    assert {"flavornet", "tgsc", "olfactionbase", "zh_supplement", "sensor_csv"} <= {
        entry["slug"] for entry in available
    }
