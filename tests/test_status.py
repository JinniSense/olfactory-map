from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from olfactory_map.db import session_scope
from olfactory_map.ingest.olfactionbase_pairs import RawReceptorPair
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.services import coverage


def _report(client: TestClient) -> coverage.CoverageReport:
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        return coverage.collect(session, experimental_dir=Path("data/experimental"))


def test_every_layer_is_counted_against_the_same_denominator(seeded_client: TestClient) -> None:
    report = _report(seeded_client)

    assert report.molecules == 3
    assert {layer.key for layer in report.layers} >= {
        "zh_names",
        "descriptors",
        "receptors",
        "thresholds",
        "detection",
        "hazard",
    }
    for layer in report.layers:
        assert 0 <= layer.molecules <= report.molecules, layer.key


def test_a_layer_is_counted_in_molecules_not_rows(seeded_client: TestClient) -> None:
    """Two receptors for one molecule is still one molecule covered."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        Ingestor(session).ingest_receptor_pairs(
            [RawReceptorPair(cas="121-33-5", receptor="OR52D1", organism="Human")]
        )

    report = _report(seeded_client)

    receptors = next(layer for layer in report.layers if layer.key == "receptors")
    assert receptors.molecules == 1
    named = next(layer for layer in report.layers if layer.key == "zh_names")
    assert named.molecules == 0, "the sample index carries Chinese descriptors, not names"


def test_the_page_says_which_layer_is_thin_and_why(seeded_client: TestClient) -> None:
    page = seeded_client.get("/status").text

    assert "每一层覆盖多少分子" in page
    assert "不合成一个总分" in page, "a single score would call the hazard layer a failure"
    assert "属性完整度（分子数）" in page
    assert "描述词从哪来" in page
    assert "语言分布" in page
