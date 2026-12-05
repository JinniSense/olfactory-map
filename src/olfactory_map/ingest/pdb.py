"""Experimental ligand coordinates from the PDB.

The site can draw a molecule twice: once as a conformer this project computes from
SMILES, and -- where one exists -- once from X-ray coordinates somebody measured. The
measured ones come from the Protein Data Bank, whose data is public domain, and they
show the molecule **as bound inside a protein**: that is the closest thing to the
environment a smell is read in. It is not a crystal structure of the pure substance;
the Cambridge Structural Database holds those and its licence forbids redistribution.

Two steps, both cached on disk:

1. match a molecule to a PDB chemical component. The component dictionary keys ligands
   by the ionisation state the crystal showed (`[O-]C(=O)...` for a carboxylate), so
   matching runs on neutralised, stereo-free SMILES -- otherwise every acid and amine
   in the index would miss.
2. pull that component's atoms out of one entry and give them the bonding our own
   SMILES says they have, because an X-ray file records atoms and distances, not bond
   orders.
"""

from __future__ import annotations

import gzip
import json
import re
import shutil
import ssl
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from importlib import import_module
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Molecule
from ..services.http import USER_AGENT

# RDKit ships stub files this mypy version cannot parse (see services/structures.py),
# so the library is reached through import_module and stays untyped here too.
_chem: Any = import_module("rdkit.Chem")
_all_chem: Any = import_module("rdkit.Chem.AllChem")
_determine: Any = import_module("rdkit.Chem.rdDetermineBonds")
import_module("rdkit").rdBase.DisableLog("rdApp.*")

DICTIONARY_URL = "https://files.rcsb.org/pub/pdb/data/monomers/components.cif.gz"
ENTRY_URL = "https://files.rcsb.org/download/{pdb_id}.cif"
SEARCH_URL = "https://search.rcsb.org/rcsbsearch/v2/query"
DICTIONARY_NAME = "components.cif.gz"

# One entry is enough: the question is what shape the molecule takes when something
# binds it, not which structure is the finest, and the first answer is stable.
_ENTRY_QUERY: dict[str, object] = {
    "query": {
        "type": "terminal",
        "service": "text_chem",
        "parameters": {
            "attribute": "rcsb_chem_comp_container_identifiers.comp_id",
            "operator": "exact_match",
            "value": "",
        },
    },
    "return_type": "entry",
    "request_options": {"paginate": {"start": 0, "rows": 1}},
}


@dataclass(frozen=True, slots=True)
class Ligand:
    """One measured conformation of one of our molecules."""

    cas: str
    comp_id: str
    pdb_id: str
    mol_block: str
    atoms: int


@dataclass(slots=True)
class LigandStats:
    requested: int = 0
    written: int = 0
    no_ligand: int = 0
    no_entry: int = 0
    rejected: int = 0
    failed: int = 0

    def describe(self) -> str:
        return " ".join(f"{key}={value}" for key, value in asdict(self).items())


_PROTONATION_LAYER = re.compile(r"/[pq][-+]?\d+")


def _ssl_context() -> ssl.SSLContext:
    """A trust store that knows RCSB's chain.

    ``urllib`` uses the system store, which on Windows often lacks the intermediate
    certificates these hosts serve; ``certifi`` ships with the dev extra and is used
    when it is installed.
    """
    try:
        import certifi
    except ModuleNotFoundError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _fetch_text(url: str, *, timeout: float = 60.0) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        return response.read().decode("utf-8", errors="replace")


def _neutral_key(smiles: str) -> str | None:
    """An InChIKey that ignores protonation, so an acid can meet its own anion.

    Standard InChI keeps protonation in its own layer (`/p-1` for a carboxylate), so
    dropping that layer turns vanillate and vanillic acid into the same key while
    leaving vanillin -- a different substance -- alone. Comparing neutralised SMILES
    would do the same job with an extra dependency and more places to go wrong.
    """
    molecule = _chem.MolFromSmiles(smiles)
    if molecule is None:
        return None
    inchi = _chem.MolToInchi(molecule)
    if not inchi:
        return None
    return _chem.InchiToInchiKey(_PROTONATION_LAYER.sub("", inchi))


_SMILES_ROW = re.compile(r'^(\S+)\s+SMILES(?:_CANONICAL)?\s+.*?"(.+)"\s*$')


def dictionary_path(cache_dir: Path) -> Path:
    return cache_dir / DICTIONARY_NAME


def download_dictionary(cache_dir: Path, *, timeout: float = 600.0) -> Path:
    """Fetch the component dictionary (~120 MB); RCSB rebuilds it weekly."""
    path = dictionary_path(cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(DICTIONARY_URL, headers={"User-Agent": USER_AGENT})
    with (
        urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response,
        path.open("wb") as handle,
    ):
        shutil.copyfileobj(response, handle)
    return path


def ligand_index(cache_dir: Path, molecules: Iterable[Molecule]) -> dict[str, list[str]]:
    """``cas -> [comp_id]`` for the molecules the component dictionary can name.

    The dictionary is read once for the whole index: parsing 52 000 ligand SMILES takes
    a few seconds, which is cheaper than one lookup per molecule.
    """
    wanted: dict[str, str] = {}
    for molecule in molecules:
        if not molecule.smiles:
            continue
        key = _neutral_key(molecule.smiles)
        if key is not None:
            wanted.setdefault(key, molecule.cas)

    found: dict[str, list[str]] = {}
    with gzip.open(dictionary_path(cache_dir), "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            match = _SMILES_ROW.match(line.rstrip())
            if match is None:
                continue
            comp_id, smiles = match.group(1), match.group(2)
            key = _neutral_key(smiles)
            if key is None:
                continue
            cas = wanted.get(key)
            if cas is not None:
                found.setdefault(cas, []).append(comp_id)
    return {cas: sorted(set(comps)) for cas, comps in found.items()}


def first_entry(comp_id: str, *, post: Callable[[str], str] | None = None) -> str | None:
    """The PDB id of one entry that contains this component."""
    query: Any = json.loads(json.dumps(_ENTRY_QUERY))
    parameters = query["query"]["parameters"]
    parameters["value"] = comp_id
    payload = json.loads((post or _post_json)(json.dumps(query)))
    result = payload.get("result_set") or []
    return result[0]["identifier"] if result else None


def _post_json(body: str) -> str:
    request = urllib.request.Request(
        SEARCH_URL,
        data=body.encode("utf-8"),
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60, context=_ssl_context()) as response:
        return response.read().decode("utf-8")


def entry_text(pdb_id: str, *, fetch: Callable[[str], str] | None = None) -> str:
    return (fetch or _fetch_text)(ENTRY_URL.format(pdb_id=pdb_id))


def _atom_site(text: str) -> tuple[list[str], list[list[str]]]:
    """The mmCIF ``_atom_site`` loop as (column names, rows)."""
    columns: list[str] = []
    rows: list[list[str]] = []
    in_loop = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("_atom_site."):
            columns.append(line.split(".", 1)[1])
            in_loop = True
            continue
        if not in_loop:
            continue
        if not line or line.startswith(("#", "_", "loop_")):
            break
        rows.append(line.split())
    return columns, rows


def ligand_mol_block(entry_cif: str, comp_id: str, template_smiles: str) -> tuple[str, int] | None:
    """One instance of ``comp_id`` as an SDF block with our molecule's bonding.

    An X-ray entry gives elements and coordinates and nothing else, so bond orders have
    to come from the molecule we already know; inferring them from distances alone gets
    aromatic rings wrong. Returns ``None`` when the entry does not hold this component
    in a shape our SMILES agrees with -- drawing a fragment or a different substance in
    a familiar-looking picture would be worse than drawing nothing.
    """
    columns, rows = _atom_site(entry_cif)
    if not columns:
        return None
    index = {name: position for position, name in enumerate(columns)}
    comp_column = index.get("label_comp_id", index.get("auth_comp_id"))
    asym_column = index.get("label_asym_id", index.get("auth_asym_id"))
    alt_column = index.get("label_alt_id")
    if comp_column is None or asym_column is None:
        return None

    instances: dict[str, list[list[str]]] = {}
    for row in rows:
        if row[comp_column] != comp_id:
            continue
        if alt_column is not None and row[alt_column] not in (".", "A", "?"):
            continue  # alternate conformations: keep the first, ignore the rest
        instances.setdefault(row[asym_column], []).append(row)
    if not instances:
        return None
    atoms = next(iter(instances.values()))

    template = _chem.MolFromSmiles(template_smiles)
    if template is None:
        return None
    template = _chem.RemoveHs(template)
    if template.GetNumAtoms() != len(atoms):
        return None  # a fragment, or a different substance in the same slot

    observed = _chem.RWMol()
    conformer = _chem.Conformer(len(atoms))
    for position, row in enumerate(atoms):
        observed.AddAtom(_chem.Atom(row[index["type_symbol"]]))
        conformer.SetAtomPosition(
            position,
            (
                float(row[index["Cartn_x"]]),
                float(row[index["Cartn_y"]]),
                float(row[index["Cartn_z"]]),
            ),
        )
    observed.AddConformer(conformer)
    molecule = observed.GetMol()
    _chem.SanitizeMol(molecule, _chem.SANITIZE_NONE)
    _determine.DetermineConnectivity(molecule)

    try:
        bonded = _all_chem.AssignBondOrdersFromTemplate(template, molecule)
    except (ValueError, RuntimeError):
        return None
    for atom in bonded.GetAtoms():  # the transfer leaves explicit-valence flags behind
        atom.SetNoImplicit(False)
        atom.SetNumRadicalElectrons(0)
    try:
        _chem.SanitizeMol(bonded)
    except Exception:  # a ligand that will not sanitise is not shippable
        return None

    if _neutral_key(_chem.MolToSmiles(bonded)) != _neutral_key(template_smiles):
        return None

    with_hydrogens = _chem.AddHs(bonded, addCoords=True)
    return _chem.MolToMolBlock(with_hydrogens), with_hydrogens.GetNumAtoms()


def collect(
    session: Session,
    cache_dir: Path,
    *,
    fetch: Callable[[str], str] | None = None,
    post: Callable[[str], str] | None = None,
    cas_numbers: Iterable[str] | None = None,
) -> tuple[list[Ligand], LigandStats]:
    """Find and extract one measured conformation per molecule, where one exists."""
    stmt = select(Molecule).order_by(Molecule.cas)
    if cas_numbers is not None:
        stmt = stmt.where(Molecule.cas.in_(list(cas_numbers)))
    molecules = list(session.scalars(stmt))
    by_cas = {molecule.cas: molecule for molecule in molecules}

    stats = LigandStats()
    index = ligand_index(cache_dir, molecules)
    results: list[Ligand] = []
    for cas, comp_ids in sorted(index.items()):
        molecule = by_cas[cas]
        if not molecule.smiles:
            continue
        stats.requested += 1
        blocked = False
        for comp_id in comp_ids:
            try:
                pdb_id = first_entry(comp_id, post=post)
                text = entry_text(pdb_id, fetch=fetch) if pdb_id else ""
            except Exception:  # one dead ligand must not stop the run
                stats.failed += 1
                continue
            if not pdb_id:
                continue
            extracted = ligand_mol_block(text, comp_id, molecule.smiles)
            if extracted is None:
                stats.rejected += 1
                continue
            block, atoms = extracted
            results.append(
                Ligand(cas=cas, comp_id=comp_id, pdb_id=pdb_id, mol_block=block, atoms=atoms)
            )
            stats.written += 1
            blocked = True
            break
        if not blocked:
            stats.no_entry += 1
    stats.no_ligand = len(molecules) - len(index)
    return results, stats


def write_ligands(results: Iterable[Ligand], target: Path) -> int:
    """Write one SDF per molecule plus the index the site reads."""
    target.mkdir(parents=True, exist_ok=True)
    rows: list[str] = []
    written = 0
    for ligand in results:
        (target / f"{ligand.cas}.sdf").write_text(ligand.mol_block, encoding="utf-8")
        rows.append(f"{ligand.cas},{ligand.pdb_id},{ligand.comp_id},{ligand.atoms}")
        written += 1
    # The header stays first; sorting the whole list once moved it into the middle.
    header = "cas,pdb_id,comp_id,atoms"
    (target / "INDEX.csv").write_text("\n".join([header, *sorted(rows)]) + "\n", encoding="utf-8")
    return written
