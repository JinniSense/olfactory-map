"""How much of the index each layer actually covers.

``/status`` used to show one number, "property completeness", which hid the interesting
part: *which* property is missing, and how many molecules can answer each question the
site asks. This module counts both, per molecule, so the page can say "542 of 1,993
molecules have an odour threshold" instead of a ratio nobody can act on.

The layers are deliberately not averaged into a score. A hazard layer covering 1% of
the index is correct, not deficient -- it only ever lists the gases that hurt and smell
of nothing. A single number would call that a failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, distinct, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from ..models import (
    Descriptor,
    Molecule,
    MoleculeDescriptor,
    MoleculeIndustry,
    MoleculeName,
    ReceptorActivity,
    Source,
)
from . import detection, experimental, hazard, recipes, thresholds


@dataclass(frozen=True, slots=True)
class Layer:
    """One question the index can answer, and how many molecules answer it."""

    key: str
    title: str
    molecules: int
    note: str = ""


@dataclass(frozen=True, slots=True)
class Finding:
    """A count that belongs in the same table but is not a layer of its own."""

    key: str
    title: str
    count: int
    note: str = ""


@dataclass(frozen=True, slots=True)
class CoverageReport:
    molecules: int
    layers: tuple[Layer, ...]
    fields: tuple[Finding, ...]
    descriptor_sources: tuple[Finding, ...]
    languages: tuple[Finding, ...]

    def share(self, molecules: int) -> float:
        return molecules / self.molecules if self.molecules else 0.0


def _filled(session: Session, column: InstrumentedAttribute[Any]) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(Molecule).where(column.is_not(None), column != "")
        )
        or 0
    )


def _not_null(session: Session, column: InstrumentedAttribute[Any]) -> int:
    return int(
        session.scalar(select(func.count()).select_from(Molecule).where(column.is_not(None))) or 0
    )


def _distinct_molecules(
    session: Session, column: InstrumentedAttribute[Any], *where: ColumnElement[bool]
) -> int:
    stmt = select(func.count(distinct(column)))
    for clause in where:
        stmt = stmt.where(clause)
    return int(session.scalar(stmt) or 0)


def collect(session: Session, *, experimental_dir: Path) -> CoverageReport:
    """Count every layer against the molecules the index holds."""
    total = int(session.scalar(select(func.count()).select_from(Molecule)) or 0)
    known = set(session.scalars(select(Molecule.cas)))

    def outside(cas_numbers: set[str]) -> int:
        return len(cas_numbers & known)

    described = _distinct_molecules(session, MoleculeDescriptor.molecule_id)
    named = _distinct_molecules(
        session,
        MoleculeName.molecule_id,
        MoleculeName.lang == "zh",
        MoleculeName.is_preferred.is_(True),
    )
    with_receptor = _distinct_molecules(session, ReceptorActivity.molecule_id)
    with_industry = _distinct_molecules(session, MoleculeIndustry.molecule_id)

    measured = outside(set(experimental.index(experimental_dir)))
    detection_cas = {entry.cas for entry in detection.load()}
    threshold_cas = set(thresholds.load())
    recipe_cas = {cas for item in recipes.load() for cas in item.cas_numbers}
    hazard_count = hazard.collect(session).total

    layers = (
        Layer("zh_names", "中文名", named, "正名；别名另计"),
        Layer(
            "descriptors",
            "气味描述词",
            described,
            "至少一个概念词；含 26 个标为 odorless 的危险气体",
        ),
        Layer("receptors", "受体证据", with_receptor, "OlfactionBase 的 OR–气味物质对"),
        Layer("thresholds", "嗅觉阈值或限值", outside(threshold_cas), "HSDB 注释，含原文"),
        Layer("detection", "检测方法", outside(detection_cas), "行业轴上的分子全覆盖"),
        Layer("industries", "行业归属", with_industry, "12 个行业、50 个工艺环节"),
        Layer("measured", "实测 3D 坐标", measured, "PDB 配体，不是纯物质晶体"),
        Layer("hazard", "无味危险气体", hazard_count, "这一层刻意小：无味但有害"),
        Layer("recipes", "出现在气味配方", outside(recipe_cas), "10 个复合气味"),
    )

    fields = (
        Finding("formula", "分子式", _filled(session, Molecule.formula)),
        Finding("weight", "分子量", _not_null(session, Molecule.molecular_weight)),
        Finding("smiles", "SMILES", _filled(session, Molecule.smiles)),
        Finding("inchi", "InChIKey", _filled(session, Molecule.inchi_key)),
        Finding("iupac", "IUPAC 名", _filled(session, Molecule.iupac_name)),
    )

    source_rows = session.execute(
        select(Source.slug, func.count(distinct(MoleculeDescriptor.molecule_id)))
        .join(MoleculeDescriptor, MoleculeDescriptor.source_id == Source.id)
        .group_by(Source.slug)
        .order_by(func.count(distinct(MoleculeDescriptor.molecule_id)).desc())
    ).all()
    descriptor_sources = tuple(
        Finding(str(slug), str(slug), int(molecules)) for slug, molecules in source_rows
    )

    language_rows = session.execute(
        select(Descriptor.lang, func.count(MoleculeDescriptor.id))
        .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id)
        .group_by(Descriptor.lang)
        .order_by(func.count(MoleculeDescriptor.id).desc())
    ).all()
    languages = tuple(Finding(str(lang), str(lang), int(rows)) for lang, rows in language_rows)

    return CoverageReport(
        molecules=total,
        layers=layers,
        fields=fields,
        descriptor_sources=descriptor_sources,
        languages=languages,
    )
