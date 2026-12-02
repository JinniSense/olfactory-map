"""Draw molecule structures locally so the index never ships someone else's image.

ChemicalBook and Wikipedia both show structure pictures, and both are their own
graphic works under their own terms; copying them into a public repository is
redistribution, not citation. The structure itself is a fact we already hold as
SMILES, so RDKit draws it here and the result belongs to this project -- one
consistent style across all 846 molecules that have SMILES.
"""

from __future__ import annotations

import contextlib
import math
from functools import lru_cache
from importlib import import_module
from typing import Any, TypeAlias

Vec3: TypeAlias = tuple[float, float, float]

# RDKit ships stub files this mypy version cannot parse (a duplicate parameter in
# rdmolfiles.pyi), and a syntax error there stops the whole type check. Loading the
# package by name keeps it untyped instead of letting it break `mypy src`.
_rdkit: Any = import_module("rdkit")
_chem: Any = import_module("rdkit.Chem")
_draw: Any = import_module("rdkit.Chem.Draw.rdMolDraw2D")
_all_chem: Any = import_module("rdkit.Chem.AllChem")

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


# --- 3D ball-and-stick ------------------------------------------------------------
# RDKit can generate a conformer but cannot draw one, so the projection, the depth
# sorting and the shading happen here. Everything is deterministic -- fixed seed,
# fixed orientation -- so the same molecule always produces the same picture.

_BOX_W = 360
_BOX_H = 280
_PADDING = 18
_MAX_SCALE = 34.0  # px per angstrom: big enough to fill the frame, small enough
# that a three-atom molecule is not blown up into three discs
_TILT = 0.42  # radians: enough depth to read, not enough to foreshorten the skeleton
_YAW = 0.30

_ATOM_COLORS = {
    "C": "#3c454f",
    "N": "#3f6dd3",
    "O": "#d34a4a",
    "S": "#c9a227",
    "P": "#d97a2b",
    "F": "#2f9e44",
    "CL": "#2f9e44",
    "BR": "#a5512a",
    "I": "#7b4fa8",
}
_ATOM_RADII = {"C": 0.30, "N": 0.32, "O": 0.32, "S": 0.36, "P": 0.36}
_FALLBACK_COLOR = "#5b6672"
_FALLBACK_RADIUS = 0.32


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(vector: Vec3) -> Vec3:
    length = _dot(vector, vector) ** 0.5 or 1.0
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _orient(coords: list[Vec3], yaw: float) -> list[Vec3]:
    """Line the longest axis up with x and the widest perpendicular with y.

    A full PCA would pull in numpy; for a few dozen atoms the farthest pair is the
    long axis and the atom farthest from that line gives the second one, which is
    enough to fill the frame.
    """
    count = len(coords)
    centre: Vec3 = (
        sum(point[0] for point in coords) / count,
        sum(point[1] for point in coords) / count,
        sum(point[2] for point in coords) / count,
    )
    centred = [_sub(point, centre) for point in coords]

    longest: Vec3 = (1.0, 0.0, 0.0)
    best = -1.0
    for left in range(count):
        for right in range(left + 1, count):
            span = _dot(_sub(centred[right], centred[left]), _sub(centred[right], centred[left]))
            if span > best:
                best = span
                longest = _sub(centred[right], centred[left])
    axis_x = _unit(longest)

    axis_y: Vec3 = (0.0, 0.0, 1.0)
    widest = 0.0
    for point in centred:
        along = _dot(point, axis_x)
        projection: Vec3 = (axis_x[0] * along, axis_x[1] * along, axis_x[2] * along)
        off_axis = _sub(point, projection)
        span = _dot(off_axis, off_axis)
        if span > widest:
            widest = span
            axis_y = off_axis
    if widest < 1e-12:
        # A linear molecule has no second axis; any perpendicular will do.
        axis_y = (1.0, 0.0, 0.0) if abs(axis_x[0]) < 0.9 else (0.0, 0.0, 1.0)
    axis_y = _unit(axis_y)
    axis_z: Vec3 = (
        axis_x[1] * axis_y[2] - axis_x[2] * axis_y[1],
        axis_x[2] * axis_y[0] - axis_x[0] * axis_y[2],
        axis_x[0] * axis_y[1] - axis_x[1] * axis_y[0],
    )

    rotated: list[Vec3] = []
    for point in centred:
        x = _dot(point, axis_x)
        y = _dot(point, axis_y)
        z = _dot(point, axis_z)
        # Two small turns: one about the vertical axis so a flat ring is seen at an
        # angle, one about the long axis so its two faces are not seen edge-on.
        x, z = x * math.cos(yaw) + z * math.sin(yaw), z * math.cos(yaw) - x * math.sin(yaw)
        tilted_y = y * math.cos(_TILT) - z * math.sin(_TILT)
        tilted_z = y * math.sin(_TILT) + z * math.cos(_TILT)
        rotated.append((x, tilted_y, tilted_z))
    return rotated


def _best_view(coords: list[Vec3]) -> list[Vec3]:
    """Pick the rotation that leaves the fewest atoms hidden behind another.

    A still picture cannot be turned, so the angle is chosen instead: twelve yaws
    around the long axis, the one whose closest two projected atoms are furthest
    apart wins. For a dozen atoms this costs nothing, and it is still deterministic.
    """
    best = _orient(coords, 0.0)
    best_gap = -1.0
    for step in range(12):
        candidate = _orient(coords, step * math.pi / 12)
        closest = min(
            (
                (candidate[left][0] - candidate[right][0]) ** 2
                + (candidate[left][1] - candidate[right][1]) ** 2
            )
            ** 0.5
            for left in range(len(candidate))
            for right in range(left + 1, len(candidate))
        )
        if closest > best_gap:
            best_gap = closest
            best = candidate
    return best


@lru_cache(maxsize=512)
def render_3d_svg(smiles: str | None) -> str | None:
    """Return a ball-and-stick SVG of the lowest-energy conformer, or ``None``.

    Embedding costs tens of milliseconds against the 2D drawer's few, so this cache
    is smaller than ``render_svg``'s. Hydrogens are left out of the drawing: they
    hide the carbon skeleton without telling the reader anything about shape.
    """
    if not smiles or not smiles.strip():
        return None
    molecule = _chem.MolFromSmiles(smiles)
    if molecule is None:
        return None
    molecule = _chem.AddHs(molecule)
    params = _all_chem.ETKDGv3()
    params.randomSeed = 0x5EED
    if _all_chem.EmbedMolecule(molecule, params) != 0:
        return None
    with contextlib.suppress(ValueError, RuntimeError):  # MMFF lacks some elements
        _all_chem.MMFFOptimizeMolecule(molecule, maxIters=400)

    conformer = molecule.GetConformer()
    atoms = [atom for atom in molecule.GetAtoms() if atom.GetAtomicNum() > 1]
    if not atoms:
        return None
    position = {atom.GetIdx(): slot for slot, atom in enumerate(atoms)}
    coords = [tuple(conformer.GetAtomPosition(atom.GetIdx()))[:3] for atom in atoms]
    rotated = _best_view(coords)

    depth = [point[2] for point in rotated]
    near, far = max(depth), min(depth)
    reach = max(near - far, 1e-6)
    scale = min(
        _MAX_SCALE,
        (_BOX_W / 2 - _PADDING) / (max(abs(point[0]) for point in rotated) or 1.0),
        (_BOX_H / 2 - _PADDING) / (max(abs(point[1]) for point in rotated) or 1.0),
    )

    def project(point: tuple[float, float, float]) -> tuple[float, float, float]:
        # Nearer atoms sit larger and are drawn later; that is the whole depth cue
        # a still picture has.
        factor = 1.0 + 0.28 * (point[2] - (near + far) / 2) / reach
        return (
            _BOX_W / 2 + point[0] * scale * factor,
            _BOX_H / 2 - point[1] * scale * factor,
            factor,
        )

    screen = [project(point) for point in rotated]
    symbols = [atom.GetSymbol().upper() for atom in atoms]

    sticks: list[tuple[float, str]] = []
    for bond in molecule.GetBonds():
        begin, end = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if begin not in position or end not in position:
            continue  # a bond to a hydrogen we are not drawing
        left, right = position[begin], position[end]
        (x1, y1, f1), (x2, y2, f2) = screen[left], screen[right]
        depth_hint = (rotated[left][2] + rotated[right][2]) / 2
        width = 2.6 * (f1 + f2) / 2
        order = bond.GetBondTypeAsDouble()
        offset_x, offset_y = _perpendicular(x1, y1, x2, y2, width)
        for step in _bond_steps(order):
            dx, dy = offset_x * step, offset_y * step
            # Each half takes its own atom's colour, the way a real ball-and-stick
            # model is painted.
            for (ax, ay), (bx, by), colour in (
                (
                    (x1 + dx, y1 + dy),
                    ((x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy),
                    _color(symbols[left]),
                ),
                (
                    ((x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy),
                    (x2 + dx, y2 + dy),
                    _color(symbols[right]),
                ),
            ):
                sticks.append(
                    (
                        depth_hint,
                        f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" '
                        f'stroke="{colour}" stroke-width="{width:.1f}" stroke-linecap="round"/>',
                    )
                )

    balls: list[tuple[float, str]] = []
    for slot, symbol in enumerate(symbols):
        x, y, factor = screen[slot]
        radius = _ATOM_RADII.get(symbol, _FALLBACK_RADIUS) * scale * factor
        balls.append(
            (
                rotated[slot][2],
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius:.1f}" '
                f'fill="url(#{_gradient_id(symbol)})"/>',
            )
        )

    # Painter's algorithm: everything is sorted by depth, far first.
    parts = [stick for _depth, stick in sorted(sticks, key=lambda item: item[0])]
    parts.extend(ball for _depth, ball in sorted(balls, key=lambda item: item[0]))
    shading = "".join(
        f'<radialGradient id="{_gradient_id(symbol)}" cx="34%" cy="30%" r="70%">'
        f'<stop offset="0%" stop-color="{_lighten(_color(symbol), 0.45)}"/>'
        f'<stop offset="55%" stop-color="{_color(symbol)}"/>'
        f'<stop offset="100%" stop-color="{_darken(_color(symbol), 0.35)}"/></radialGradient>'
        for symbol in sorted(set(symbols))
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_BOX_W} {_BOX_H}" '
        f'width="{_BOX_W}" height="{_BOX_H}" role="img">'
        f"<defs>{shading}</defs>"
        f'<rect width="{_BOX_W}" height="{_BOX_H}" rx="10" fill="#fbfaf7"/>'
        f"{''.join(parts)}</svg>"
    )


def _color(symbol: str) -> str:
    return _ATOM_COLORS.get(symbol, _FALLBACK_COLOR)


def _gradient_id(symbol: str) -> str:
    return f"atom-{symbol.lower()}"


def _darken(colour: str, amount: float) -> str:
    """Mix a hex colour towards black: the shadow that closes the sphere."""
    red, green, blue = (int(colour[index : index + 2], 16) for index in (1, 3, 5))
    mixed = [round(channel * (1.0 - amount)) for channel in (red, green, blue)]
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def _lighten(colour: str, amount: float) -> str:
    """Mix a hex colour towards white: the highlight that makes a disc read as a ball."""
    red, green, blue = (int(colour[index : index + 2], 16) for index in (1, 3, 5))
    mixed = [round(channel + (255 - channel) * amount) for channel in (red, green, blue)]
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def _perpendicular(x1: float, y1: float, x2: float, y2: float, width: float) -> tuple[float, float]:
    dx, dy = x2 - x1, y2 - y1
    length = (dx * dx + dy * dy) ** 0.5 or 1.0
    return -dy / length * width * 0.9, dx / length * width * 0.9


def _bond_steps(order: float) -> tuple[float, ...]:
    """Where to draw the parallel lines of a bond.

    Aromatic bonds get one stick, the way a physical model has one: the delocalised
    ring is not a Kekulé structure, and a second line at this size only muddles it.
    """
    if order >= 3:
        return (-1.0, 0.0, 1.0)
    if 1.9 <= order < 2.1:
        return (-1.0, 1.0)
    return (0.0,)
