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
# RDKit brings numpy along, so the principal-axis view costs nothing extra; a pure
# Python SVD here would be the only reason to write one.
_numpy: Any = import_module("numpy")
_depictor: Any = import_module("rdkit.Chem.rdDepictor")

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
    # Ammonia, water, methane, hydrogen iodide: one heavy atom, so there is no bond to
    # lay out and RDKit falls back to printing "NH3" as a label. Drawing the hydrogens
    # explicitly turns that label into a structure -- and matches the 3D view, which
    # shows the same three hydrogens. Bigger molecules keep their implicit hydrogens,
    # where drawing every H would be clutter.
    if molecule.GetNumHeavyAtoms() <= 1:
        molecule = _chem.AddHs(molecule)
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
    # CPK-ish, softened to sit on the page's warm background. The static SVG, the
    # interactive viewer and the legend all read this one table, so a ball and the
    # swatch that explains it can never drift apart.
    "H": "#e9edf2",
    "C": "#3c454f",
    "N": "#3f6dd3",
    "O": "#d34a4a",
    "S": "#c9a227",
    "P": "#d97a2b",
    "F": "#2f9e44",
    "CL": "#2f9e44",
    "BR": "#a5512a",
    "I": "#7b4fa8",
    "SE": "#7a8b2f",
    # The two noble gases the odorless-hazard list carries; without a colour a helium
    # or radon ball would come out in the unknown-element grey.
    "HE": "#8fc4d4",
    "RN": "#8a6a9e",
    "AR": "#7fc4bf",
    "HG": "#b0b6bd",
}
_ELEMENT_NAMES_ZH = {
    "H": "氢",
    "C": "碳",
    "N": "氮",
    "O": "氧",
    "S": "硫",
    "P": "磷",
    "F": "氟",
    "CL": "氯",
    "BR": "溴",
    "I": "碘",
    "B": "硼",
    "SI": "硅",
    "SE": "硒",
    "NA": "钠",
    "K": "钾",
    "HE": "氦",
    "RN": "氡",
    "AR": "氩",
    "HG": "汞",
}
_ATOM_RADII = {"C": 0.30, "N": 0.32, "O": 0.32, "S": 0.36, "P": 0.36}
_FALLBACK_COLOR = "#5b6672"
_FALLBACK_RADIUS = 0.32


# --- link previews ---------------------------------------------------------------
# Social networks do not render SVG, so a share of a molecule page needs a raster.
_OG_SIZE = 600


@lru_cache(maxsize=1024)
def render_png(smiles: str | None, size: int = _OG_SIZE) -> bytes | None:
    """A square PNG of ``smiles`` for Open Graph previews, or ``None`` if unparseable."""
    if not smiles or not smiles.strip():
        return None
    molecule = _chem.MolFromSmiles(smiles)
    if molecule is None:
        return None
    drawer = _draw.MolDraw2DCairo(size, size)
    drawer.drawOptions().addStereoAnnotation = True
    drawer.DrawMolecule(molecule)
    drawer.FinishDrawing()
    return bytes(drawer.GetDrawingText())


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(vector: Vec3) -> Vec3:
    length = _dot(vector, vector) ** 0.5 or 1.0
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _layout(molecule: Any) -> dict[int, tuple[float, float]]:
    """The 2D depiction RDKit draws, as coordinates we can aim the 3D view at."""
    flat = _chem.Mol(molecule)
    _depictor.Compute2DCoords(flat)
    conformer = flat.GetConformer()
    return {
        atom.GetIdx(): (
            conformer.GetAtomPosition(atom.GetIdx()).x,
            conformer.GetAtomPosition(atom.GetIdx()).y,
        )
        for atom in flat.GetAtoms()
    }


def _fit_to_layout(
    points: list[tuple[float, float]], target: list[tuple[float, float]]
) -> tuple[float, float]:
    """Rotation (and residual) that turns ``points`` onto ``target``.

    The classic 2D Procrustes fit, written out rather than pulling in numpy: the
    best angle maximises cos(theta) * dot + sin(theta) * cross, which is exactly
    atan2(cross, dot). The residual, scaled by the target's own spread, says how
    well the projection can ever match a flat drawing.
    """
    count = len(points)
    ax = sum(point[0] for point in points) / count
    ay = sum(point[1] for point in points) / count
    bx = sum(point[0] for point in target) / count
    by = sum(point[1] for point in target) / count
    a = [(point[0] - ax, point[1] - ay) for point in points]
    b = [(point[0] - bx, point[1] - by) for point in target]

    dot = sum(left[0] * right[0] + left[1] * right[1] for left, right in zip(a, b, strict=True))
    cross = sum(left[0] * right[1] - left[1] * right[0] for left, right in zip(a, b, strict=True))
    theta = math.atan2(cross, dot)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    turned = [(x * cos_t - y * sin_t, x * sin_t + y * cos_t) for x, y in a]

    scale = sum(t[0] * u[0] + t[1] * u[1] for t, u in zip(turned, b, strict=True)) / (
        sum(t[0] * t[0] + t[1] * t[1] for t in turned) or 1.0
    )
    error = sum(
        (t[0] * scale - u[0]) ** 2 + (t[1] * scale - u[1]) ** 2
        for t, u in zip(turned, b, strict=True)
    )
    spread = sum(u[0] * u[0] + u[1] * u[1] for u in b) or 1.0
    return theta, error / spread


def _basis(coords: list[Vec3]) -> tuple[Vec3, Vec3, Vec3, Vec3]:
    """Centre and three axes: longest spread first, widest perpendicular second.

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
            gap = _sub(centred[right], centred[left])
            span = _dot(gap, gap)
            if span > best:
                best = span
                longest = gap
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
    return centre, axis_x, axis_y, axis_z


def _to_basis(point: Vec3, basis: tuple[Vec3, Vec3, Vec3, Vec3]) -> Vec3:
    """Express one atom in the molecule's own frame."""
    centre, axis_x, axis_y, axis_z = basis
    shifted = _sub(point, centre)
    return (_dot(shifted, axis_x), _dot(shifted, axis_y), _dot(shifted, axis_z))


def _view_angles(aligned: list[Vec3], target: list[tuple[float, float]]) -> tuple[float, float]:
    """Yaw around the long axis, then a turn in the picture plane, to match the 2D.

    A ring seen edge-on is a line, so views that lose most of their spread are
    dropped first; among the rest, the one whose flat projection best matches the
    2D layout wins. Then the picture is rotated in its own plane onto that layout,
    which is what makes the two drawings agree on where each substituent points.
    Both angles are returned so the same turn can be applied to hydrogens too.
    """
    candidates = []
    for step in range(12):
        yaw = step * math.pi / 12
        flat = [(point[0], point[1]) for point in (_turn(point, yaw, 0.0) for point in aligned)]
        theta, error = _fit_to_layout(flat, target)
        candidates.append((_spread(flat), error, yaw, theta))

    widest = max(spread for spread, *_rest in candidates)
    seen = [item for item in candidates if item[0] >= widest * 0.75] or candidates
    _spread_best, _error, yaw, theta = min(seen, key=lambda item: item[1])
    return yaw, theta


def _turn(point: Vec3, yaw: float, theta: float) -> Vec3:
    """Apply the chosen view to one atom: yaw in 3D, then the in-plane rotation."""
    cos_y, sin_y = math.cos(yaw), math.sin(yaw)
    x, z = point[0] * cos_y + point[2] * sin_y, point[2] * cos_y - point[0] * sin_y
    y = point[1]
    tilted_y = y * math.cos(_TILT) - z * math.sin(_TILT)
    tilted_z = y * math.sin(_TILT) + z * math.cos(_TILT)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    return (
        x * cos_t - tilted_y * sin_t,
        x * sin_t + tilted_y * cos_t,
        tilted_z,
    )


def _aligned_view(coords: list[Vec3], target: list[tuple[float, float]]) -> list[Vec3]:
    """The conformer turned so its projection sits the way the 2D drawing does."""
    basis = _basis(coords)
    aligned = [_to_basis(point, basis) for point in coords]
    yaw, theta = _view_angles(aligned, target)
    return [_turn(point, yaw, theta) for point in aligned]


def _spread(points: list[tuple[float, float]]) -> float:
    """Area the projected molecule covers: the product of its two main spreads."""
    count = len(points)
    cx = sum(point[0] for point in points) / count
    cy = sum(point[1] for point in points) / count
    xx = sum((point[0] - cx) ** 2 for point in points) / count
    yy = sum((point[1] - cy) ** 2 for point in points) / count
    xy = sum((point[0] - cx) * (point[1] - cy) for point in points) / count
    return max(xx * yy - xy * xy, 0.0)


@lru_cache(maxsize=512)
def conformer_mol_block(smiles: str | None) -> str | None:
    """The 3D conformer as a V2000 mol block, for a viewer that can turn it.

    Same embedding as ``render_3d_svg`` (same seed, so the picture and the block
    agree), but the hydrogens stay in: a viewer that can be rotated by hand has
    room for them, and they show where the shape actually comes from.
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

    # Turn the whole molecule -- hydrogens included -- the way the static drawing is
    # turned, so the viewer opens on the same view as the picture beside it.
    plain = _chem.MolFromSmiles(smiles)
    if plain is not None:
        flat = _layout(plain)
        heavy = [atom for atom in molecule.GetAtoms() if atom.GetAtomicNum() > 1]
        conformer = molecule.GetConformer()
        heavy_coords = [tuple(conformer.GetAtomPosition(atom.GetIdx()))[:3] for atom in heavy]
        # H2 has no heavy atom to aim by; the embedded coordinates are already fine.
        if heavy_coords:
            basis = _basis(heavy_coords)
            aligned = [_to_basis(point, basis) for point in heavy_coords]
            yaw, theta = _view_angles(aligned, [flat[atom.GetIdx()] for atom in heavy])
            for atom in molecule.GetAtoms():
                point = conformer.GetAtomPosition(atom.GetIdx())
                x, y, z = _turn(_to_basis((point.x, point.y, point.z), basis), yaw, theta)
                conformer.SetAtomPosition(atom.GetIdx(), (x, y, z))
    return str(_chem.MolToMolBlock(molecule))


@lru_cache(maxsize=512)
def render_3d_svg(smiles: str | None) -> str | None:
    """Return a ball-and-stick SVG of the lowest-energy conformer, or ``None``.

    Embedding costs tens of milliseconds against the 2D drawer's few, so this cache
    is smaller than ``render_svg``'s. Hydrogens are left out of the drawing: they
    hide the carbon skeleton without telling the reader anything about shape.
    """
    if not smiles or not smiles.strip():
        return None
    plain = _chem.MolFromSmiles(smiles)
    if plain is None:
        return None
    # The layout has to come from the same molecule the 2D drawer sees (no explicit
    # hydrogens), or the two pictures are aimed at different orientations.
    flat = _layout(plain)
    molecule = _chem.AddHs(plain)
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
    target = [flat[atom.GetIdx()] for atom in atoms]
    rotated = _aligned_view(coords, target)
    return _ball_and_stick_svg(
        molecule, rotated, [atom.GetSymbol().upper() for atom in atoms], position
    )


@lru_cache(maxsize=256)
def render_3d_svg_from_block(block: str | None) -> str | None:
    """Ball-and-stick SVG from coordinates that came with the block, as measured.

    Used for the PDB ligand view: those coordinates are already three-dimensional and
    must not be re-embedded, or the picture would stop being the measured shape. The
    orientation is the molecule's own widest spread, which is deterministic and needs
    no reference drawing.
    """
    if not block or not block.strip():
        return None
    molecule = _chem.MolFromMolBlock(block, removeHs=True, sanitize=True)
    if molecule is None or molecule.GetNumConformers() == 0:
        return None
    atoms = [atom for atom in molecule.GetAtoms() if atom.GetAtomicNum() > 1]
    if not atoms:
        return None
    conformer = molecule.GetConformer()
    position = {atom.GetIdx(): slot for slot, atom in enumerate(atoms)}
    coords = [tuple(conformer.GetAtomPosition(atom.GetIdx()))[:3] for atom in atoms]
    rotated = _principal_view(coords)
    return _ball_and_stick_svg(
        molecule, rotated, [atom.GetSymbol().upper() for atom in atoms], position
    )


def _principal_view(coords: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """Turn the molecule so its widest spread runs across the page."""
    points = _numpy.asarray(coords, dtype=float)
    points = points - points.mean(axis=0)
    _vectors, _values, axes = _numpy.linalg.svd(points, full_matrices=False)
    projected = points @ axes
    return [(float(x), float(y), float(z)) for x, y, z in projected]


def _ball_and_stick_svg(
    molecule: Any,
    rotated: list[tuple[float, float, float]],
    symbols: list[str],
    position: dict[int, int],
) -> str:
    """Paint a molecule that already has 3D coordinates, in the order given."""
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


@lru_cache(maxsize=512)
def element_legend(smiles: str | None) -> tuple[tuple[str, str, str], ...]:
    """The elements this molecule is made of, as (symbol, Chinese name, colour).

    Carbon first, then hydrogen, then the rest alphabetically -- that is the order
    a reader looks for them in, and it puts the skeleton ahead of the heteroatoms.
    The colour comes from the same table the balls are painted with, so the swatch
    and the ball it explains cannot disagree.
    """
    if not smiles or not smiles.strip():
        return ()
    molecule = _chem.MolFromSmiles(smiles)
    if molecule is None:
        return ()
    # RDKit spells symbols the way the viewer and the SDF do ("Cl", not "CL"), while
    # the colour table is keyed upper case; the legend shows the former.
    symbols = {atom.GetSymbol() for atom in _chem.AddHs(molecule).GetAtoms()}
    lead = {"C": 0, "H": 1}
    return tuple(
        (symbol, _ELEMENT_NAMES_ZH.get(symbol.upper(), symbol), _color(symbol.upper()))
        for symbol in sorted(symbols, key=lambda item: (lead.get(item, 2), item))
    )


# The order a reader scans heteroatoms in: the ones that usually decide the smell
# first, the halogens together, then the rare ones. Anything else keeps RDKit's
# alphabetical place at the end.
_HETERO_ORDER = ("N", "S", "O", "P", "F", "CL", "BR", "I", "SE")


@lru_cache(maxsize=4096)
def heteroatoms(smiles: str | None) -> tuple[tuple[str, str, str], ...]:
    """Everything in the molecule except carbon and hydrogen, as (symbol, name, colour).

    These are what a flavour chemist looks at after the skeleton: a thiol and an
    alcohol smell nothing alike even when the rest of the molecule matches.
    """
    found = [item for item in element_legend(smiles) if item[0].upper() not in {"C", "H"}]
    return tuple(sorted(found, key=lambda item: heteroatom_key(item[0])))


def heteroatom_key(symbol: str) -> tuple[int, str]:
    """Sort key that puts the familiar heteroatoms first, the rest alphabetically."""
    upper = symbol.upper()
    if upper in _HETERO_ORDER:
        return (_HETERO_ORDER.index(upper), upper)
    return (len(_HETERO_ORDER), upper)


def element_style(symbol: str) -> tuple[str, str]:
    """(Chinese name, colour) for one element, using the same table as the balls."""
    upper = symbol.upper()
    return _ELEMENT_NAMES_ZH.get(upper, symbol), _color(upper)


def contrast_ink(color: str) -> str:
    """White or near-black, whichever stays legible on a swatch of this colour."""
    try:
        channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    except ValueError:
        return "#ffffff"
    red, green, blue = channels
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return "#1c2126" if luminance > 0.6 else "#ffffff"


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
