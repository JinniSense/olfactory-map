from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from olfactory_map.api.app import create_app
from olfactory_map.config import Settings
from olfactory_map.models import MoleculeCas
from olfactory_map.web import routes
from olfactory_map.web.static_site import _git, build_static_site, publish_commit


def _measured_block() -> str:
    """A tiny mol block standing in for a PDB ligand: ethanol with coordinates."""
    return (
        "\n"
        "  measured\n"
        "\n"
        "  3  2  0  0  0  0  0  0  0  0999 V2000\n"
        "    0.0000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0\n"
        "    1.5000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0\n"
        "    2.0000    1.3000    0.0000 O   0  0  0  0  0  0  0  0  0  0  0  0\n"
        "  1  2  1  0\n"
        "  2  3  1  0\n"
        "M  END\n"
    )


def _write_measured(directory: Path, cas: str = "121-33-5") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{cas}.sdf").write_text(_measured_block(), encoding="utf-8")
    (directory / "INDEX.csv").write_text(
        f"cas,pdb_id,comp_id,atoms\n{cas},1XLR,VNL,3\n", encoding="utf-8"
    )
    return directory


@pytest.fixture()
def built(seeded_client: TestClient, tmp_path: Path) -> tuple[Path, Path]:
    """A static build of the sample index, plus the folder it went into."""
    from olfactory_map.db import session_scope
    from olfactory_map.services.search import find_molecule_by_cas

    with session_scope(seeded_client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        # The sample index carries no structures (enrich would fetch them from
        # PubChem), but the 3D path is exactly what the build has to rewrite.
        vanillin = find_molecule_by_cas(session, "121-33-5")
        assert vanillin is not None
        vanillin.smiles = "COC1=CC=C(C=O)C=C1O"
        # A merged CAS: the sample index has no duplicates, so the alias is put there
        # by hand -- the point is what the build does with one, not where it came from.
        session.add(MoleculeCas(molecule_id=vanillin.id, cas="121-33-6", note="merged"))
        session.flush()

    measured = _write_measured(tmp_path / "measured")
    app = create_app(
        settings=Settings(
            database_url="sqlite+pysqlite:///:memory:",
            site_url="https://example.org/site",
            experimental_dir=str(measured),
        ),
        engine=seeded_client.app.state.engine,  # type: ignore[attr-defined]
    )
    with session_scope(app.state.session_factory) as session:
        build_static_site(app, session, tmp_path / "site")
    return tmp_path / "site", tmp_path


def test_the_pages_a_reader_asks_for_are_all_there(built: tuple[Path, Path]) -> None:
    site, _ = built

    assert (site / "index.html").is_file()
    assert (site / "molecules" / "121-33-5" / "index.html").is_file()
    assert (site / "receptors" / "index.html").is_file()
    assert (site / "receptors" / "OR1G1" / "index.html").is_file()
    assert (site / "vocabulary" / "index.html").is_file()
    assert (site / "sources" / "index.html").is_file()
    assert (site / "status" / "index.html").is_file()
    assert (site / ".nojekyll").is_file()
    assert (site / "static" / "style.css").is_file()
    assert (site / "static" / "search.js").is_file()


def test_links_are_relative_so_any_subpath_works(built: tuple[Path, Path]) -> None:
    """GitHub serves a project at /<repo>/; root-absolute links would miss it."""
    site, _ = built

    home = (site / "index.html").read_text(encoding="utf-8")
    assert 'href="static/style.css' in home
    assert 'href="molecules/121-33-5/"' in home
    assert 'action="./"' in home
    assert not re.search(r'(href|src|action)="/[^"]*"', home)
    assert "https://localhost" not in home

    page = (site / "molecules" / "121-33-5" / "index.html").read_text(encoding="utf-8")
    assert 'href="../../static/style.css' in page
    assert 'href="../../receptors/"' in page


def test_the_search_page_ships_every_card_for_the_browser_to_filter(
    built: tuple[Path, Path],
) -> None:
    """The filter needs data-keys; the dict method of that name must not leak in."""
    site, _ = built

    home = (site / "index.html").read_text(encoding="utf-8")
    assert home.count('class="card"') == 3
    assert "built-in method" not in home
    assert re.search(r'data-keys="[^"]*vanillin', home)
    assert '<script src="static/search.js"' in home


def test_the_browser_gets_the_vocabulary_so_chinese_words_can_match(
    built: tuple[Path, Path],
) -> None:
    """Without the term map, 柑橘 in the search box matches nothing on a static page."""
    site, _ = built

    home = (site / "index.html").read_text(encoding="utf-8")
    block = re.search(r'<script type="application/json" id="term-map">(.*?)</script>', home)
    assert block is not None, "the term map must ship with the page"
    term_map = json.loads(block.group(1))

    assert term_map.get("柑橘") == "citrus"
    assert term_map.get("vanilla") == "vanilla"


def test_the_3d_viewer_gets_a_file_instead_of_an_api(built: tuple[Path, Path]) -> None:
    site, _ = built

    page = (site / "molecules" / "121-33-5" / "index.html").read_text(encoding="utf-8")
    assert 'data-model="../../data/conformers/121-33-5.sdf"' in page
    assert (site / "data" / "conformers" / "121-33-5.sdf").is_file()


def test_the_report_link_names_the_published_page(built: tuple[Path, Path]) -> None:
    """A report has to say which URL it is about; the build knows the host it will live on."""
    site, _ = built

    page = (site / "molecules" / "121-33-5" / "index.html").read_text(encoding="utf-8")
    link = re.search(r'class="report" href="([^"]+)"', page)
    assert link is not None
    assert "https://example.org/site/molecules/121-33-5" in unquote(link.group(1))


def test_the_static_site_carries_a_fetchable_index(built: tuple[Path, Path]) -> None:
    site, _ = built

    payload = json.loads((site / "data" / "molecules.json").read_text(encoding="utf-8"))
    assert payload["format"] == "olfactory-map-index"
    assert {row["cas"] for row in payload["molecules"]} == {"121-33-5", "138-86-3", "64-17-5"}
    vanillin = next(row for row in payload["molecules"] if row["cas"] == "121-33-5")
    assert vanillin["url"] == "molecules/121-33-5/"
    assert vanillin["smiles"]
    assert vanillin["elements"] == ["O"]


def test_the_static_site_tells_crawlers_where_things_are(built: tuple[Path, Path]) -> None:
    site, _ = built

    robots = (site / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://example.org/site/sitemap.xml" in robots

    sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert "<loc>https://example.org/site/molecules/121-33-5</loc>" in sitemap
    assert "<loc>https://example.org/site/receptors/OR1G1</loc>" in sitemap
    assert "<loc>https://example.org/site/contrasts</loc>" in sitemap
    assert "<loc>https://example.org/site/sources</loc>" in sitemap
    assert "<loc>https://example.org/site/industries</loc>" in sitemap
    assert "<loc>https://example.org/site/unworded</loc>" in sitemap
    assert "<loc>https://example.org/site/hazard</loc>" in sitemap
    assert "<loc>https://example.org/site/detection</loc>" in sitemap
    assert "<loc>https://example.org/site/thresholds</loc>" in sitemap
    assert "<loc>https://example.org/site/spectrum</loc>" in sitemap
    assert "<loc>https://example.org/site/about</loc>" in sitemap
    # home + 3 molecules + receptors + spectrum + 1 + 11 more pages
    assert sitemap.count("<url>") == 18


def test_a_link_with_an_anchor_keeps_its_anchor(built: tuple[Path, Path]) -> None:
    """`/recipes#old-book` must not become `recipes#old-book/`: the anchor dies."""
    site, _ = built

    page = (site / "molecules" / "121-33-5" / "index.html").read_text(encoding="utf-8")

    assert 'href="../../recipes/#old-book"' in page


def test_a_missing_page_still_knows_the_way_home(built: tuple[Path, Path]) -> None:
    site, _ = built

    page = (site / "404.html").read_text(encoding="utf-8")
    # Pages serves this file from any depth, so the links cannot be relative.
    assert 'href="https://example.org/site/"' in page
    assert 'href="https://example.org/site/vocabulary/"' in page


def test_each_molecule_page_points_at_its_own_preview_picture(built: tuple[Path, Path]) -> None:
    site, _ = built

    page = (site / "molecules" / "121-33-5" / "index.html").read_text(encoding="utf-8")
    # Crawlers ignore a relative og:image, so it has to be the full address.
    assert 'property="og:image" content="https://example.org/site/data/og/121-33-5.png"' in page
    assert (site / "data" / "og" / "121-33-5.png").read_bytes().startswith(b"\x89PNG")

    home = (site / "index.html").read_text(encoding="utf-8")
    assert 'property="og:image" content="https://example.org/site/static/brand/banner.png"' in home
    assert (site / "static" / "brand" / "banner.png").is_file()
    assert 'rel="icon"' in home


def test_the_published_branch_ignores_the_project_around_it(built: tuple[Path, Path]) -> None:
    """Otherwise a GUI offers to commit the database every time that branch is open."""
    site, _ = built

    ignore = (site / ".gitignore").read_text(encoding="utf-8")
    assert "/*.db" in ignore
    assert "/src/" in ignore and "/site/" in ignore


def test_the_fetchable_index_carries_the_neighbour_lists(built: tuple[Path, Path]) -> None:
    """Third parties should get the graph too, not only the rendered pages."""
    site, _ = built

    payload = json.loads((site / "data" / "molecules.json").read_text(encoding="utf-8"))
    entry = payload["molecules"][0]

    assert "neighbours" in entry
    assert all({"cas", "tanimoto"} <= set(item) for item in entry["neighbours"])


def test_the_measured_structure_travels_with_the_site(built: tuple[Path, Path]) -> None:
    """A downloaded PDB ligand is data too: the page has to point at the shipped file."""
    site, _ = built

    page = (site / "molecules" / "121-33-5" / "index.html").read_text(encoding="utf-8")
    assert 'data-model="../../data/experimental/121-33-5.sdf"' in page
    assert "PDB 1XLR" in page
    assert (site / "data" / "experimental" / "121-33-5.sdf").is_file()
    # The computed conformer still ships beside it; the two are different claims.
    assert (site / "data" / "conformers" / "121-33-5.sdf").is_file()


def test_the_build_does_not_leave_the_templates_in_static_mode(built: tuple[Path, Path]) -> None:
    """The global is process-wide; the server that shares it must not inherit the flag."""
    assert "static_site" not in routes.templates.env.globals


def test_each_page_marks_the_nav_item_it_belongs_to(built: tuple[Path, Path]) -> None:
    """A pre-rendered page must still tell the reader where they landed."""
    site, _ = built

    def current(relative: str) -> list[str]:
        page = (site / relative).read_text(encoding="utf-8")
        return re.findall(r'aria-current="page">([^<]+)</a>', page)

    assert current("index.html") == ["检索"]
    assert current("molecules/121-33-5/index.html") == ["检索"]
    assert current("receptors/index.html") == ["受体"]
    assert current("receptors/OR1G1/index.html") == ["受体"]
    # 气味相投 (contrasts) hangs off the word list, so that is the item it lights up.
    assert current("vocabulary/index.html") == ["词表"]
    assert current("contrasts/index.html") == ["词表"]


def test_a_merged_cas_still_opens(built: tuple[Path, Path]) -> None:
    """The alias page is what makes "the old link still works" true without a server."""
    site, _ = built

    page = (site / "molecules" / "121-33-6" / "index.html").read_text(encoding="utf-8")
    assert "url=../../molecules/121-33-5/index.html" in page
    assert 'href="../../molecules/121-33-5/index.html"' in page
    # A redirect is not content: crawlers are told to keep it out of the index.
    assert 'content="noindex"' in page


def test_publishing_puts_the_site_at_the_branch_root(tmp_path: Path) -> None:
    """Pages serves the branch root: index.html must not end up under site/."""
    repo = tmp_path / "repo"
    (repo / "site").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    (repo / "site" / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")

    sha, command = publish_commit(repo / "site", "gh-pages")

    assert command == f"git push origin {sha}:refs/heads/gh-pages"
    assert _git(["--git-dir", ".git", "cat-file", "-t", sha], cwd=repo).strip() == "commit"
    listing = _git(["--git-dir", ".git", "ls-tree", "--name-only", sha], cwd=repo)
    assert listing.strip().splitlines() == ["index.html"]
    assert (
        _git(["--git-dir", ".git", "show", f"{sha}:index.html"], cwd=repo).strip() == "<h1>hi</h1>"
    )
    # The trap this replaces: a real branch would let a GUI check it out and delete
    # the project's own files.
    assert _git(["--git-dir", ".git", "branch", "--list", "gh-pages"], cwd=repo).strip() == ""

    # Nothing changed, so no empty commit is added.
    assert publish_commit(repo / "site", "gh-pages")[0] == sha

    (repo / "site" / "extra.html").write_text("<p>x</p>", encoding="utf-8")
    second, _ = publish_commit(repo / "site", "gh-pages")
    assert second != sha
    assert _git(["--git-dir", ".git", "rev-parse", f"{second}^"], cwd=repo).strip() == sha
