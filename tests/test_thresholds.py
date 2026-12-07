from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from olfactory_map.ingest import limits
from olfactory_map.services import thresholds
from olfactory_map.services.thresholds import Reading


def test_a_plain_ppm_sentence_is_read_as_it_stands() -> None:
    assert limits.odour_threshold("4.68 PPM") == (4.68, "")


def test_a_range_is_read_at_its_lower_end() -> None:
    # "29 to 300 ppm" describes the spread between a sensitive and a dull nose.
    assert limits.odour_threshold("Aroma threshold values: Detection at 29 to 300 ppm") == (
        29.0,
        "",
    )


def test_a_water_figure_is_skipped_when_the_sentence_also_gives_air() -> None:
    text = "Water: 20 mg/L (or 20 ppm, w/v); air: 13 uL/L (or 13 ppm, v/v)."

    assert limits.odour_threshold(text) == (13.0, "")


def test_mass_per_volume_is_converted_with_the_molecular_weight() -> None:
    # 9.00 mg/m³ of a 253.8 g/mol substance is 9.00 × 24.45 / 253.8 ppm.
    ppm, _bound = limits.odour_threshold("Odor low= 9.00 mg/cu m", 253.8)

    assert ppm == pytest.approx(0.867, rel=1e-3)


def test_scientific_notation_and_thousands_separators_survive_the_harvest() -> None:
    assert limits.odour_threshold("Detection in air (99% pure) 2.49 X 10(4) ppb") == (24.9, "")
    assert limits.odour_threshold("5,000-20,000 PPM") == (5000.0, "")


def test_population_percentages_are_not_concentrations() -> None:
    """The HCN record says "20% of individuals cannot smell it" -- 200,000 ppm of a bug."""
    text = (
        "The odor threshold for those sensitive to the odor is estimated to be 1 to 5 ppm "
        "in the air. However, up to 20% of all individuals are genetically unable to smell it."
    )

    assert limits.odour_threshold(text) == (1.0, "")


def test_no_odour_up_to_a_concentration_is_a_lower_bound_not_a_threshold() -> None:
    text = "Odor & irritation threshold detection tests on humans indicated no odor up to 250 ppm"

    assert limits.odour_threshold(text) == (250.0, "gt")


def test_a_carcinogen_classification_carries_no_limit() -> None:
    assert limits.exposure_limit("A4: Not classifiable as a human carcinogen.") is None


def test_the_eight_hour_twa_is_taken_before_the_short_term_limit() -> None:
    text = (
        "8 hr Time Weighted Avg (TWA): 0.5 ppm, skin; "
        "15 min Short Term Exposure Limit (STEL): 2.5 ppm"
    )

    assert limits.exposure_limit(text) == 0.5


def test_the_ratio_decides_whether_the_nose_is_a_warning() -> None:
    late = Reading("91-08-7", 2.1, "", "", "", 0.001, "", "")
    warns = Reading("64-17-5", 1.0, "", "", "", 1000.0, "", "")
    border = Reading("75-50-3", 1.0, "", "", "", 1.0, "", "")

    assert late.ratio == pytest.approx(2100.0)
    assert late.verdict == thresholds.LATE
    assert warns.verdict == thresholds.WARNS
    assert border.verdict == thresholds.BORDERLINE


def test_a_compound_with_one_number_gets_no_verdict() -> None:
    assert Reading("630-08-0", None, "", "", "", 25.0, "", "").verdict is None


def test_the_page_leads_with_the_ones_where_the_nose_fails(client: TestClient) -> None:
    page = client.get("/thresholds").text

    assert "闻到时已经超限" in page
    assert "HSDB" in page


def test_the_api_hands_out_the_ratio_and_the_verdict(client: TestClient) -> None:
    groups = client.get("/api/v1/thresholds").json()

    assert [group["verdict"] for group in groups] == [
        thresholds.LATE,
        thresholds.BORDERLINE,
        thresholds.WARNS,
        "unpaired",
    ]
    late = groups[0]["readings"][0]
    assert {"cas", "odour_ppm", "limit_ppm", "ratio", "verdict"} <= set(late)
    assert late["ratio"] > 3.0
