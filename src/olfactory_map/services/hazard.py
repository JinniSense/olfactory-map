"""Hazards a record states outright, chiefly the odourless-gas layer.

A gas nobody can smell has to carry its danger next to the name: the whole reason the
index holds it is that neither a nose nor a flavour library will ever mention it. The
label and the sentence live in the source row's payload, so they stay traceable to the
cited record instead of being prose someone typed into a template.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..models import Molecule


@dataclass(frozen=True, slots=True)
class Hazard:
    label: str  # 有毒 / 剧毒 / 窒息 / 易燃·窒息 / 放射性
    note: str  # why it hurts, and at what limit


def recorded_hazard(molecule: Molecule) -> Hazard | None:
    """The hazard this molecule's records state, or ``None`` when they state none."""
    for record in molecule.source_records:
        payload = record.payload or {}
        label = str(payload.get("hazard") or "").strip()
        if label:
            return Hazard(label=label, note=str(payload.get("note") or "").strip())
    return None


__all__ = ["Hazard", "recorded_hazard"]
