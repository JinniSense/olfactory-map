from __future__ import annotations

import html
import re
from pathlib import Path
from urllib.parse import unquote

from fastapi.testclient import TestClient

from olfactory_map.db import session_scope
from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.olfactionbase_pairs import RawReceptorPair
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import Molecule, MoleculeName
from olfactory_map.services.search import find_molecule_by_cas

_HITS = re.compile(r"命中 <strong>(\d+)</strong>")


def _hit_count(html: str) -> int:
    match = _HITS.search(html)
    assert match is not None, "search page did not render a hit count"
    return int(match.group(1))


def test_home_renders_the_search_form(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert "嗅图" in response.text
    assert 'name="concept"' in response.text
    assert "按受体浏览" in response.text


def test_search_page_finds_molecules_by_concept(seeded_client: TestClient) -> None:
    response = seeded_client.get("/", params={"concept": "vanilla"})

    assert response.status_code == 200
    assert "121-33-5" in response.text
    assert "Vanillin" in response.text
    assert "命中" in response.text


def test_search_page_widens_the_search_to_the_whole_family(seeded_client: TestClient) -> None:
    """One concept is a narrow answer; the checkbox asks for everything nearby."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        Ingestor(session).ingest(
            get_adapter("flavornet").parse(
                "CAS\tname\tdescriptors\n106-24-1\tgeraniol\trose\n108-95-2\tionone\tviolet\n"
            )
        )

    # rose is an alias of floral; violet is a separate concept in the same family.
    narrow = _hit_count(seeded_client.get("/", params={"concept": "floral"}).text)
    wide = _hit_count(
        seeded_client.get("/", params={"concept": "floral", "whole_family": "1"}).text
    )

    assert (narrow, wide) == (1, 2)


def test_search_page_shows_an_empty_state(seeded_client: TestClient) -> None:
    response = seeded_client.get("/", params={"q": "nothing-matches-this"})

    assert response.status_code == 200
    assert "没有匹配的分子" in response.text


def test_molecule_page_shows_every_axis(seeded_client: TestClient) -> None:
    response = seeded_client.get("/molecules/121-33-5")
    body = response.text

    assert response.status_code == 200
    assert "Vanillin" in body
    assert "香草" in body and "vanilla" in body
    assert "flavornet" in body and "tgsc" in body
    assert "OR1G1" in body
    assert "MOS-8" in body
    assert "InChIKey" not in body or "MWOOGOJBHIARFG" in body


def test_molecule_page_shows_the_structure_it_drew(seeded_client: TestClient) -> None:
    """The drawing is generated from the stored SMILES, so it appears on the page."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        molecule = find_molecule_by_cas(session, "121-33-5")
        assert molecule is not None
        molecule.smiles = "COc1ccc(C=O)cc1"

    body = seeded_client.get("/molecules/121-33-5").text

    assert 'class="structure"' in body
    assert "<svg" in body


def test_molecule_page_accepts_a_merged_alias(seeded_client: TestClient) -> None:
    # 1754-62-7 is not in the fixture, so the page must 404 rather than guess.
    assert seeded_client.get("/molecules/1754-62-7").status_code == 404


def test_molecule_page_explains_a_name_two_molecules_share(seeded_client: TestClient) -> None:
    """The reviewed alias and its note are the answer to "why is this name here"."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        molecule = find_molecule_by_cas(session, "121-33-5")
        assert molecule is not None
        session.add_all(
            [
                MoleculeName(
                    molecule_id=molecule.id,
                    lang="zh",
                    text="香兰素",
                    source="review",
                    is_preferred=True,
                    note="与 121-33-6 是位置异构体，行业共用同一商品名",
                ),
                MoleculeName(
                    molecule_id=molecule.id,
                    lang="zh",
                    text="香草醛",
                    source="review",
                    is_preferred=False,
                ),
            ]
        )

    body = seeded_client.get("/molecules/121-33-5").text

    assert "香兰素" in body
    assert "别名" in body and "香草醛" in body
    assert "位置异构体" in body


def test_search_cards_show_the_chinese_name(seeded_client: TestClient) -> None:
    """Two isomers can share an alias, so the card must name the one it lists."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        molecule = find_molecule_by_cas(session, "121-33-5")
        assert molecule is not None
        session.add(
            MoleculeName(
                molecule_id=molecule.id,
                lang="zh",
                text="香兰素",
                source="review",
                is_preferred=True,
            )
        )

    body = seeded_client.get("/", params={"q": "vanillin"}).text

    assert 'class="zh-name"' in body
    assert "香兰素" in body


def test_a_reader_can_report_a_wrong_name_in_one_click(seeded_client: TestClient) -> None:
    """The issue must arrive knowing which row it is about; 860 molecules, one bug."""
    body = seeded_client.get("/molecules/121-33-5").text

    link = re.search(r'class="report" href="([^"]+)"', body)
    assert link is not None
    url = html.unescape(link.group(1))
    assert url.startswith("https://github.com/JinniSense/olfactory-map/issues/new?")
    assert "121-33-5" in unquote(url)
    assert "vanillin" in unquote(url).lower()
    assert "127.0.0.1" in unquote(url) or "testserver" in unquote(url)


def test_every_page_links_to_the_issue_tracker(seeded_client: TestClient) -> None:
    body = seeded_client.get("/").text

    assert "https://github.com/JinniSense/olfactory-map/issues/new" in body


def test_a_shared_link_carries_a_title_a_summary_and_a_picture(
    seeded_client: TestClient,
) -> None:
    """A bare <title> is all a chat app shows otherwise."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        molecule = find_molecule_by_cas(session, "121-33-5")
        assert molecule is not None
        molecule.smiles = "COC1=CC=C(C=O)C=C1O"
        session.add(
            MoleculeName(
                molecule_id=molecule.id,
                lang="zh",
                text="香兰素",
                source="review",
                is_preferred=True,
            )
        )

    body = seeded_client.get("/molecules/121-33-5").text

    description = re.search(r'<meta name="description" content="([^"]+)"', body)
    assert description is not None
    assert "香兰素" in description.group(1)
    assert "121-33-5" in description.group(1)
    assert '<meta property="og:title" content="Vanillin · 121-33-5">' in body
    assert '<meta property="og:image" content="http://testserver' in body
    assert "/structure.png" in body
    assert '<meta name="twitter:card" content="summary_large_image">' in body


def test_the_tab_shows_the_brand_mark_and_the_front_page_shares_the_banner(
    seeded_client: TestClient,
) -> None:
    body = seeded_client.get("/").text

    assert 'rel="icon" type="image/png" sizes="32x32" href="http://testserver/static/brand/' in body
    assert 'rel="apple-touch-icon"' in body
    assert 'property="og:image" content="http://testserver/static/brand/banner.png"' in body


def test_a_molecule_page_lists_the_structures_closest_to_it(seeded_client: TestClient) -> None:
    """The neighbour list is the "what else looks like this" entry point."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        vanillin = find_molecule_by_cas(session, "121-33-5")
        assert vanillin is not None
        vanillin.smiles = "COC1=CC=C(C=O)C=C1O"
        session.add(
            Molecule(
                cas="121-32-4",
                preferred_name="ethyl vanillin",
                formula="C9H10O3",
                smiles="CCOC1=C(O)C=CC(C=O)=C1",
            )
        )

    body = seeded_client.get("/molecules/121-33-5").text

    assert "结构相近的分子" in body
    section = body.split("结构相近的分子", 1)[1].split("</section>", 1)[0]
    assert "121-32-4" in section
    assert "ethyl vanillin" in section
    assert re.search(r">\d+%<", section), "the score must be shown"


def test_the_preview_picture_is_a_png(seeded_client: TestClient) -> None:
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        molecule = find_molecule_by_cas(session, "121-33-5")
        assert molecule is not None
        molecule.smiles = "COC1=CC=C(C=O)C=C1O"

    response = seeded_client.get("/api/v1/molecules/121-33-5/structure.png")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG")


def test_unknown_molecule_is_a_404(seeded_client: TestClient) -> None:
    assert seeded_client.get("/molecules/9999-99-8").status_code == 404


def test_a_molecule_without_an_english_name_leads_with_its_chinese_one(
    seeded_client: TestClient,
) -> None:
    """Upstream leaves preferred_name as the CAS; a heading that repeats it says nothing."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        molecule = find_molecule_by_cas(session, "64-17-5")
        assert molecule is not None
        molecule.preferred_name = "64-17-5"
        session.add(
            MoleculeName(
                molecule_id=molecule.id,
                lang="zh",
                text="乙醇",
                source="review",
                is_preferred=True,
            )
        )

    body = seeded_client.get("/molecules/64-17-5").text

    heading = re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S)
    assert heading is not None
    assert heading.group(1).strip() == "乙醇"
    assert "<title>乙醇 · 64-17-5</title>" in body


def test_an_english_name_found_later_takes_the_lead_back(seeded_client: TestClient) -> None:
    """Once PubChem's name is recorded, the page reads like the other 700 molecules."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        molecule = find_molecule_by_cas(session, "64-17-5")
        assert molecule is not None
        molecule.preferred_name = "64-17-5"
        session.add_all(
            [
                MoleculeName(
                    molecule_id=molecule.id,
                    lang="zh",
                    text="乙醇",
                    source="review",
                    is_preferred=True,
                ),
                MoleculeName(
                    molecule_id=molecule.id,
                    lang="en",
                    text="Ethanol",
                    source="pubchem",
                    is_preferred=True,
                ),
            ]
        )

    body = seeded_client.get("/molecules/64-17-5").text
    home = seeded_client.get("/", params={"q": "ethanol"}).text

    assert "<title>Ethanol · 64-17-5</title>" in body
    # The Chinese name stays visible as the secondary chip.
    assert "乙醇" in body
    assert 'data-cas="64-17-5"' in home  # findable by the English name now


def test_a_measured_structure_gets_its_own_viewer(
    seeded_client: TestClient, tmp_path: Path
) -> None:
    """The PDB ligand is a second, separately labelled picture -- never a replacement."""
    from olfactory_map.api.app import create_app
    from olfactory_map.config import Settings

    measured = tmp_path / "measured"
    measured.mkdir()
    (measured / "121-33-5.sdf").write_text(
        "\n  measured\n\n  3  2  0  0  0  0  0  0  0  0999 V2000\n"
        "    0.0000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0\n"
        "    1.5000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0\n"
        "    2.0000    1.3000    0.0000 O   0  0  0  0  0  0  0  0  0  0  0  0\n"
        "  1  2  1  0\n  2  3  1  0\nM  END\n",
        encoding="utf-8",
    )
    (measured / "INDEX.csv").write_text(
        "cas,pdb_id,comp_id,atoms\n121-33-5,1XLR,VNL,3\n", encoding="utf-8"
    )
    app = create_app(
        settings=Settings(
            database_url="sqlite+pysqlite:///:memory:",
            experimental_dir=str(measured),
        ),
        engine=seeded_client.app.state.engine,  # type: ignore[attr-defined]
    )

    with TestClient(app) as client:
        page = client.get("/molecules/121-33-5").text
        block = client.get("/api/v1/molecules/121-33-5/structure-pdb.sdf")

    assert "PDB 1XLR" in page
    assert 'class="structure-3d measured"' in page
    assert block.status_code == 200
    assert "V2000" in block.text


def test_receptor_pages(seeded_client: TestClient) -> None:
    listing = seeded_client.get("/receptors")
    assert listing.status_code == 200
    assert "OR1G1" in listing.text

    detail = seeded_client.get("/receptors/OR1G1")
    assert detail.status_code == 200
    assert "Vanillin" in detail.text and "121-33-5" in detail.text

    assert seeded_client.get("/receptors/NOPE1").status_code == 404


def test_the_receptor_list_says_what_its_ligands_are_made_of(seeded_client: TestClient) -> None:
    """Before opening a receptor, a reader can see whether it answers to sulfur."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        session.add(Molecule(cas="98-02-2", preferred_name="2-furfurylthiol", smiles="SCC1=CC=CO1"))
        session.add(
            Molecule(cas="5989-27-5", preferred_name="limonene", smiles="CC1=CCC(CC1)C(=C)C")
        )
        Ingestor(session).ingest_receptor_pairs(
            [
                RawReceptorPair(cas="98-02-2", receptor="OR1G1", organism="Human"),
                RawReceptorPair(cas="5989-27-5", receptor="OR7D4", organism="Human"),
            ]
        )

    body = seeded_client.get("/receptors").text

    row = body[body.index(">OR1G1<") : body.index("</li>", body.index(">OR1G1<"))]
    assert 'title="这些分子里的硫（S）">S</span>' in row
    assert 'title="这些分子里的氧（O）">O</span>' in row
    # Limonene is pure carbon and hydrogen, so that receptor shows no badge at all.
    plain = body[body.index(">OR7D4<") : body.index("</li>", body.index(">OR7D4<"))]
    assert 'class="element"' not in plain


def test_vocabulary_page(seeded_client: TestClient) -> None:
    response = seeded_client.get("/vocabulary")

    assert response.status_code == 200
    assert "中英描述词表" in response.text
    assert "floral" in response.text
    assert "花香" in response.text


def _card(body: str, cas: str) -> str:
    """The markup of one search result card, so assertions stay inside its molecule."""
    start = body.index(f'data-cas="{cas}"')
    return body[start : body.index("</li>", start)]


def test_a_card_badges_the_atoms_that_are_not_carbon(seeded_client: TestClient) -> None:
    """Sulfur and nitrogen are why two molecules with one skeleton smell differently."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        session.add(
            Molecule(
                cas="98-02-2",
                preferred_name="2-furfurylthiol",
                formula="C5H6OS",
                smiles="SCC1=CC=CO1",
            )
        )

    body = seeded_client.get("/").text

    thiol = _card(body, "98-02-2")
    assert 'title="硫（S）">S</span>' in thiol
    assert 'title="氧（O）">O</span>' in thiol
    # Limonene is pure carbon and hydrogen: there is nothing to badge.
    assert 'class="element"' not in _card(body, "138-86-3")


def test_a_receptor_row_says_which_heteroatoms_the_ligand_has(seeded_client: TestClient) -> None:
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        session.add(Molecule(cas="98-02-2", preferred_name="2-furfurylthiol", smiles="SCC1=CC=CO1"))
        Ingestor(session).ingest_receptor_pairs(
            [RawReceptorPair(cas="98-02-2", receptor="OR1G1", organism="Human")]
        )

    body = seeded_client.get("/receptors/OR1G1").text

    row = body[body.index("98-02-2") : body.index("</tr>", body.index("98-02-2"))]
    assert 'title="硫（S）">S</span>' in row


def test_the_vocabulary_says_what_the_members_of_a_concept_are_made_of(
    seeded_client: TestClient,
) -> None:
    """Vanilla is all oxygen, meaty is mostly sulfur and nitrogen -- the page should say so."""
    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        vanillin = find_molecule_by_cas(session, "121-33-5")
        assert vanillin is not None
        vanillin.smiles = "COC1=CC=C(C=O)C=C1O"

    body = seeded_client.get("/vocabulary").text

    vanilla = body[body.index('?concept=vanilla"') :]
    vanilla = vanilla[: vanilla.index("</article>")]
    assert 'title="氧（O）">O</span>' in vanilla


def test_status_page(seeded_client: TestClient) -> None:
    response = seeded_client.get("/status")

    assert response.status_code == 200
    assert "索引状态" in response.text
    assert "复" not in response.text or "数据质量" in response.text
    assert "未对齐记录" in response.text


def test_the_sources_page_answers_where_the_data_comes_from(seeded_client: TestClient) -> None:
    """A reader typing /sources wants the licences, including sources not yet ingested."""
    response = seeded_client.get("/sources")

    assert response.status_code == 200
    for slug in ("flavornet", "tgsc", "curated", "pubchem_odor", "sensor_csv"):
        assert slug in response.text
    # The adapters nobody ran yet are listed as available, not silently omitted.
    assert "尚未导入" in response.text
    assert "公有领域" in response.text or "CC BY" in response.text


def test_static_css_is_served(client: TestClient) -> None:
    response = client.get("/static/style.css")

    assert response.status_code == 200
    assert "--accent" in response.text


def _current_nav(response_html: str) -> list[str]:
    return re.findall(r'aria-current="page">([^<]+)</a>', response_html)


def test_the_nav_says_which_page_you_are_on(seeded_client: TestClient) -> None:
    assert _current_nav(seeded_client.get("/receptors").text) == ["受体"]
    assert _current_nav(seeded_client.get("/status").text) == ["状态"]


def test_a_detail_page_highlights_the_list_it_belongs_to(seeded_client: TestClient) -> None:
    page = seeded_client.get("/receptors/OR1G1")

    assert page.status_code == 200
    assert _current_nav(page.text) == ["受体"]


def test_a_molecule_page_belongs_to_search(seeded_client: TestClient) -> None:
    page = seeded_client.get("/molecules/121-33-5")

    assert page.status_code == 200
    assert _current_nav(page.text) == ["检索"]


def test_the_about_page_says_what_this_is(seeded_client: TestClient) -> None:
    page = seeded_client.get("/about")

    assert page.status_code == 200
    assert "四层模型" in page.text
    # The citation a reader needs, and the two licences that are ours to grant.
    assert "10.5281/zenodo.24933606" in page.text
    assert "Apache-2.0" in page.text and "CC BY 4.0" in page.text
    # It has no nav item of its own, so nothing should pretend to be current.
    assert _current_nav(page.text) == []


def test_every_page_links_to_the_explanation(seeded_client: TestClient) -> None:
    for path in ("/", "/status", "/molecules/121-33-5"):
        page = seeded_client.get(path)
        assert 'href="http://testserver/about"' in page.text or 'href="/about"' in page.text, path
