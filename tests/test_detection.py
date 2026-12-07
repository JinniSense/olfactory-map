from __future__ import annotations

import csv
import io
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from olfactory_map.models import Molecule
from olfactory_map.services import detection

SAMPLE = """\
cas,principle,device,span,resolution,interference,note,reference
630-08-0,电化学,"Alphasense CO-A4",0–500 ppm,1 ppm,H₂,现场报警的主流,https://www.alphasense.com
630-08-0,NDIR（红外吸收）,4.6 µm 吸收池,0–5 %vol,0.01 %vol,几乎无,高浓度区间,https://sensirion.com
7727-37-9,间接（氧/热导）,氧传感器,0–25 %vol O₂,0.1 %vol,—,测的是氧,https://www.alphasense.com
"""


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "detection.csv"
    path.write_text(SAMPLE, encoding="utf-8")
    return path


def test_the_table_keeps_every_method_a_molecule_has(tmp_path: Path) -> None:
    methods = detection.load(_write(tmp_path))

    assert len(methods) == 3
    carbon = detection.for_molecule(methods, "630-08-0")
    assert [method.principle for method in carbon] == ["电化学", "NDIR（红外吸收）"]


def test_the_page_groups_methods_by_what_the_instrument_can_answer(tmp_path: Path) -> None:
    methods = detection.load(_write(tmp_path))
    groups = detection.by_principle(methods)

    # 电化学 comes first: it is what a plant installs before anything else.
    assert [group.principle for group in groups] == [
        "电化学",
        "NDIR（红外吸收）",
        "间接（氧/热导）",
    ]
    assert [group.count for group in groups] == [1, 1, 1]


def test_a_molecule_with_no_recorded_method_gets_none(tmp_path: Path) -> None:
    methods = detection.load(_write(tmp_path))

    assert detection.for_molecule(methods, "121-33-5") == ()


def test_the_shipped_table_names_a_method_for_every_hazardous_gas() -> None:
    """A gas in the hazard layer with no way to measure it is a hole in the layer."""
    repo = Path(__file__).resolve().parents[1]
    methods = detection.load(repo / "data" / "detection.csv")
    risky = list(
        csv.DictReader(io.StringIO((repo / "data" / "hazardous_gases.csv").read_text("utf-8")))
    )

    covered = {method.cas for method in methods}
    assert {row["cas"] for row in risky} <= covered


def test_every_molecule_on_the_industry_axis_has_an_answer() -> None:
    """「怎么测」 or 「只能送实验室」 — either is an answer, silence is not.

    The industry axis says "a person meets this substance at this step", so a step
    whose molecule has no measurement answer would be telling half the story.
    """
    repo = Path(__file__).resolve().parents[1]
    methods = detection.load(repo / "data" / "detection.csv")
    rows = csv.DictReader(
        io.StringIO((repo / "data" / "industries.csv").read_text(encoding="utf-8-sig"))
    )

    assert not {row["cas"] for row in rows} - {method.cas for method in methods}


def test_the_laboratory_only_principles_are_marked_as_such() -> None:
    """'Nobody can watch it on site' is a different claim from 'nobody measured it'."""
    assert set(detection.PRINCIPLE_ORDER) >= detection.LAB_ONLY
    methods = detection.load()
    lab_only = {method.cas for method in methods if method.principle in detection.LAB_ONLY} - {
        method.cas for method in methods if method.principle not in detection.LAB_ONLY
    }
    onsite = {method.cas for method in methods} - lab_only

    # Vanillin is the negative example: it never reaches a gas phase worth sniffing.
    assert "121-33-5" in lab_only
    assert "630-08-0" in onsite
    assert len(lab_only) + len(onsite) == len({method.cas for method in methods})


def test_the_page_renders_the_machine_readable_table(client: TestClient) -> None:
    page = client.get("/detection").text

    assert "Alphasense" in page
    assert "630-08-0" in page


def test_the_api_returns_the_same_groups(client: TestClient) -> None:
    groups = client.get("/api/v1/detection").json()

    assert groups
    assert {"principle", "count", "molecules", "methods"} <= set(groups[0])
    first = groups[0]["methods"][0]
    assert {"cas", "device", "span", "resolution", "interference", "reference"} <= set(first)


def test_the_detail_page_wears_the_channel_it_can_be_measured_with(
    client: TestClient, session: Session
) -> None:
    session.add(Molecule(cas="630-08-0", preferred_name="Carbon Monoxide"))
    session.commit()

    detail = client.get("/api/v1/molecules/630-08-0").json()

    principles = [entry["principle"] for entry in detail["detection"]]
    assert principles[:2] == ["电化学", "催化燃烧（LEL）"]
    assert "NDIR（红外吸收）" in principles
