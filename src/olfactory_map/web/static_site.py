"""Render the whole site to files for a host that serves files and nothing else.

GitHub Pages cannot run Python, so the pages are rendered here, once, against the same
templates the live site uses -- the output is the site minus the server. Two things
have to be rewritten on the way out:

* links. ``url_for`` produces root-absolute paths, which break under
  ``https://user.github.io/olfactory-map/``; each page's links are made relative to its
  own depth instead, so the same build works at any path (and from ``file://``).
* the 3D viewer. It fetches a conformer from ``/api/v1/...``; here every conformer is
  written out once under ``data/conformers/`` and the attribute points there.

Search becomes client-side (``static/search.js``): the home page ships with every
matchable card, and the script hides what the query excludes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from starlette.requests import Request

from ..models import (
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    Receptor,
    SourceRecord,
)
from ..services import experimental
from ..services.industries import overview as industry_overview
from ..services.similarity import neighbour_map
from ..services.structures import conformer_mol_block, heteroatoms, render_png
from . import routes

# More than the catalogue holds: the page is rendered once, with everything on it.
_ALL = 100_000
# The host the fake request scope claims; every absolute URL we render starts with it.
_HOST = "localhost"
_ATTRS = re.compile(r'(?P<attr>\b(?:href|src|action|data-conformer|data-model)=")(?P<url>/[^"]*)"')
_IMAGE = re.compile(r'(?P<attr>(?:property|name)="(?:og|twitter):image" content=")(?P<url>[^"]+)"')
_API_CONFORMER = re.compile(r"^api/v1/molecules/(?P<cas>[^/]+)/structure\.sdf$")
_API_EXPERIMENTAL = re.compile(r"^api/v1/molecules/(?P<cas>[^/]+)/structure-pdb\.sdf$")
_API_PREVIEW = re.compile(r"^api/v1/molecules/(?P<cas>[^/]+)/structure\.png$")


@dataclass(slots=True)
class StaticSiteStats:
    out: Path
    pages: int = 0
    conformers: int = 0
    experimental: int = 0
    previews: int = 0
    bytes_: int = 0

    def describe(self) -> str:
        megabytes = self.bytes_ / 1_048_576
        measured = f" experimental={self.experimental}" if self.experimental else ""
        return (
            f"{self.out}: pages={self.pages} conformers={self.conformers}{measured} "
            f"previews={self.previews} size={megabytes:.1f} MB"
        )


def build_static_site(app: FastAPI, session: Session, out_dir: Path) -> StaticSiteStats:
    """Write ``out_dir`` as a complete static copy of the site."""
    if out_dir.exists():
        # A page left over from the previous build is a page that says something wrong.
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    routes.templates.env.globals["static_site"] = True
    try:
        site_url = (app.state.settings.site_url or "").rstrip("/")
        stats = _write_site(app, session, out_dir, site_url)
    finally:
        routes.templates.env.globals.pop("static_site", None)

    stats.bytes_ = sum(path.stat().st_size for path in out_dir.rglob("*") if path.is_file())
    return stats


def _write_site(app: FastAPI, session: Session, out_dir: Path, site_url: str) -> StaticSiteStats:
    stats = StaticSiteStats(out=out_dir)
    _write_page(
        out_dir,
        "",
        _html(routes.search_page(_request(app, "/"), session, limit=_ALL)),
        site_url=site_url,
    )
    stats.pages += 1

    for cas in session.scalars(select(Molecule.cas).order_by(Molecule.cas)):
        page = routes.molecule_page(_request(app, f"/molecules/{cas}"), cas, session)
        _write_page(out_dir, f"molecules/{cas}", _html(page), site_url=site_url)
        stats.pages += 1

    # A merged CAS has no page of its own any more, but the link is out there. The live
    # server resolves it to the surviving molecule; here that has to be a page that
    # says so, or every old link to a duplicate registration ends in a 404.
    for alias, target in session.execute(
        select(MoleculeCas.cas, Molecule.cas)
        .join(Molecule, Molecule.id == MoleculeCas.molecule_id)
        .order_by(MoleculeCas.cas)
    ).all():
        _write_text(out_dir / "molecules" / alias / "index.html", _alias_page(alias, target))
        stats.pages += 1

    _write_page(
        out_dir,
        "receptors",
        _html(routes.receptors_page(_request(app, "/receptors"), session)),
        site_url=site_url,
    )
    stats.pages += 1
    _write_page(
        out_dir,
        "spectrum",
        _html(routes.spectrum_page(_request(app, "/spectrum"), session)),
        site_url=site_url,
    )
    stats.pages += 1
    for symbol in session.scalars(select(Receptor.symbol).order_by(Receptor.symbol)):
        page = routes.receptor_page(_request(app, f"/receptors/{symbol}"), symbol, session)
        _write_page(out_dir, f"receptors/{symbol}", _html(page), site_url=site_url)
        stats.pages += 1

    _write_page(
        out_dir,
        "vocabulary",
        _html(routes.vocabulary_page(_request(app, "/vocabulary"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "contrasts",
        _html(routes.contrasts_page(_request(app, "/contrasts"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "industries",
        _html(routes.industries_page(_request(app, "/industries"), session)),
        site_url=site_url,
    )
    for slug in [row.slug for row in industry_overview(session)]:
        _write_page(
            out_dir,
            f"industries/{slug}",
            _html(routes.industry_page(_request(app, f"/industries/{slug}"), session, slug)),
            site_url=site_url,
        )
        stats.pages += 1
    _write_page(
        out_dir,
        "sources",
        _html(routes.sources_page(_request(app, "/sources"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "unworded",
        _html(routes.unworded_page(_request(app, "/unworded"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "hazard",
        _html(routes.hazard_page(_request(app, "/hazard"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "detection",
        _html(routes.detection_page(_request(app, "/detection"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "thresholds",
        _html(routes.thresholds_page(_request(app, "/thresholds"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "recipes",
        _html(routes.recipes_page(_request(app, "/recipes"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "status",
        _html(routes.status_page(_request(app, "/status"), session)),
        site_url=site_url,
    )
    _write_page(
        out_dir,
        "about",
        _html(routes.about_page(_request(app, "/about"), session)),
        site_url=site_url,
    )
    stats.pages += 11

    shutil.copytree(routes.STATIC_DIR, out_dir / "static")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    stats.conformers = _write_conformers(session, out_dir)
    stats.experimental = _write_experimental(out_dir, app.state.settings)
    stats.previews = _write_previews(session, out_dir)
    _write_text(out_dir / "data" / "molecules.json", _index_json(session))

    site_url = (app.state.settings.site_url or "").rstrip("/")
    paths = [""] + [f"molecules/{cas}" for cas in session.scalars(select(Molecule.cas))]
    paths += ["receptors"] + [
        f"receptors/{symbol}" for symbol in session.scalars(select(Receptor.symbol))
    ]
    paths += ["spectrum"]
    paths += [
        "vocabulary",
        "contrasts",
        "sources",
        "unworded",
        "hazard",
        "detection",
        "thresholds",
        "recipes",
        "industries",
        "status",
        "about",
    ]
    paths += [f"industries/{row.slug}" for row in industry_overview(session)]
    _write_crawler_files(out_dir, site_url=site_url, paths=paths)
    _write_pages_ignore(out_dir)
    return stats


# The published branch holds the rendered site and nothing else, but it lives in the
# same working directory as the project -- so the project's own files have to be
# invisible there. Without this, a GUI offers to commit the database and the caches
# every time somebody looks at that branch.
_PAGES_IGNORE = """\
# Written by `olfactory-map build-static`: this branch is the site, not the project.
/*.db
/site/
/data/export/
/.venv/
/src/
/tests/
/docs/
/dist/
/.pytest_cache/
/.mypy_cache/
/.ruff_cache/
__pycache__/
*.pyc
"""


def _write_pages_ignore(out_dir: Path) -> None:
    _write_text(out_dir / ".gitignore", _PAGES_IGNORE)


def _html(response: Any) -> str:
    body = getattr(response, "body", b"")
    return body.decode("utf-8") if isinstance(body, bytes) else str(body)


def _alias_page(alias: str, target: str) -> str:
    """One merged CAS number, pointing at the molecule it now belongs to.

    The target names ``index.html`` instead of the directory: a browser opening the
    build from ``file://`` treats a directory URL as an error, and this page has to
    work there too -- that is the whole point of a static build.
    """
    hop = f"../../molecules/{target}/index.html"
    return (
        "<!doctype html>\n"
        '<html lang="zh">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        # Redirect pages are not content: keep them out of search results.
        '<meta name="robots" content="noindex">\n'
        f"<title>{alias} → {target} · 嗅图</title>\n"
        f'<meta http-equiv="refresh" content="0; url={hop}">\n'
        "</head>\n"
        "<body>\n"
        f"<p>CAS {alias} 与 {target} 是同一化合物在上游的两次登记，已合并为一个分子。\n"
        f'<a href="{hop}">打开 {target}</a>。</p>\n'
        "</body>\n"
        "</html>\n"
    )


def _write_page(out_dir: Path, path: str, body: str, *, site_url: str = "") -> None:
    segments = [part for part in path.split("/") if part]
    target = out_dir.joinpath(*segments, "index.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_text(target, _relativize(body, depth=len(segments), site_url=site_url))


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def publish_commit(site_dir: Path, branch: str = "gh-pages") -> tuple[str, str]:
    """Commit ``site_dir`` and hand back the commit plus the command that publishes it.

    No ``refs/heads/<branch>`` is created on purpose. A ``gh-pages`` branch sitting
    next to the project is a trap: it holds only the rendered site, so checking it out
    in a GUI deletes the project's own tracked files and offers to commit the rest.
    The commit is kept under ``refs/published/<branch>`` instead -- enough history for
    the parent chain and to survive gc, but invisible to a branch switcher.
    """
    site = site_dir.resolve()
    repo = Path(_git(["rev-parse", "--show-toplevel"], cwd=site).strip())
    git_dir = repo / ".git"
    plain = ["--git-dir", str(git_dir)]
    current = _git([*plain, "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, check=False).strip()
    if current == branch:  # pragma: no cover - the guard that prevents the accident
        raise RuntimeError(
            f"you are on branch '{branch}'; switch back to the project branch first "
            "(git switch main) -- this branch must never be checked out"
        )
    # The files inside ``site`` have to become the branch's root, not ``site/...``,
    # which is what a plain "git add" would record because the worktree is the repo.
    scoped = [*plain, "--work-tree", str(site)]
    index = git_dir / f"index.{branch}.tmp"
    try:
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        _git([*scoped, "add", "-A", "."], cwd=site, env=env)
        tree = _git([*scoped, "write-tree"], cwd=site, env=env).strip()
    finally:
        index.unlink(missing_ok=True)

    published = f"refs/published/{branch}"
    tip = _git(
        [*plain, "rev-parse", "--verify", "--quiet", published], cwd=repo, check=False
    ).strip()
    command = f"git push origin {{sha}}:refs/heads/{branch}"
    if tip and _git([*plain, "rev-parse", f"{tip}^{{tree}}"], cwd=repo).strip() == tree:
        _retire_branch(repo, git_dir, branch)
        return tip, command.format(sha=tip)

    args = [*plain, "commit-tree", tree, "-m", "Publish the static site"]
    if tip:
        args += ["-p", tip]
    commit = _git(args, cwd=repo).strip()
    _git([*plain, "update-ref", published, commit], cwd=repo)
    _retire_branch(repo, git_dir, branch)
    return commit, command.format(sha=commit)


def push_commit(commit: str, branch: str, *, repo: Path) -> str:
    """Push a commit straight to ``refs/heads/<branch>`` and return git's own output.

    Pushing a commit rather than a branch is what keeps a checkable-out ``gh-pages``
    out of the repository; the credential prompt is git's, not ours.
    """
    result = subprocess.run(
        ["git", "push", "origin", f"{commit}:refs/heads/{branch}"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = (result.stdout + result.stderr).strip()
    if result.returncode != 0:
        raise RuntimeError(output or f"git push exited {result.returncode}")
    return output


def _retire_branch(repo: Path, git_dir: Path, branch: str) -> None:
    """Drop a local branch of that name, if an earlier publish left one behind."""
    exists = _git(
        ["--git-dir", str(git_dir), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo,
        check=False,
    ).strip()
    if exists:
        _git(["--git-dir", str(git_dir), "branch", "-D", branch], cwd=repo)


def _write_previews(session: Session, out_dir: Path) -> int:
    """One PNG per molecule for link previews -- crawlers do not read SVG."""
    written = 0
    for cas, smiles in session.execute(select(Molecule.cas, Molecule.smiles)).all():
        png = render_png(smiles)
        if png is None:
            continue
        target = out_dir / "data" / "og" / f"{cas}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png)
        written += 1
    return written


def _write_crawler_files(out_dir: Path, *, site_url: str, paths: list[str]) -> None:
    """robots.txt, sitemap.xml and a 404 page that knows where the site root is."""
    if site_url:
        (out_dir / "robots.txt").write_text(
            f"User-agent: *\nAllow: /\n\nSitemap: {site_url}/sitemap.xml\n", encoding="utf-8"
        )
        urls = "".join(f"  <url><loc>{site_url}/{path}</loc></url>\n" for path in _sorted(paths))
        (out_dir / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{urls}</urlset>\n",
            encoding="utf-8",
        )
    root = f"{site_url}/" if site_url else "/"
    _write_text(out_dir / "404.html", _not_found_page(root))


def _sorted(paths: list[str]) -> list[str]:
    """Deterministic sitemap order: the home page first, then by path."""
    return sorted(dict.fromkeys(paths))


def _not_found_page(root: str) -> str:
    """A 404 that still works: Pages serves it from any depth, so the links are absolute."""
    return f"""<!DOCTYPE html>
<html lang="zh" data-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>页面不存在 · 嗅图</title>
  <link rel="stylesheet" href="{root}static/style.css">
</head>
<body>
<header class="topbar">
  <a class="brand" href="{root}">嗅图 <span>Olfactory Map</span></a>
</header>
<main class="wrap">
  <h1>这个页面不存在</h1>
  <p class="empty">
    地址可能拼错了，或者这个分子已经不在这份索引里。
    可以回<a href="{root}">检索页</a>按 CAS、名称或气味词重新找，
    或者看看<a href="{root}receptors/">受体索引</a>、<a href="{root}vocabulary/">词表</a>。
  </p>
</main>
</body>
</html>
"""


def _git(
    args: list[str], *, cwd: Path, env: dict[str, str] | None = None, check: bool = True
) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _relativize(html: str, *, depth: int, site_url: str = "") -> str:
    """Turn absolute links into ones that work from this page's depth."""
    # ``url_for`` builds full URLs against the request scope we faked, so drop the
    # host first; everything left that starts with "/" is ours to rewrite.
    html = html.replace(f"https://{_HOST}/", "/").replace(f"http://{_HOST}/", "/")
    prefix = "../" * depth

    def replace(match: re.Match[str]) -> str:
        url = match.group("url")
        attr = match.group("attr")
        if url.startswith("//"):
            return match.group(0)
        # "/recipes#old-book" is a page plus an anchor; the anchor must not be treated
        # as part of the path, or the trailing slash lands after it and the deep link
        # silently breaks.
        without_fragment, _, fragment = url.partition("#")
        body, _, query = without_fragment.partition("?")
        body = body.lstrip("/")
        api = _API_CONFORMER.match(body)
        if api:
            return f'{attr}{prefix}data/conformers/{api.group("cas")}.sdf"'
        measured = _API_EXPERIMENTAL.match(body)
        if measured:
            return f'{attr}{prefix}data/experimental/{measured.group("cas")}.sdf"'
        preview = _API_PREVIEW.match(body)
        if preview:
            return f'{attr}{prefix}data/og/{preview.group("cas")}.png"'
        if not body:
            target = f"{prefix or './'}"
        else:
            last = body.rsplit("/", 1)[-1]
            if "." not in last:
                body += "/"
            target = f"{prefix}{body}"
        return f'{attr}{target}{"?" + query if query else ""}{"#" + fragment if fragment else ""}"'

    html = _IMAGE.sub(lambda match: _local_preview(match, prefix, site_url), html)
    return _ATTRS.sub(replace, html)


def _local_preview(match: re.Match[str], prefix: str, site_url: str) -> str:
    """Point og:image at the file the build wrote.

    Absolute when the site's address is known: crawlers ignore a relative og:image,
    which would make every share look like it had no picture at all.
    """
    url = match.group("url")
    if "/static/brand/" in url:
        path = f"static/brand/{url.rsplit('/', 1)[-1]}"
    else:
        cas = re.search(r"/molecules/([^/]+)/structure\.png$", url)
        name = f"{cas.group(1)}.png" if cas else url.rsplit("/", 1)[-1]
        if not name.endswith(".png"):  # pragma: no cover - templates only emit previews
            return match.group(0)
        path = f"data/og/{name}"
    target = f"{site_url}/{path}" if site_url else f"{prefix}{path}"
    return f'{match.group("attr")}{target}"'


def _request(app: FastAPI, path: str, query: str = "") -> Request:
    """A Request that the templates can render against without a server in between."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": query.encode(),
        "headers": [(b"host", b"localhost")],
        "client": ("127.0.0.1", 1),
        "server": ("localhost", 443),
        "app": app,
        "router": app.router,
        "session": {},
    }
    return Request(scope)


def _write_conformers(session: Session, out_dir: Path) -> int:
    written = 0
    for cas, smiles in session.execute(select(Molecule.cas, Molecule.smiles)).all():
        block = conformer_mol_block(smiles)
        if block is None:
            continue
        _write_text(out_dir / "data" / "conformers" / f"{cas}.sdf", block)
        written += 1
    return written


def _write_experimental(out_dir: Path, settings: Any) -> int:
    """Copy the measured conformations the build was given, and nothing else.

    They are downloaded data (``pdb-structures``), so the build ships whatever is on
    disk: a run that never fetched them simply produces pages without the second 3D
    view, which is the honest outcome.
    """
    source = Path(settings.experimental_dir)
    written = 0
    for cas in experimental.index(source):
        block = experimental.mol_block(source, cas)
        if block is None:
            continue
        _write_text(out_dir / "data" / "experimental" / f"{cas}.sdf", block)
        written += 1
    return written


def _index_json(session: Session) -> str:
    """The machine-readable side of the static site: what the API used to answer."""
    molecules = session.scalars(
        select(Molecule)
        .options(
            selectinload(Molecule.names),
            selectinload(Molecule.descriptor_links).selectinload(MoleculeDescriptor.descriptor),
            selectinload(Molecule.source_records).selectinload(SourceRecord.source),
            selectinload(Molecule.receptor_activities),
        )
        .order_by(Molecule.cas)
    ).all()

    rows = []
    nearby = neighbour_map(session)
    for molecule in molecules:
        zh = [name for name in molecule.names if name.lang == "zh"]
        en = [name for name in molecule.names if name.lang == "en"]
        rows.append(
            {
                "cas": molecule.cas,
                "name": molecule.preferred_name,
                "zh_name": next((n.text for n in zh if n.is_preferred), None),
                "en_name": next((n.text for n in en if n.is_preferred), None),
                "zh_aliases": sorted(n.text for n in zh if not n.is_preferred),
                "iupac_name": molecule.iupac_name,
                "formula": molecule.formula,
                "molecular_weight": molecule.molecular_weight,
                "smiles": molecule.smiles,
                "inchi_key": molecule.inchi_key,
                "elements": [symbol for symbol, _name, _color in heteroatoms(molecule.smiles)],
                "concepts": sorted(
                    {
                        link.descriptor.concept.slug
                        for link in molecule.descriptor_links
                        if link.descriptor.concept
                    }
                ),
                "descriptors": {
                    "zh": sorted(
                        {
                            link.descriptor.text
                            for link in molecule.descriptor_links
                            if link.descriptor.lang == "zh"
                        }
                    ),
                    "en": sorted(
                        {
                            link.descriptor.text
                            for link in molecule.descriptor_links
                            if link.descriptor.lang == "en"
                        }
                    ),
                },
                "sources": sorted(
                    {record.source.slug for record in molecule.source_records if record.source}
                ),
                "receptor_evidence": len(molecule.receptor_activities),
                "neighbours": [
                    {"cas": item.cas, "tanimoto": round(item.score, 3)}
                    for item in nearby.get(molecule.cas, [])
                ],
                "url": f"molecules/{molecule.cas}/",
            }
        )

    payload = {
        "format": "olfactory-map-index",
        "version": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "molecules": rows,
    }
    return json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
