from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.error import HTTPError

from sqlalchemy import select
from sqlalchemy.orm import Session

from olfactory_map.ingest.pubchem import CACHE_VERSION, PubChemClient, enrich_molecules
from olfactory_map.models import Molecule

CIDS_JSON = json.dumps({"IdentifierList": {"CID": [1183]}})
PROPERTIES_JSON = json.dumps(
    {
        "PropertyTable": {
            "Properties": [
                {
                    "CID": 1183,
                    "MolecularFormula": "C8H8O3",
                    "MolecularWeight": "152.15",
                    "SMILES": "COC1=C(C=CC(=C1)C=O)O",
                    "InChIKey": "MWOOGOJBHIARFG-UHFFFAOYSA-N",
                    "IUPACName": "4-hydroxy-3-methoxybenzaldehyde",
                }
            ]
        }
    }
)
NOT_FOUND_JSON = json.dumps({"IdentifierList": {}})


def _client(tmp_path: Path, calls: list[str], not_found: bool = False) -> PubChemClient:
    def fetch(url: str) -> str:
        calls.append(url)
        if "/cids/" in url:
            return NOT_FOUND_JSON if not_found else CIDS_JSON
        return PROPERTIES_JSON

    return PubChemClient(tmp_path / "cache", delay=0, fetch=fetch)


def test_lookup_maps_cas_to_properties(tmp_path: Path) -> None:
    calls: list[str] = []
    compound = _client(tmp_path, calls).lookup("121-33-5")

    assert compound is not None
    assert compound.cid == 1183
    assert compound.formula == "C8H8O3"
    assert compound.molecular_weight == 152.15
    assert compound.smiles == "COC1=C(C=CC(=C1)C=O)O"
    assert compound.inchi_key == "MWOOGOJBHIARFG-UHFFFAOYSA-N"
    assert compound.iupac_name == "4-hydroxy-3-methoxybenzaldehyde"
    assert len(calls) == 2
    assert "compound/name/121-33-5" in calls[0]
    assert "IUPACName" in calls[1]


def test_cache_avoids_a_second_request(tmp_path: Path) -> None:
    calls: list[str] = []
    client = _client(tmp_path, calls)
    client.lookup("121-33-5")
    calls.clear()

    again = client.lookup("121-33-5")

    assert again is not None and again.cid == 1183
    assert calls == []
    assert (tmp_path / "cache" / "121-33-5.json").exists()


def test_missing_cas_is_cached_as_a_miss(tmp_path: Path) -> None:
    calls: list[str] = []
    client = _client(tmp_path, calls, not_found=True)

    assert client.lookup("9999-99-8") is None
    calls.clear()
    assert client.lookup("9999-99-8") is None
    assert calls == []
    assert json.loads((tmp_path / "cache" / "9999-99-8.json").read_text())["cid"] is None


def test_enrich_fills_only_missing_properties(session: Session, tmp_path: Path) -> None:
    session.add_all(
        [
            Molecule(cas="121-33-5", preferred_name="vanillin"),
            Molecule(
                cas="64-17-5",
                preferred_name="ethanol",
                formula="C2H6O",
                smiles="CCO",
                inchi_key="LFQSCWFLJHTTHZ-UHFFFAOYSA-N",
                iupac_name="ethanol",
            ),
            Molecule(cas="50-00-0", preferred_name="formaldehyde"),
        ]
    )
    session.flush()

    calls: list[str] = []

    def fetch(url: str) -> str:
        calls.append(url)
        if "50-00-0" in url:
            return NOT_FOUND_JSON
        return CIDS_JSON if "/cids/" in url else PROPERTIES_JSON

    stats = enrich_molecules(session, PubChemClient(tmp_path / "cache", delay=0, fetch=fetch))

    assert stats.requested == 2
    assert stats.enriched == 1
    assert stats.already_complete == 1
    assert stats.not_found == 1

    vanillin = session.scalar(select(Molecule).where(Molecule.cas == "121-33-5"))
    assert vanillin is not None
    assert vanillin.formula == "C8H8O3"
    assert vanillin.inchi_key == "MWOOGOJBHIARFG-UHFFFAOYSA-N"
    assert vanillin.iupac_name == "4-hydroxy-3-methoxybenzaldehyde"


def test_network_errors_do_not_abort_the_batch(session: Session, tmp_path: Path) -> None:
    session.add_all(
        [
            Molecule(cas="121-33-5", preferred_name="vanillin"),
            Molecule(cas="64-17-5", preferred_name="ethanol"),
        ]
    )
    session.flush()

    def fetch(url: str) -> str:
        if "64-17-5" in url:
            raise OSError("boom")
        return CIDS_JSON if "/cids/" in url else PROPERTIES_JSON

    stats = enrich_molecules(session, PubChemClient(tmp_path / "cache", delay=0, fetch=fetch))

    assert stats.enriched == 1
    assert stats.failed == 1


def test_limit_and_cas_filter(session: Session, tmp_path: Path) -> None:
    session.add_all(
        [
            Molecule(cas="121-33-5", preferred_name="vanillin"),
            Molecule(cas="64-17-5", preferred_name="ethanol"),
        ]
    )
    session.flush()

    calls: list[str] = []
    stats = enrich_molecules(
        session,
        _client(tmp_path, calls),
        cas_numbers=["64-17-5"],
    )

    assert stats.requested == 1
    assert all("121-33-5" not in url for url in calls)


def test_no_xref_fallback_when_the_exact_name_lookup_fails(tmp_path: Path) -> None:
    """The xref index is depositor-supplied and wrong about identity too often.

    It would have resolved exactly one molecule in this index (29354-98-1, as
    1-hexadecanol), and that one caused the only bad CAS merge. Missing structure is
    the better answer.
    """
    requested: list[str] = []

    def fetch(url: str) -> str:
        requested.append(url)
        raise HTTPError(url, 404, "PUGREST.NotFound", None, io.BytesIO(b""))

    assert PubChemClient(tmp_path / "cache", delay=0, fetch=fetch).lookup("29354-98-1") is None
    assert not any("xref/RegistryID" in url for url in requested)
    assert len(requested) == 1


def test_the_name_lookup_requires_an_exact_match(tmp_path: Path) -> None:
    """PubChem's default name search is fuzzy; a near-miss must not become a structure."""
    requested: list[str] = []

    def fetch(url: str) -> str:
        requested.append(url)
        return CIDS_JSON if "/cids/" in url else PROPERTIES_JSON

    PubChemClient(tmp_path / "cache", delay=0, fetch=fetch).lookup("29354-98-1")

    assert "name_type=complete" in requested[0]


def test_a_fuzzy_only_cas_yields_no_compound(tmp_path: Path) -> None:
    """A CAS PubChem only knows vaguely must come back as "no record", not a guess."""
    requested: list[str] = []

    def fetch(url: str) -> str:
        requested.append(url)
        raise HTTPError(url, 404, "PUGREST.NotFound", None, io.BytesIO(b""))

    assert PubChemClient(tmp_path / "cache", delay=0, fetch=fetch).lookup("29354-98-1") is None
    assert len(requested) == 1


def test_unknown_cas_returns_none(tmp_path: Path) -> None:
    def fetch(url: str) -> str:
        raise HTTPError(url, 404, "PUGREST.NotFound", None, io.BytesIO(b""))

    assert PubChemClient(tmp_path / "cache", delay=0, fetch=fetch).lookup("9999-99-8") is None


def test_empty_property_table_yields_a_bare_compound(tmp_path: Path) -> None:
    """A CID without requested properties still counts as a hit."""
    empty_table = json.dumps({"PropertyTable": {"Properties": [{"CID": 1183}]}})

    def fetch(url: str) -> str:
        return CIDS_JSON if "/cids/" in url else empty_table

    compound = PubChemClient(tmp_path / "cache", delay=0, fetch=fetch).lookup("121-33-5")

    assert compound is not None
    assert compound.cid == 1183
    assert compound.formula is None


def test_refresh_replaces_a_stale_cache_entry(tmp_path: Path) -> None:
    stale = json.dumps(
        {
            "version": CACHE_VERSION,
            "cid": 6428458,
            "properties": {"formula": "C10H10O2", "smiles": "COC(=O)/C=C\\C1=CC=CC=C1"},
        }
    )
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "103-26-4.json").write_text(stale, encoding="utf-8")

    calls: list[str] = []
    client = _client(tmp_path, calls)

    assert client.lookup("103-26-4") is not None
    assert calls == []  # cache hit

    refreshed = client.lookup("103-26-4", refresh=True)
    assert refreshed is not None and refreshed.cid == 1183
    assert len(calls) == 2


def test_cache_written_by_an_older_version_is_refetched(tmp_path: Path) -> None:
    """A cache that predates a new property must not answer for it."""
    old = json.dumps({"cid": 1183, "properties": {"formula": "C8H8O3"}})
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "121-33-5.json").write_text(old, encoding="utf-8")

    calls: list[str] = []
    compound = _client(tmp_path, calls).lookup("121-33-5")

    assert len(calls) == 2  # cids + properties
    assert compound is not None
    assert compound.iupac_name == "4-hydroxy-3-methoxybenzaldehyde"


def test_unspecified_properties_are_not_required(tmp_path: Path) -> None:
    """PubChem omits unknown fields; a partial record must still enrich."""
    partial = json.dumps(
        {"PropertyTable": {"Properties": [{"CID": 962, "MolecularFormula": "H2O"}]}}
    )

    def fetch(url: str) -> str:
        return CIDS_JSON if "/cids/" in url else partial

    compound = PubChemClient(tmp_path / "cache", delay=0, fetch=fetch).lookup("7732-18-5")

    assert compound is not None
    assert compound.formula == "H2O"
    assert compound.smiles is None
    assert compound.molecular_weight is None
