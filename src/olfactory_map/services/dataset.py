"""The citable slice of the index.

``export`` exists so an index can move between machines: it carries the upstream rows
verbatim, ``payload`` included. This is the other thing -- the package a reader of the
site would cite, so it holds identity, names, odour terms and receptor evidence in
plain tables, states where each part came from, and leaves the upstream payloads out.

Every file is sorted and UTF-8 with a BOM (Excel opens it by double-click), and the
manifest records a SHA-256 per file so a downloaded copy can be checked.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import subprocess
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import __version__
from ..models import (
    Descriptor,
    DescriptorConcept,
    Industry,
    Molecule,
    MoleculeDescriptor,
    MoleculeIndustry,
    ReceptorActivity,
    Source,
    SourceRecord,
)
from . import detection, recipes, thresholds

DATASET_NAME = "olfactory-map"
DATASET_FORMAT = "olfactory-map-dataset"
MANIFEST_NAME = "MANIFEST.json"
CITATION_NAME = "CITATION.cff"

# Minted by Zenodo when v0.1.0 was released. The concept DOI always resolves to the
# latest version and is what a citation should use; the version DOI pins the snapshot
# that was archived, for anyone reproducing a specific result.
CONCEPT_DOI = "10.5281/zenodo.24933606"
VERSION_DOI = "10.5281/zenodo.24933607"

MOLECULES = "molecules.csv"
NAMES_ZH = "zh_names.csv"
ODOR = "odor_descriptors.csv"
CONCEPTS = "concepts.csv"
RECEPTORS = "receptor_evidence.csv"
SOURCES = "sources.csv"
RECORDS = "source_records.csv"
INDUSTRIES = "industries.csv"
INDUSTRY_LINKS = "industry_links.csv"
DETECTION = "detection.csv"
THRESHOLDS = "thresholds.csv"
RECIPES = "recipes.csv"

_INDUSTRY_COLUMNS = ("slug", "name_zh", "name_en", "summary", "reference")
_INDUSTRY_LINK_COLUMNS = ("industry_slug", "cas", "role", "note", "position")

_MOLECULE_COLUMNS = (
    "cas",
    "preferred_name",
    "zh_name",
    "en_name",
    "iupac_name",
    "formula",
    "molecular_weight",
    "smiles",
    "inchi_key",
    "cas_aliases",
    "zh_aliases",
    "descriptor_count_zh",
    "descriptor_count_en",
    "receptor_evidence_count",
    "sources",
)
_NAME_COLUMNS = ("cas", "name", "kind", "provenance", "note")
_ODOR_COLUMNS = ("cas", "lang", "text", "concept", "source", "rank")
_CONCEPT_COLUMNS = ("concept", "category", "lang", "terms")
_RECEPTOR_COLUMNS = (
    "cas",
    "receptor",
    "family",
    "organism",
    "assay",
    "ec50_um",
    "efficacy",
    "source",
)
_SOURCE_COLUMNS = ("slug", "name", "url", "license_note")
_RECORD_COLUMNS = (
    "cas",
    "source",
    "external_id",
    "raw_name",
    "raw_cas",
    "match_method",
    # Only the two fields this project writes itself travel with the package; the rest
    # of the payload stays out (see the module docstring).
    "hazard",
    "hazard_note",
)
_DETECTION_COLUMNS = (
    "cas",
    "principle",
    "device",
    "span",
    "resolution",
    "interference",
    "note",
    "reference",
)
_THRESHOLD_COLUMNS = ("cas", "kind", "ppm", "bound", "original", "source_url")
_RECIPE_COLUMNS = (
    "recipe_slug",
    "recipe_zh",
    "role",
    "cas",
    "name",
    "note",
    "summary",
    "reference",
)


@dataclass(slots=True)
class DatasetFile:
    """One table in the package, with what the manifest needs to describe it."""

    name: str
    rows: int
    bytes_: int
    sha256: str


@dataclass(slots=True)
class DatasetManifest:
    version: str
    generated_at: str
    path: Path
    files: list[DatasetFile] = field(default_factory=list)
    archive: DatasetFile | None = None

    def describe(self) -> str:
        parts = " ".join(f"{item.name}={item.rows}" for item in self.files)
        archive = f" + {self.archive.name} ({self.archive.bytes_} bytes)" if self.archive else ""
        return f"{self.path} ({parts}){archive}"


def build_dataset(
    session: Session,
    out_dir: Path,
    *,
    version: str | None = None,
    author: str = "The olfactory-map authors",
    generated_at: datetime | None = None,
) -> DatasetManifest:
    """Write the whole package into ``out_dir`` and return its manifest."""
    resolved = (version or __version__).strip()
    stamp = (generated_at or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    out_dir.mkdir(parents=True, exist_ok=True)
    molecules = _molecules(session)

    files = [
        _write_csv(out_dir / MOLECULES, _MOLECULE_COLUMNS, _molecule_rows(molecules)),
        _write_csv(out_dir / NAMES_ZH, _NAME_COLUMNS, _name_rows(molecules)),
        _write_csv(out_dir / ODOR, _ODOR_COLUMNS, _odor_rows(molecules)),
        _write_csv(out_dir / CONCEPTS, _CONCEPT_COLUMNS, _concept_rows(session)),
        _write_csv(out_dir / RECEPTORS, _RECEPTOR_COLUMNS, _receptor_rows(molecules)),
        _write_csv(out_dir / SOURCES, _SOURCE_COLUMNS, _source_rows(session)),
        # Without these the site cannot show which upstream rows a molecule came
        # from -- and a rebuild from the package would quietly lose the alignment.
        _write_csv(out_dir / RECORDS, _RECORD_COLUMNS, _record_rows(session)),
        # The industry axis is the one layer that is not in any upstream database, so
        # a rebuild without it would publish a site with no /industries pages at all.
        _write_csv(out_dir / INDUSTRIES, _INDUSTRY_COLUMNS, _industry_rows(session)),
        _write_csv(out_dir / INDUSTRY_LINKS, _INDUSTRY_LINK_COLUMNS, _industry_link_rows(session)),
        # Instrument knowledge, not a measurement: it lives in a repo file rather than
        # in the database, and it travels with the package so a reader who cites the
        # data also gets the table that says how any of it could be measured.
        _write_csv(out_dir / DETECTION, _DETECTION_COLUMNS, _detection_rows()),
        # The two HSDB numbers that decide whether a smell is a warning: harvested,
        # not modelled, and useful to anyone sizing a sensor.
        _write_csv(out_dir / THRESHOLDS, _THRESHOLD_COLUMNS, _threshold_rows()),
        # Composite smells (book smell, petrichor) as lists of molecules: project-authored
        # prose, but the only place the "which molecules together" claim lives.
        _write_csv(out_dir / RECIPES, _RECIPE_COLUMNS, _recipe_rows()),
    ]

    manifest = DatasetManifest(version=resolved, generated_at=stamp.isoformat(), path=out_dir)
    manifest.files = files
    payload = _manifest_payload(manifest, author=author)
    _write_text(out_dir / MANIFEST_NAME, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    _write_text(
        out_dir / CITATION_NAME,
        _citation(
            version=resolved,
            author=author,
            released=stamp.date().isoformat(),
            molecules=len(molecules),
        ),
    )
    _write_text(out_dir / "README.md", _readme(manifest, author=author))
    manifest.archive = _write_zip(out_dir, stamp)
    return manifest


# --------------------------------------------------------------------------- #
# rows
# --------------------------------------------------------------------------- #


def _molecules(session: Session) -> Sequence[Molecule]:
    return session.scalars(
        select(Molecule)
        .options(
            selectinload(Molecule.cas_aliases),
            selectinload(Molecule.names),
            selectinload(Molecule.descriptor_links)
            .selectinload(MoleculeDescriptor.descriptor)
            .selectinload(Descriptor.concept),
            selectinload(Molecule.source_records).selectinload(SourceRecord.source),
            selectinload(Molecule.receptor_activities).selectinload(ReceptorActivity.receptor),
            selectinload(Molecule.receptor_activities).selectinload(ReceptorActivity.source),
        )
        .order_by(Molecule.cas)
        # The package must describe the database, not whatever the caller's identity
        # map happens to hold: rows added in this session are still pending in the
        # relationships an earlier query loaded.
        .execution_options(populate_existing=True)
    ).all()


def _molecule_rows(molecules: Sequence[Molecule]) -> Iterable[Sequence[Any]]:
    for molecule in molecules:
        zh = [name for name in molecule.names if name.lang == "zh"]
        preferred = next((name.text for name in zh if name.is_preferred), "")
        aliases = sorted(name.text for name in zh if not name.is_preferred)
        en_name = next(
            (name.text for name in molecule.names if name.lang == "en" and name.is_preferred),
            "",
        )
        langs = [link.descriptor.lang for link in molecule.descriptor_links]
        yield (
            molecule.cas,
            molecule.preferred_name or "",
            preferred,
            en_name,
            molecule.iupac_name or "",
            molecule.formula or "",
            "" if molecule.molecular_weight is None else molecule.molecular_weight,
            molecule.smiles or "",
            molecule.inchi_key or "",
            ";".join(sorted(alias.cas for alias in molecule.cas_aliases)),
            ";".join(aliases),
            langs.count("zh"),
            langs.count("en"),
            len(molecule.receptor_activities),
            ";".join(sorted({r.source.slug for r in molecule.source_records if r.source})),
        )


def _name_rows(molecules: Sequence[Molecule]) -> Iterable[Sequence[Any]]:
    for molecule in molecules:
        names = [name for name in molecule.names if name.lang == "zh"]
        for name in sorted(names, key=lambda item: (not item.is_preferred, item.text)):
            yield (
                molecule.cas,
                name.text,
                "preferred" if name.is_preferred else "alias",
                name.source or "",
                name.note or "",
            )


def _odor_rows(molecules: Sequence[Molecule]) -> Iterable[Sequence[Any]]:
    for molecule in molecules:
        links = sorted(
            molecule.descriptor_links,
            key=lambda link: (link.source.slug if link.source else "", link.descriptor.text),
        )
        for link in links:
            concept = link.descriptor.concept
            yield (
                molecule.cas,
                link.descriptor.lang,
                link.descriptor.text,
                concept.slug if concept else "",
                link.source.slug if link.source else "",
                "" if link.rank is None else link.rank,
            )


def _industry_rows(session: Session) -> Iterable[Sequence[Any]]:
    for industry in session.scalars(select(Industry).order_by(Industry.slug)):
        yield (
            industry.slug,
            industry.name_zh,
            industry.name_en or "",
            industry.summary or "",
            industry.reference or "",
        )


def _industry_link_rows(session: Session) -> Iterable[Sequence[Any]]:
    rows = session.execute(
        select(MoleculeIndustry, Industry.slug, Molecule.cas)
        .join(Industry, Industry.id == MoleculeIndustry.industry_id)
        .join(Molecule, Molecule.id == MoleculeIndustry.molecule_id)
        .order_by(Industry.slug, MoleculeIndustry.position, Molecule.cas)
    ).all()
    for link, slug, cas in rows:
        yield (slug, cas, link.role, link.note or "", link.position)


def _concept_rows(session: Session) -> Iterable[Sequence[Any]]:
    concepts = session.scalars(
        select(DescriptorConcept)
        .options(selectinload(DescriptorConcept.descriptors))
        .order_by(DescriptorConcept.slug)
    ).all()
    for concept in concepts:
        for lang in sorted({item.lang for item in concept.descriptors}):
            terms = sorted(item.text for item in concept.descriptors if item.lang == lang)
            yield (concept.slug, concept.category or "", lang, ";".join(terms))
    # Terms nobody filed under a concept are still part of the vocabulary the pages
    # search, so they go in as their own rows rather than disappearing.
    orphan = session.scalars(
        select(Descriptor).where(Descriptor.concept_id.is_(None)).order_by(Descriptor.text)
    ).all()
    for descriptor in orphan:
        yield ("", "", descriptor.lang, descriptor.text)


def _receptor_rows(molecules: Sequence[Molecule]) -> Iterable[Sequence[Any]]:
    for molecule in molecules:
        activities = sorted(
            molecule.receptor_activities,
            key=lambda item: (item.receptor.symbol if item.receptor else "", item.assay or ""),
        )
        for activity in activities:
            receptor = activity.receptor
            yield (
                molecule.cas,
                receptor.symbol if receptor else "",
                receptor.family if receptor else "",
                receptor.species if receptor else "",
                activity.assay or "",
                "" if activity.ec50_um is None else activity.ec50_um,
                "" if activity.efficacy is None else activity.efficacy,
                activity.source.slug if activity.source else "",
            )


def _source_rows(session: Session) -> Iterable[Sequence[Any]]:
    for source in session.scalars(select(Source).order_by(Source.slug)):
        yield (source.slug, source.name, source.url or "", source.license_note or "")


def _record_rows(session: Session) -> Iterable[Sequence[Any]]:
    """Which upstream row each molecule was aligned from.

    The payload those rows carried stays out (it is the upstream's text, not ours),
    but the keys are ours to publish: they say where every fact came from.
    """
    records = session.scalars(
        select(SourceRecord)
        .options(
            selectinload(SourceRecord.source).selectinload(Source.records),
            selectinload(SourceRecord.molecule),
        )
        .order_by(SourceRecord.source_id, SourceRecord.external_id)
    ).all()
    for record in records:
        yield (
            record.molecule.cas if record.molecule else "",
            record.source.slug if record.source else "",
            record.external_id,
            record.raw_name or "",
            record.raw_cas or "",
            record.match_method,
            str((record.payload or {}).get("hazard") or ""),
            str((record.payload or {}).get("note") or ""),
        )


# --------------------------------------------------------------------------- #
# files
# --------------------------------------------------------------------------- #


def _detection_rows() -> Iterable[Sequence[Any]]:
    """The instrument table as authored in ``data/detection.csv``."""
    path = detection.DEFAULT_PATH
    if not path.is_file():
        return
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    for row in rows:
        yield tuple((row.get(column) or "").strip() for column in _DETECTION_COLUMNS)


def _threshold_rows() -> Iterable[Sequence[Any]]:
    """The harvested threshold table, as ``olfactory-map thresholds`` wrote it."""
    path = thresholds.DEFAULT_PATH
    if not path.is_file():
        return
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8")))
    for row in rows:
        yield tuple((row.get(column) or "").strip() for column in _THRESHOLD_COLUMNS)


def _recipe_rows() -> Iterable[Sequence[Any]]:
    """The composite-smell table as authored in ``data/recipes.csv``."""
    path = recipes.DEFAULT_PATH
    if not path.is_file():
        return
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    for row in rows:
        yield tuple((row.get(column) or "").strip() for column in _RECIPE_COLUMNS)


def _write_csv(path: Path, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> DatasetFile:
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow(row)
            count += 1
    return DatasetFile(name=path.name, rows=count, bytes_=path.stat().st_size, sha256=_sha256(path))


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_zip(folder: Path, stamp: datetime) -> DatasetFile:
    """The whole folder as one file, with fixed timestamps so a rebuild matches.

    A release needs an upload, and a downloader would rather have one file than nine;
    the entries keep the folder name so unzipping does not scatter files.
    """
    archive = folder.parent / f"{folder.name}.zip"
    members = sorted(path for path in folder.iterdir() if path.is_file())
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in members:
            info = zipfile.ZipInfo(f"{folder.name}/{path.name}", date_time=stamp.timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, path.read_bytes())
    return DatasetFile(
        name=archive.name, rows=len(members), bytes_=archive.stat().st_size, sha256=_sha256(archive)
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_commit() -> str | None:
    """The commit the package was built from, when the build runs inside the repo."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - git missing
        return None
    commit = result.stdout.strip()
    return commit if result.returncode == 0 and len(commit) == 40 else None


def _manifest_payload(manifest: DatasetManifest, *, author: str) -> dict[str, Any]:
    return {
        "format": DATASET_FORMAT,
        "name": DATASET_NAME,
        "version": manifest.version,
        "generated_at": manifest.generated_at,
        "package_version": __version__,
        "git_commit": _git_commit(),
        "authors": [author],
        "license": "CC-BY-4.0 (project-authored curation); upstream rows keep their own terms",
        "files": [
            {"name": item.name, "rows": item.rows, "bytes": item.bytes_, "sha256": item.sha256}
            for item in manifest.files
        ],
    }


def _citation(*, version: str, author: str, released: str, molecules: int) -> str:
    """CFF for the package, in English: it is the file citation tools read.

    The Chinese title moves into the abstract, next to the English one, so a citation
    manager still knows what to call it in either language. The size is passed in: a
    typed-in "1,993 molecules" would still say that after the next import.
    """
    abstract = (
        f"A cross-catalogue odour index aligned by CAS: {molecules:,} molecules with their "
        "odour descriptors, receptor evidence, measurement routes, odour thresholds "
        "against occupational limits, and the composite smells they compose. "
        "Chinese and English names are kept as separate, traced columns. "
        "中文名：嗅图 Olfactory Map — 跨库气味索引与规范化层。"
    )
    return (
        "cff-version: 1.2.0\n"
        'message: "If you use this index, cite it as below."\n'
        "type: dataset\n"
        "authors:\n"
        f"  - name: {json.dumps(author, ensure_ascii=False)}\n"
        'title: "Olfactory Map: a cross-catalogue odour index aligned by CAS"\n'
        f"abstract: {json.dumps(abstract, ensure_ascii=False)}\n"
        f"version: {json.dumps(version)}\n"
        f"date-released: {released}\n"
        f'doi: "{CONCEPT_DOI}"\n'
        'license: "CC-BY-4.0"\n'
        'repository-code: "https://github.com/JinniSense/olfactory-map"\n'
        "keywords:\n"
        "  - odour\n"
        "  - olfaction\n"
        "  - chemistry\n"
        "  - dataset\n"
        "  - odour threshold\n"
        "  - gas detection\n"
    )


def _readme(manifest: DatasetManifest, *, author: str) -> str:
    """The package README: English first, then the Chinese text the curators read.

    Someone outside China meets the CSVs before the site, so the file they open first
    has to explain itself in English. The Chinese version stays below a rule rather
    than being replaced, because that is the language the data decisions were written in.
    """
    counts = {item.name: item.rows for item in manifest.files}
    return (
        f"{_readme_en(manifest, counts=counts, author=author)}\n---\n\n"
        f"{_readme_zh(manifest, counts=counts, author=author)}"
    )


def _readme_zh(manifest: DatasetManifest, *, counts: Mapping[str, int], author: str) -> str:
    today = manifest.generated_at[:10]
    table = "\n".join(
        f"| `{name}` | {counts.get(name, 0)} | {text} |"
        for name, text in (
            (MOLECULES, "一个分子一行：标识、结构、中文名、计数与来源"),
            (NAMES_ZH, "中文名一行一条，`kind` 分正名与别名，`note` 记存疑之处"),
            (ODOR, "气味描述词一行一条，`source` 是上游站点，`concept` 是本项目的归类"),
            (CONCEPTS, "概念词表：同一概念下的中英词条，`;` 分隔"),
            (RECEPTORS, "受体证据一行一条：受体、家族、物种、实验、EC50、效力"),
            (SOURCES, "上游来源清单，含各自的使用条款说明"),
            (
                RECORDS,
                "每个分子是从上游哪一行对过来的（原始行不随包发布；只带本项目自写的 hazard 两列）",
            ),
            (DETECTION, "每个分子能用哪类仪器测：量程、分辨率、交叉干扰与来源"),
            (THRESHOLDS, "嗅觉阈值与职业限值（ppm，含原文与 HSDB 链接），算得出「闻到是否已超限」"),
            (RECIPES, "复合气味（书香、雨后土味…）拆成的分子与角色，含依据"),
        )
    )
    return f"""# 嗅图 · Olfactory Map 数据集 v{manifest.version}

跨库气味索引与规范化层的数据切片，按 CAS 对齐。生成于 {today}，构建版本
{__version__}。构建机提交号见 `{MANIFEST_NAME}` 的 `git_commit`。

## 里面有什么

| 文件 | 行数 | 内容 |
| --- | --- | --- |
{table}

所有 CSV 是 **UTF-8 带 BOM**、逗号分隔、`;` 用于一格里放多个值；行按 `cas` 排序，
下载后可以用 SHA-256（见 `{MANIFEST_NAME}`）核对是否被改动。

## 字段说明（只列需要解释的）

- `molecules.cas_aliases` —— 同一化合物在上游被重复登记时合并掉的其它 CAS，`;` 分隔。
- `molecules.zh_name` / `zh_aliases` —— 本项目整理的译名。上游只给英文名，中文名一律单独
  存放、单独追溯出处，绝不冒充上游事实；上游没给英文名的分子，`preferred_name` 就是 CAS。
- `molecules.en_name` —— 上游没记英文名（`preferred_name` 等于 CAS）时，本项目从 PubChem
  取的分子名（取其同义词表里第一个可读的名字，`DTXSID`／`MFCD` 一类的登记码会被跳过）。
  它同样是本项目的补充，不改写 `preferred_name`；站点和检索页用它给这类分子打头。
- `zh_names.kind` —— `preferred` 是该分子的正名，`alias` 是别名；一个分子最多一个正名。
- `zh_names.provenance` —— `review` 表示由本项目编辑整理（人工拟定，或从 ChemicalBook／
  化源网／维基页面核对后录入）。`note` 里写着「待人工复核」的，说明名字来自网页、还没有人
  逐条核过；`note` 为空的多为已核对过的通用名。
- `odor_descriptors.concept` —— 本项目的概念归类 slug，对照 `{CONCEPTS}`；空值表示该词尚未
  归类。
- `odor_descriptors.source` / `receptor_evidence.source` —— 上游 slug，条款见 `{SOURCES}`。
- `recipes.recipe_slug` —— 配方在 URL 里的标识（`/recipes#old-book`）。**只增不改**：复合气味是一个
  开放的增长集，新气味往表里加；已发布的判断若有更正，改在后续版本里，不回改这一版快照。

## 怎么引用

{author} ({today}). 嗅图 Olfactory Map: a cross-catalogue odour index aligned by CAS
(版本 {manifest.version}) [数据集]. https://doi.org/{CONCEPT_DOI}

```bibtex
@misc{{olfactory_map_{manifest.version.replace(".", "_")},
  title  = {{嗅图 Olfactory Map: a cross-catalogue odour index aligned by CAS}},
  author = {{{author}}},
  year   = {{{today[:4]}}},
  note   = {{版本 {manifest.version}}},
  doi    = {{{CONCEPT_DOI}}},
  url    = {{https://doi.org/{CONCEPT_DOI}}}
}}
```

`{CITATION_NAME}` 是同一份信息的 Citation File Format（GitHub 的 "Cite this
repository" 按钮读它），里面的 `doi:` 是**概念 DOI**{CONCEPT_DOI}——它永远指向最新版。
要锁定这一份快照（复现用），用版本 DOI `{VERSION_DOI}`（`https://doi.org/{VERSION_DOI}`）。

## 来源与许可

三部分条款不同，别混着用：

1. **标识与结构**（CAS、分子式、分子量、SMILES、InChIKey、IUPAC 名）来自 PubChem，
   属于化学事实，随本数据集自由使用。
2. **本项目整理的部分**（中文名与别名、概念归类、按 CAS 的对齐关系、词表）由本项目
   作者完成，按 **CC BY 4.0** 提供，使用时请保留上面的引用。
3. **上游描述词与受体证据**逐行标了 `source`，它们来自 Flavornet、OlfactionBase 等
   站点，**按各自原站条款提供**。再分发这一部分前，请先核对原站当前的使用条款；本
   数据集只做对齐与归类，不是原站的替代品，完整的原始记录请回原站取。

代码本身（生成此包的 CLI、网站）是 Apache-2.0，见仓库 `LICENSE`。

## 已知局限

- 中文名覆盖 {counts.get(NAMES_ZH, 0)} 条、分子 {counts.get(MOLECULES, 0)} 个；其中
  一部分来自 ChemicalBook／化源网／维基的页面核对，标记为 `provenance` 出处，**尚未逐条
  人工复核**——`note` 里写着「待人工复核」的就是这一类。
- 少数分子上游没有英文名（`preferred_name` 就是 CAS），中文名反而更全。
- 传感器响应数据目前为空：这项工作在等可公开的实验记录。
- 本项目不是 CAS 官方数据源，CAS Registry Number 是 ACS 的注册商标，这里只当作对齐用的
  标识符。
"""


def _readme_en(manifest: DatasetManifest, *, counts: Mapping[str, int], author: str) -> str:
    """The English half of the package README: what a reader outside China opens first."""
    today = manifest.generated_at[:10]
    table = "\n".join(
        f"| `{name}` | {counts.get(name, 0)} | {text} |"
        for name, text in (
            (
                MOLECULES,
                "one row per molecule: identifiers, structure, Chinese name, counts, sources",
            ),
            (
                NAMES_ZH,
                "one row per Chinese name; `kind` separates the preferred name from aliases, "
                "`note` says what is uncertain",
            ),
            (
                ODOR,
                "one row per odour descriptor; `source` is the upstream site, `concept` this "
                "project's grouping",
            ),
            (
                CONCEPTS,
                "the concept vocabulary: Chinese and English terms per concept, `;` separated",
            ),
            (
                RECEPTORS,
                "one row per receptor assay: receptor, family, species, assay, EC50, potency",
            ),
            (SOURCES, "the upstream sources, each with its own terms of use"),
            (
                RECORDS,
                "which upstream row each molecule was aligned to (raw rows are not redistributed; "
                "only this project's own hazard columns travel with it)",
            ),
            (
                DETECTION,
                "how each molecule can be measured: range, resolution, cross-interference, "
                "reference",
            ),
            (
                THRESHOLDS,
                "odour thresholds and occupational limits in ppm with the original sentence and "
                "the HSDB link -- together they answer whether smelling it already means "
                "overexposure",
            ),
            (
                RECIPES,
                "composite smells (old books, petrichor, ...) broken into molecules and roles, "
                "with the reason for each",
            ),
        )
    )
    return f"""# Olfactory Map — dataset v{manifest.version}

A cross-catalogue odour index aligned by CAS: one row per molecule, with the odour
terms, receptor evidence and sources it was assembled from. Generated {today}, build
{__version__}; the commit that produced it is recorded in `{MANIFEST_NAME}`
(`git_commit`).

## What is inside

| file | rows | content |
| --- | --- | --- |
{table}

Every CSV is **UTF-8 with a BOM** (Excel opens it by double-click), comma-separated,
with `;` separating several values inside one cell; rows are sorted by `cas`. The
SHA-256 of each file is in `{MANIFEST_NAME}`, so a downloaded copy can be checked.

## Columns that need explaining

- `molecules.cas_aliases` — other CAS numbers under which upstream registered the same
  compound, folded into one row; `;` separated.
- `molecules.zh_name` / `zh_aliases` — Chinese names curated by this project. Upstream
  gave English names; Chinese names are stored and traced separately and never stand in
  for an upstream fact. Where upstream had no English name, `preferred_name` is the CAS.
- `molecules.en_name` — an English name this project took from PubChem when upstream left
  the field empty (`preferred_name` equal to the CAS): the first readable synonym,
  skipping registry codes such as `DTXSID`/`MFCD`. An addition, never a rewrite of
  `preferred_name`.
- `zh_names.kind` — `preferred` is the one name pages and search use, `alias` is anything
  else; a molecule has at most one preferred name.
- `zh_names.provenance` — `review` marks names settled by this project's editors, either
  coined from the structure or taken from ChemicalBook / chemical sourcing sites /
  Wikipedia and checked. A `note` reading 待人工复核 means the name came from a page and
  has not been verified one by one yet.
- `odor_descriptors.concept` — this project's grouping slug, to be read against
  `{CONCEPTS}`; empty means the term has not been grouped yet.
- `odor_descriptors.source` / `receptor_evidence.source` — upstream slug; terms in
  `{SOURCES}`.
- `recipes.recipe_slug` — the identifier used in URLs (`/recipes#old-book`). **Additive,
  never renamed**: composite smells are an open set, so new ones are appended; a
  corrected reading appears in a later version rather than editing a published snapshot.

## Language

Language is a column, not a second dataset:

- `odor_descriptors.lang` says which language a term is in. Rows are currently almost all
  `en` — the Chinese descriptor vocabulary exists (`{CONCEPTS}` carries both), the data
  behind it does not yet. Nothing here is machine-translated.
- Chinese *names* are complete: every molecule has one, in `molecules.zh_name` and
  `{NAMES_ZH}`, each with a provenance and a confidence.
- Names of upstream origin are kept exactly as written, including the occasional
  misspelling; the repository's adjudication table records every correction, so a reader
  can see what upstream said and what was decided.

## How to cite

{author} ({today}). Olfactory Map: a cross-catalogue odour index aligned by CAS
(version {manifest.version}) [dataset]. https://doi.org/{CONCEPT_DOI}

```bibtex
@misc{{olfactory_map_{manifest.version.replace(".", "_")},
  title  = {{Olfactory Map: a cross-catalogue odour index aligned by CAS}},
  author = {{{author}}},
  year   = {{{today[:4]}}},
  note   = {{version {manifest.version}}},
  doi    = {{{CONCEPT_DOI}}},
  url    = {{https://doi.org/{CONCEPT_DOI}}}
}}
```

`{CITATION_NAME}` carries the same information in Citation File Format; GitHub's "Cite
this repository" button reads it, and its `doi:` is the **concept DOI** {CONCEPT_DOI},
which always resolves to the latest version. To pin this snapshot for reproduction, use
the version DOI `{VERSION_DOI}` (https://doi.org/{VERSION_DOI}).

## Sources and licensing

Three parts, three sets of terms — do not mix them:

1. **Identity and structure** (CAS, formula, molecular weight, SMILES, InChIKey, IUPAC
   name) come from PubChem and are chemical facts; use them freely.
2. **What this project made** (Chinese names and aliases, concept grouping, the CAS
   alignment itself, the vocabulary) is published under **CC BY 4.0**; keep the citation.
3. **Upstream descriptors and receptor evidence** carry their `source` on every row and
   stay under the terms of the site they came from (Flavornet, OlfactionBase, HSDB and
   FEMA via PubChem). Check those terms before redistributing this part: the package
   aligns and groups them, it does not replace the sources.

The code that generates this package (CLI, website) is Apache-2.0, see `LICENSE`.

## Known limitations

- Chinese names cover {counts.get(NAMES_ZH, 0)} entries for {counts.get(MOLECULES, 0)}
  molecules. Some were checked against ChemicalBook / chemical sourcing sites / Wikipedia
  and `provenance` says which; names whose `note` says 待人工复核 have not been checked
  case by case.
- A few molecules have no English name upstream (`preferred_name` is the CAS) and only a
  Chinese one.
- Sensor response data is empty: that part waits for publishable measurements.
- This is not an official CAS source. CAS Registry Number is a trademark of the ACS; it
  is used here only as an alignment key.
"""
