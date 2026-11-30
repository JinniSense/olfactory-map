"""Draw molecule structures locally so the index never ships someone else's image.

ChemicalBook and Wikipedia both show structure pictures, and both are their own
graphic works under their own terms; copying them into a public repository is
redistribution, not citation. The structure itself is a fact we already hold as
SMILES, so RDKit draws it here and the result belongs to this project -- one
consistent style across all 846 molecules that have SMILES.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from typing import Any

# RDKit ships stub files this mypy version cannot parse (a duplicate parameter in
# rdmolfiles.pyi), and a syntax error there stops the whole type check. Loading the
# package by name keeps it untyped instead of letting it break `mypy src`.
_rdkit: Any = import_module("rdkit")
_chem: Any = import_module("rdkit.Chem")
_draw: Any = import_module("rdkit.Chem.Draw.rdMolDraw2D")

# RDKit writes parse failures to stderr; a bad SMILES is an expected input here,
# not something to spam the logs with.
_rdkit.RDLogger.DisableLog("rdApp.*")

_WIDTH = 320
_HEIGHT = 240


@lru_cache(maxsize=2048)
def render_svg(smiles: str | None) -> str | None:
    """Return an SVG drawing of ``smiles``, or ``None`` when it cannot be parsed."""
    if not smiles or not smiles.strip():
        return None
    molecule = _chem.MolFromSmiles(smiles)
    if molecule is None:
        return None
    drawer = _draw.MolDraw2DSVG(_WIDTH, _HEIGHT)
    # Stereo is part of the structure: (E)-farnesol and (Z)-farnesol must not look
    # the same on the page.
    drawer.drawOptions().addStereoAnnotation = True
    drawer.DrawMolecule(molecule)
    drawer.FinishDrawing()
    svg = drawer.GetDrawingText()
    # Drop the XML declaration: it names a Latin-1 encoding, and the detail view
    # inlines the element straight into a UTF-8 page.
    start = svg.find("<svg")
    return svg[start:] if start >= 0 else svg
