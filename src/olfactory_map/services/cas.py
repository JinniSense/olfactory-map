"""CAS registry number parsing, validation and normalization.

CAS numbers are the join key of the whole project: TGSC, Flavornet, OlfactionBase
and PubChem all expose them, so a single validated key aligns the sources without
copying anyone's molecule table. Format is ``NNNNNNN-NN-N`` where the last digit
is a check digit.
"""

from __future__ import annotations

import re
import unicodedata

_CAS_RE = re.compile(r"(?<!\d)(\d{2,7})-(\d{2})-(\d)(?!\d)")
_HYPHEN_SPACING_RE = re.compile(r"(?<=\d)\s*-\s*(?=\d)")


def _prepare(raw: str) -> str:
    """Fold full-width characters and spaces around hyphens (``"7732 - 18 - 5"``)."""
    return _HYPHEN_SPACING_RE.sub("-", unicodedata.normalize("NFKC", raw))


def cas_check_digit(body: str) -> int:
    """Return the CAS check digit for ``body`` (all digits except the check digit)."""
    return sum(int(digit) * position for position, digit in enumerate(reversed(body), start=1)) % 10


def is_valid_cas(value: str | None) -> bool:
    """Whether ``value`` is a syntactically valid CAS number (check digit included)."""
    if not value:
        return False
    match = _CAS_RE.fullmatch(_prepare(value).strip())
    if match is None:
        return False
    body = f"{match.group(1)}{match.group(2)}"
    return cas_check_digit(body) == int(match.group(3))


def extract_cas(raw: str | None) -> str | None:
    """Return the first valid CAS number embedded in ``raw``, canonicalized."""
    if not raw:
        return None
    for match in _CAS_RE.finditer(_prepare(raw)):
        body = f"{match.group(1)}{match.group(2)}"
        if cas_check_digit(body) == int(match.group(3)):
            return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    return None


def extract_all_cas(raw: str | None) -> list[str]:
    """Return every valid CAS number in ``raw``, in order, without duplicates."""
    if not raw:
        return []
    found: list[str] = []
    for match in _CAS_RE.finditer(_prepare(raw)):
        body = f"{match.group(1)}{match.group(2)}"
        if cas_check_digit(body) != int(match.group(3)):
            continue
        cas = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
        if cas not in found:
            found.append(cas)
    return found


# A source that knows the compound but not its registry number gets a provisional
# key instead of being dropped: "cid" + the PubChem CID. Deliberately shaped unlike
# a CAS number, so a reader (and the correction link) can see it is a placeholder.
_PROVISIONAL_RE = re.compile(r"cid\d{1,12}")


def provisional_key(cid: int | str) -> str:
    """The placeholder used as ``molecules.cas`` when no registry number exists."""
    return f"cid{cid}"


def is_provisional(value: str | None) -> bool:
    """Whether the identifier is a placeholder standing in for a missing CAS."""
    if not value:
        return False
    return _PROVISIONAL_RE.fullmatch(value.strip().lower()) is not None
